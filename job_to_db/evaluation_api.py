import os
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from evaluate_jobs import LOCK, VERSION, profile


class SessionRequest(BaseModel):
    limit: int = Field(10, ge=1, le=500)


# Hash the entire posting input, including metadata the model sees.
ELIGIBLE = """
WITH inputs AS (
    SELECT dedup_key, first_seen, jsonb_build_object(
        'title',title,'company',company,'location',location,
        'description',description,'source',source,'job_type',raw->'jobType'
    ) AS posting FROM jobs WHERE (%(keys)s::text[] IS NULL OR
        (dedup_key=ANY(%(keys)s) AND NOT EXISTS (
            SELECT FROM job_evaluations prior WHERE prior.job_key=jobs.dedup_key)))
        AND description ~ '[^[:space:]]'
), fingerprints AS (
    SELECT *, encode(sha256(convert_to(jsonb_build_array(
        posting, %(profile)s::text, %(model)s::text, %(version)s::text
    )::text,'UTF8')), 'hex') AS fingerprint FROM inputs
), eligible AS (
    SELECT * FROM fingerprints f WHERE NOT EXISTS (
        SELECT FROM job_evaluations e WHERE e.job_key=f.dedup_key
          AND e.input_hash=f.fingerprint AND e.status <> 'failed')
)
"""


def config():
    try:
        _, digest = profile()
    except (OSError, ValueError):
        raise HTTPException(422, "Check resume.tex, projects.json and preferences.json")
    return dict(keys=None, profile=digest, model=os.getenv("EVALUATION_MODEL", "gpt-6-luna"),
                version=VERSION)


def launch(db, limit, keys=None):
    args = dict(config(), keys=keys, automatic=keys is not None)
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK + 1,))
        args["session"] = db.execute("""
            INSERT INTO evaluation_sessions (profile_hash,model,prompt_version,automatic)
            VALUES (%(profile)s,%(model)s,%(version)s,%(automatic)s) RETURNING id""", args).fetchone()["id"]
        args["limit"] = limit
        count = db.execute(ELIGIBLE + """
            INSERT INTO job_evaluations (session_id,job_key,input_hash,job_input)
            SELECT %(session)s,dedup_key,fingerprint,posting FROM eligible
            ORDER BY first_seen DESC,dedup_key LIMIT %(limit)s
            ON CONFLICT DO NOTHING""", args).rowcount
        if not count and keys is not None:
            db.execute("DELETE FROM evaluation_sessions WHERE id=%s", (args["session"],))
            return
        if not count:
            raise HTTPException(409, "No eligible jobs. Unchanged jobs are already queued or evaluated.")
    return {"id": args["session"], "queued": count}


def routes(get_db):
    router = APIRouter(prefix="/api/evaluations")

    @router.post("", status_code=202)
    def start(body: SessionRequest, db=Depends(get_db)):
        return launch(db, body.limit)

    @router.get("")
    def overview(db=Depends(get_db)):
        args = config()
        stats = db.execute(ELIGIBLE + """
            SELECT (SELECT count(*) FROM eligible) AS eligible,
                (SELECT count(*) FROM jobs)-(SELECT count(*) FROM inputs) AS missing,
                EXISTS(SELECT FROM pg_locks WHERE locktype='advisory' AND granted
                    AND objid=%(lock)s AND database=(SELECT oid FROM pg_database
                    WHERE datname=current_database())) AS worker""",
            dict(args, lock=LOCK)).fetchone()
        sessions = db.execute("""
            SELECT s.id,s.created_at,s.automatic,s.model,count(*) AS total,
                count(*) FILTER (WHERE status='completed') AS completed,
                count(*) FILTER (WHERE status='failed') AS failed,
                count(*) FILTER (WHERE status='processing') AS processing
            FROM evaluation_sessions s JOIN job_evaluations e ON s.id=e.session_id
            GROUP BY s.id ORDER BY s.id DESC""").fetchall()
        return dict(stats, sessions=sessions, model=args["model"])

    @router.get("/results")
    def results(session: Optional[int] = None, offset: int = Query(0, ge=0),
                db=Depends(get_db)):
        where = " WHERE session_id=%s" if session else " WHERE status='completed'"
        params = (session,) if session else ()
        total = db.execute("SELECT count(*) AS n FROM job_evaluations" + where,
                           params).fetchone()["n"]
        items = db.execute("""
            SELECT id,job_key,session_id,status,error,evaluation,evaluated_at,
                   job_input-'description' AS job
            FROM job_evaluations""" + where + """
            ORDER BY (evaluation->>'match_score')::int DESC NULLS LAST,id DESC
            LIMIT 50 OFFSET %s""", (*params, offset)).fetchall()
        return dict(total=total, items=items)

    return router
