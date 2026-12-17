"""Worker that runs queued job searches and saves the results in PostgreSQL.

    python fetch_jobs.py worker                  wait for queued runs and execute them
    python fetch_jobs.py add NAME 'JSON'         save a search
    python fetch_jobs.py list                    show searches and recent runs
    python fetch_jobs.py run SEARCH_ID           queue a run

api.py does what "add", "list" and "run" do, through the same tables.
"""
import argparse
from pathlib import Path
import json
import os
import sys
import time
import urllib.request
from datetime import date

import psycopg
from psycopg.types.json import Jsonb
from urllib.error import HTTPError, URLError

API_URL = os.getenv("EVER_JOBS_URL", "http://localhost:3001/api/jobs/search")
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://jobs:jobs@localhost:5433/jobs")
POLL_SECONDS = 3
WORKER_LOCK = 727001  # any fixed number: stops two workers running at once

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    dedup_key   text PRIMARY KEY,
    title       text NOT NULL,
    company     text,
    location    text,
    url         text NOT NULL,
    source      text,
    description text,
    date_posted date,
    first_seen  timestamptz NOT NULL DEFAULT now(),
    last_seen   timestamptz NOT NULL DEFAULT now(),
    raw         jsonb NOT NULL
);

CREATE TABLE IF NOT EXISTS searches (
    id         serial PRIMARY KEY,
    name       text NOT NULL UNIQUE,
    params     jsonb NOT NULL,            -- the request body sent to Ever Jobs
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS search_runs (
    id            serial PRIMARY KEY,
    search_id     integer NOT NULL REFERENCES searches(id) ON DELETE CASCADE,
    status        text NOT NULL DEFAULT 'queued'
                  CHECK (status IN ('queued', 'running', 'succeeded', 'partial', 'failed')),
    queued_at     timestamptz NOT NULL DEFAULT now(),
    started_at    timestamptz,
    finished_at   timestamptz,
    new_count     integer,
    known_count   integer,
    skipped_count integer,
    error         text
);

-- NULL means the search only runs when asked
ALTER TABLE searches ADD COLUMN IF NOT EXISTS every_hours integer CHECK (every_hours > 0);

-- clicking "Run now" twice must not queue the same search twice
CREATE UNIQUE INDEX IF NOT EXISTS one_active_run_per_search
    ON search_runs (search_id) WHERE status IN ('queued', 'running')
"""

# A job seen again keeps its first_seen. (xmax = 0) is true for new rows.
UPSERT = """
INSERT INTO jobs (dedup_key, title, company, location, url, source, description, date_posted, raw)
VALUES (%(dedup_key)s, %(title)s, %(company)s, %(location)s, %(url)s, %(source)s,
        %(description)s, %(date_posted)s, %(raw)s)
ON CONFLICT (dedup_key) DO UPDATE SET
    last_seen   = now(),
    description = COALESCE(EXCLUDED.description, jobs.description),
    date_posted = COALESCE(jobs.date_posted, EXCLUDED.date_posted)
RETURNING (xmax = 0)
"""


def search(params):
    params = params.copy()

    if not any(
        site in ("indeed", "glassdoor")
        for site in params.get("siteType", [])
    ):
        params.pop("country", None)
        
    url = API_URL + "?diagnostics=true"

    request = urllib.request.Request(
        url,
        data=json.dumps(params).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=1800) as response:
            return json.load(response)

    except HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")

        raise RuntimeError(
            f"Ever Jobs HTTP {e.code}\n"
            f"Request parameters: {json.dumps(params, indent=2)}\n"
            f"Response body: {body}"
        ) from e

    except URLError as e:
        raise RuntimeError(f"Cannot connect to Ever Jobs: {e.reason}") from e


def clean(value):
    """PostgreSQL rejects NUL characters, which scraped text can contain."""
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, list):
        return [clean(v) for v in value]
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items()}
    return value


def parse_date(value):
    try:
        return date.fromisoformat(value[:10])
    except (TypeError, ValueError):
        return None


def to_row(job):
    job = clean(job)
    place = job.get("location") or {}
    return {
        "dedup_key": job.get("dedupKey") or job["jobUrl"],
        "title": job["title"],
        "company": job.get("companyName"),
        "location": ", ".join(filter(None, (place.get(k) for k in ("city", "state", "country")))) or None,
        "url": job["jobUrl"],
        "source": job.get("site"),
        "description": job.get("description") or None,
        "date_posted": parse_date(job.get("datePosted")),
        "raw": Jsonb(job),
    }


def create_schema(db):
    with db.transaction():
        # the worker and the API may start at the same moment
        db.execute("SELECT pg_advisory_xact_lock(%s)", (WORKER_LOCK + 1,))
        for statement in SCHEMA.split(";\n"):
            db.execute(statement)
        # One-time upgrade for databases that used manual job triage.
        if db.execute("""SELECT 1 FROM pg_attribute WHERE attrelid='jobs'::regclass
                         AND attname='status' AND NOT attisdropped""").fetchone():
            db.execute("LOCK TABLE jobs IN ACCESS EXCLUSIVE MODE")
            db.execute("""CREATE TABLE legacy_job_decisions AS
                          SELECT dedup_key, status FROM jobs WHERE status <> 'new'""")
            db.execute("ALTER TABLE jobs DROP COLUMN status")
        db.execute(Path(__file__).with_name("evaluations.sql").read_text())
        db.execute((Path(__file__).parent / "cv_generation/schema.sql").read_text())
        db.execute(Path(__file__).with_name("automation.sql").read_text())


def enqueue(db, search_id):
    """Queue a run and return its id, or None if one is already queued or running."""
    row = db.execute(
        "INSERT INTO search_runs (search_id) VALUES (%s) ON CONFLICT DO NOTHING RETURNING id",
        (search_id,),
    ).fetchone()
    return row[0] if row else None


def queue_due_searches(db):
    """Queue each scheduled search whose last run was queued long enough ago."""
    db.execute("""
        INSERT INTO search_runs (search_id)
        SELECT s.id FROM searches s
        WHERE s.every_hours IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM search_runs r
            WHERE r.search_id = s.id
              AND r.queued_at > now() - make_interval(hours => s.every_hours))
        ON CONFLICT DO NOTHING
    """)


def claim_next_run(db):
    """Mark the oldest queued run as running and return (run_id, name, params)."""
    return db.execute("""
        UPDATE search_runs r SET status = 'running', started_at = now()
        FROM searches s
        WHERE s.id = r.search_id AND r.id = (
            SELECT id FROM search_runs WHERE status = 'queued'
            ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED)
        RETURNING r.id, s.name, s.params
    """).fetchone()


def fetch_and_save(db, params):
    """Run one search. Returns (new, known, skipped, source_errors)."""
    result = search(params)

    # A source can fail while the request itself succeeds
    errors = [
        f"{s.get('site')}: {s.get('reason')} {s.get('detail') or ''}".strip()
        for s in result.get("per_source", [])
        if s.get("reason") not in (None, "ok", "empty")
    ]

    new = known = skipped = 0
    for job in result.get("jobs", []):
        try:
            is_new = db.execute(UPSERT, to_row(job)).fetchone()[0]
        except (KeyError, psycopg.DataError, psycopg.IntegrityError) as error:
            print(f"  skipped a bad record: {type(error).__name__}")
            skipped += 1
            continue
        new += is_new
        known += not is_new
    return new, known, skipped, errors


def finish_run(db, run_id, status, counts=(None, None, None), error=None):
    db.execute(
        """UPDATE search_runs SET status = %s, finished_at = now(), new_count = %s,
           known_count = %s, skipped_count = %s, error = %s WHERE id = %s""",
        (status, *counts, error, run_id),
    )


def execute_run(db, run_id, name, params):
    print(f"Run {run_id}: {name} (this can take several minutes)")
    try:
        new, known, skipped, errors = fetch_and_save(db, params)
    except KeyboardInterrupt:
        finish_run(db, run_id, "failed", error="worker stopped during the run")
        raise
    except Exception as error:  # one broken run must not stop the worker
        finish_run(db, run_id, "failed", error=str(error))
        print(f"  FAILED: {error}")
        return

    if not errors:
        status = "succeeded"
    else:
        status = "partial" if new + known else "failed"
    finish_run(db, run_id, status, (new, known, skipped), "; ".join(errors) or None)
    print(f"  {status}: {new} new, {known} already known, {skipped} skipped")
    for error in errors:
        print(f"  WARNING {error}")


def work(db):
    if not db.execute("SELECT pg_try_advisory_lock(%s)", (WORKER_LOCK,)).fetchone()[0]:
        sys.exit("Another worker is already running.")
    # Anything still "running" was cut off when the last worker stopped
    db.execute("""UPDATE search_runs SET status = 'failed', finished_at = now(),
                  error = 'worker stopped during the run' WHERE status = 'running'""")
    print("Worker ready. Press Ctrl+C to stop.")
    while True:
        queue_due_searches(db)
        run = claim_next_run(db)
        if run:
            execute_run(db, *run)
        else:
            time.sleep(POLL_SECONDS)


def main():
    parser = argparse.ArgumentParser(description="Run job searches from a queue.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("worker")
    commands.add_parser("list")
    add = commands.add_parser("add")
    add.add_argument("name")
    add.add_argument("params", type=json.loads)
    commands.add_parser("run").add_argument("search_id", type=int)
    args = parser.parse_args()

    with psycopg.connect(DATABASE_URL, autocommit=True) as db:
        create_schema(db)
        if args.command == "worker":
            work(db)
        elif args.command == "add":
            row = db.execute(
                """INSERT INTO searches (name, params) VALUES (%s, %s)
                   ON CONFLICT (name) DO UPDATE SET params = EXCLUDED.params RETURNING id""",
                (args.name, Jsonb(args.params)),
            ).fetchone()
            print(f"Saved search {row[0]}: {args.name}")
        elif args.command == "run":
            try:
                run_id = enqueue(db, args.search_id)
            except psycopg.errors.ForeignKeyViolation:
                sys.exit(f"There is no search {args.search_id}.")
            print(f"Queued run {run_id}" if run_id else "That search is already queued or running.")
        else:
            print("Searches:")
            for row in db.execute("SELECT id, name, params FROM searches ORDER BY id"):
                print(f"  {row[0]}  {row[1]}  {json.dumps(row[2])}")
            print("Latest runs:")
            for row in db.execute("""SELECT id, search_id, status, new_count, known_count, error
                                     FROM search_runs ORDER BY id DESC LIMIT 10"""):
                print(f"  run {row[0]} (search {row[1]}): {row[2]}, new={row[3]}, known={row[4]} {row[5] or ''}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")