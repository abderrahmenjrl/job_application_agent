"""HTTP API for the job dashboard. It only reads and writes PostgreSQL;
the worker (fetch_jobs.py worker) does the actual searching.

    uvicorn api:app --reload
"""
from evaluation_api import routes
from cv_generation.exports import cleanup
from cv_generation.api import routes as cv_routes
from contextlib import asynccontextmanager
from typing import List, Literal, Optional

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from fetch_jobs import DATABASE_URL, WORKER_LOCK, create_schema, enqueue

FRONTEND_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]  # Vite's default


class SearchParams(BaseModel):
    """What may be sent to Ever Jobs. Anything else is rejected."""
    model_config = ConfigDict(extra="forbid")

    siteType: List[str] = Field(min_length=1)
    searchTerm: Optional[str] = None
    location: Optional[str] = None
    country: Optional[str] = None
    companySlug: Optional[str] = None
    jobType: Optional[Literal["fulltime", "parttime", "internship", "contract"]] = None
    isRemote: Optional[bool] = None
    hoursOld: Optional[int] = Field(None, ge=1)
    resultsWanted: int = Field(25, ge=1, le=1000)
    linkedinFetchDescription: Optional[bool] = None
    excludeTitleTerms: Optional[List[str]] = None


class SearchIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    params: SearchParams
    every_hours: Optional[int] = Field(None, ge=1, le=720)


def connect():
    return psycopg.connect(DATABASE_URL, autocommit=True, row_factory=dict_row)


def get_db():
    with connect() as db:
        yield db


@asynccontextmanager
async def lifespan(app):
    with psycopg.connect(DATABASE_URL, autocommit=True) as db:
        create_schema(db)
    yield


app = FastAPI(title="Job dashboard API", lifespan=lifespan)
# There is no login, so only answer to local names and the local front end
app.add_middleware(CORSMiddleware, allow_origins=FRONTEND_ORIGINS,
                   allow_methods=["*"], allow_headers=["*"])
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])


def found(row, what):
    if row is None:
        raise HTTPException(404, f"{what} not found")
    return row


@app.get("/api/health")
def health(db=Depends(get_db)):
    worker = db.execute(
        """SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND objid = %s
           AND database = (SELECT oid FROM pg_database WHERE datname = current_database())""",
        (WORKER_LOCK,),
    ).fetchone()
    return {"database": True, "worker": worker is not None}


# ---- searches ----

SEARCHES = """
SELECT s.*, to_jsonb(r) AS last_run
FROM searches s
LEFT JOIN LATERAL (
    SELECT * FROM search_runs WHERE search_id = s.id ORDER BY id DESC LIMIT 1
) r ON true
"""


@app.get("/api/searches")
def list_searches(db=Depends(get_db)):
    return db.execute(SEARCHES + " ORDER BY s.id").fetchall()


def save_search(db, sql, search, extra=()):
    values = (search.name, Jsonb(search.params.model_dump(exclude_none=True)), search.every_hours)
    try:
        return db.execute(sql, values + extra).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "A search with this name already exists")


@app.post("/api/searches", status_code=201)
def create_search(search: SearchIn, db=Depends(get_db)):
    return save_search(
        db, "INSERT INTO searches (name, params, every_hours) VALUES (%s, %s, %s) RETURNING *", search)


@app.put("/api/searches/{search_id}")
def update_search(search_id: int, search: SearchIn, db=Depends(get_db)):
    row = save_search(
        db, "UPDATE searches SET name = %s, params = %s, every_hours = %s WHERE id = %s RETURNING *",
        search, (search_id,))
    return found(row, "Search")


@app.delete("/api/searches/{search_id}", status_code=204)
def delete_search(search_id: int, db=Depends(get_db)):
    found(db.execute("DELETE FROM searches WHERE id = %s RETURNING id", (search_id,)).fetchone(),
          "Search")


# ---- runs ----

