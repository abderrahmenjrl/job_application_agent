import os
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field

from .tailoring import load_inputs
from fetch_jobs import WORKER_LOCK

LOCK = WORKER_LOCK + 4


class Batch(BaseModel):
    limit: int = Field(5, ge=1, le=100)
    threshold: int = Field(50, ge=0, le=99)
    evaluation_id: Optional[int] = Field(None, gt=0)


def config():
    model = os.getenv('CV_MODEL', 'gpt-6-luna')
    try:
        inputs = load_inputs(model)
    except (OSError, KeyError, ValueError):
        raise HTTPException(422, 'Check profile/resume.tex, headshot.png, projects.json and skills.json')
    return dict(keys=None, model=model, tailoring=inputs.tailoring_hash, template=inputs.template_hash)


# Batch generation uses the latest completed evaluation per posting. An explicit
# selection from Evaluations uses that exact snapshot, overriding batch criteria.
ELIGIBLE = """
WITH latest AS (
    SELECT DISTINCT ON (job_key, CASE WHEN %(keys)s::bigint[] IS NOT NULL THEN id END) id,evaluation FROM job_evaluations
    WHERE status='completed' AND (%(target)s::bigint IS NULL OR id=%(target)s)
      AND (%(keys)s::bigint[] IS NULL OR
          (id=ANY(%(keys)s) AND NOT EXISTS (
              SELECT FROM generated_cvs prior WHERE prior.evaluation_id=job_evaluations.id)))
    ORDER BY job_key, CASE WHEN %(keys)s::bigint[] IS NOT NULL THEN id END, id DESC
), eligible AS (
    SELECT id, (evaluation->>'match_score')::int AS score FROM latest e
    WHERE (%(target)s::bigint IS NOT NULL OR (
        (evaluation->>'match_score')::int > %(threshold)s
        AND evaluation->'deal_breakers'='[]'::jsonb))
    AND NOT EXISTS (SELECT FROM generated_cvs c WHERE c.evaluation_id=e.id
        AND c.tailoring_hash=%(tailoring)s AND c.template_hash=%(template)s
        AND c.status <> 'failed')
)
"""


def launch(db, batch, keys=None):
    args = dict(config(), keys=keys, target=batch.evaluation_id, threshold=batch.threshold, limit=batch.limit)
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK + 1,))
        args['session'] = db.execute("""
            INSERT INTO cv_generation_sessions(model,score_threshold,automatic)
            VALUES (%s,%s,%s) RETURNING id""",
            (args['model'], None if batch.evaluation_id else batch.threshold, keys is not None)).fetchone()['id']
        count = db.execute(ELIGIBLE + """
            INSERT INTO generated_cvs(session_id,evaluation_id,tailoring_hash,template_hash,tailoring)
            SELECT %(session)s,e.id,%(tailoring)s,%(template)s,
                (SELECT c.tailoring FROM generated_cvs c WHERE c.evaluation_id=e.id
                 AND c.tailoring_hash=%(tailoring)s AND c.tailoring IS NOT NULL
                 ORDER BY id DESC LIMIT 1)
            FROM eligible e ORDER BY score DESC, id DESC LIMIT %(limit)s
            ON CONFLICT DO NOTHING""", args).rowcount
        if not count and keys is not None:
            db.execute("DELETE FROM cv_generation_sessions WHERE id=%s", (args['session'],))
            return
        if count == 0:
            raise HTTPException(409, 'No eligible CVs. Check completed evaluations and existing CVs.')
    return dict(id=args['session'], queued=count)

def routes(get_db):
    router = APIRouter(prefix='/api/cvs')

    @router.post('', status_code=202)
    def start(batch: Batch, db=Depends(get_db)):
        return launch(db, batch)

    @router.get('')
    def overview(threshold: int = Query(50, ge=0, le=99), session: Optional[int] = None,
                 offset: int = Query(0, ge=0), db=Depends(get_db)):
        args = dict(config(), threshold=threshold, target=None, lock=LOCK)
        stats = db.execute(ELIGIBLE + """
            SELECT (SELECT count(*) FROM eligible) AS eligible,
                EXISTS(SELECT FROM pg_locks WHERE locktype='advisory' AND granted
                    AND objid=%(lock)s AND database=(SELECT oid FROM pg_database
                    WHERE datname=current_database())) AS worker""", args).fetchone()
        sessions = db.execute("""
            SELECT session_id AS id, s.created_at,s.automatic, count(*) AS total,
                count(*) FILTER (WHERE status='completed') AS completed,
                count(*) FILTER (WHERE status='failed') AS failed
            FROM generated_cvs c JOIN cv_generation_sessions s ON c.session_id=s.id
            GROUP BY session_id,s.created_at,s.automatic ORDER BY session_id DESC""").fetchall()
        items = db.execute("""
            SELECT c.id,c.session_id,c.evaluation_id,c.status,c.error,c.rendered,c.pdf_path,c.export_error,
                c.completed_at,c.attempts,s.model,s.created_at,
                e.job_input->>'title' AS title,e.job_input->>'company' AS company,
                (e.evaluation->>'match_score')::int AS score
            FROM generated_cvs c JOIN job_evaluations e ON c.evaluation_id=e.id
            JOIN cv_generation_sessions s ON s.id=c.session_id
            WHERE (%s::bigint IS NULL OR c.session_id=%s)
            ORDER BY session_id DESC,score DESC,c.id DESC LIMIT 50 OFFSET %s""",
            (session,session,offset)).fetchall()
        return dict(stats, model=args['model'], sessions=sessions, items=items)

    @router.get('/{cv_id}/file')
    def file(cv_id: int, tex: bool = False, download: bool = False, db=Depends(get_db)):
        column = 'tex_source' if tex else 'pdf'
        row = db.execute(f"SELECT {column} AS content FROM generated_cvs "
                         "WHERE id=%s AND status='completed'", (cv_id,)).fetchone()
        if not row:
            raise HTTPException(404, "CV unavailable")
        mode = 'attachment' if download or tex else 'inline'
        name = f"resume-{cv_id}." + ('tex' if tex else 'pdf')
        return Response(row['content'], media_type='text/plain' if tex else 'application/pdf',
                        headers={'Content-Disposition': f'{mode}; filename="{name}"',
                                 'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'})

    return router