@app.post("/api/searches/{search_id}/runs", status_code=202)
def run_now(search_id: int, db=Depends(get_db)):
    found(db.execute("SELECT 1 FROM searches WHERE id = %s", (search_id,)).fetchone(), "Search")
    # enqueue() expects plain tuple rows
    with psycopg.connect(DATABASE_URL, autocommit=True) as plain:
        run_id = enqueue(plain, search_id)
    if run_id is None:
        raise HTTPException(409, "This search is already queued or running")
    return {"id": run_id, "status": "queued"}


@app.get("/api/runs")
def list_runs(search_id: Optional[int] = None, limit: int = Query(20, ge=1, le=100),
              db=Depends(get_db)):
    return db.execute(
        """SELECT r.*, s.name AS search_name FROM search_runs r
           JOIN searches s ON s.id = r.search_id
           WHERE %(id)s::int IS NULL OR r.search_id = %(id)s
           ORDER BY r.id DESC LIMIT %(limit)s""",
        {"id": search_id, "limit": limit},
    ).fetchall()


@app.get("/api/runs/{run_id}")
def get_run(run_id: int, db=Depends(get_db)):
    return found(db.execute("SELECT * FROM search_runs WHERE id = %s", (run_id,)).fetchone(), "Run")


# ---- jobs ----
# A job's key can be a URL, so it goes in the query string rather than the path.

JOB_FILTER = """
WHERE (%(days)s::int IS NULL OR first_seen >= now() - %(days)s * interval '1 day')
  AND (%(q)s::text IS NULL
       OR strpos(lower(concat_ws(' ', title, company, location, source)), lower(%(q)s)) > 0)
"""


@app.get("/api/jobs")
def list_jobs(days: Optional[int] = Query(None, ge=1), q: Optional[str] = None,
              limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
              db=Depends(get_db)):
    args = {"days": days, "q": q, "limit": limit, "offset": offset}
    total = db.execute("SELECT count(*) AS n FROM jobs " + JOB_FILTER, args).fetchone()["n"]
    items = db.execute(
        """SELECT dedup_key, title, company, location, url, source, date_posted,
                  first_seen, last_seen FROM jobs """ + JOB_FILTER +
        " ORDER BY first_seen DESC, dedup_key LIMIT %(limit)s OFFSET %(offset)s",
        args,
    ).fetchall()
    return {"total": total, "items": items}


@app.get("/api/job")
def get_job(key: str, db=Depends(get_db)):
    return found(db.execute("SELECT * FROM jobs WHERE dedup_key = %s", (key,)).fetchone(), "Job")


class JobDeletion(BaseModel):
    keys: List[str] = Field(min_length=1, max_length=50)


@app.delete("/api/jobs", status_code=204)
def delete_jobs(request: JobDeletion, db=Depends(get_db)):
    keys = list(set(request.keys))
    with db.transaction():
        # Block new evaluations while capturing the export identities before cascade.
        db.execute("SELECT dedup_key FROM jobs WHERE dedup_key=ANY(%s) FOR UPDATE", (keys,))
        db.execute("""INSERT INTO cv_export_cleanup(cv_id,company)
            SELECT c.id,e.job_input->>'company' FROM generated_cvs c
            JOIN job_evaluations e ON c.evaluation_id=e.id
            WHERE e.job_key=ANY(%s) ON CONFLICT DO NOTHING""", (keys,))
        # The foreign key cascades to queued and completed evaluations.
        removed = db.execute("DELETE FROM jobs WHERE dedup_key = ANY(%s)", (keys,))
        if removed.rowcount != len(keys):
            raise HTTPException(409, "Selection changed. Refresh and try again.")
        # Only databases upgraded from the manual workflow have this archive.
        if db.execute("SELECT to_regclass('legacy_job_decisions') AS archive").fetchone()["archive"]:
            db.execute("DELETE FROM legacy_job_decisions WHERE dedup_key = ANY(%s)", (keys,))

    cleanup(db)


app.include_router(routes(get_db))
app.include_router(cv_routes(get_db))
