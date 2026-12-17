"""Run from job_to_db with python -m cv_generation.worker."""
import json
import time
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from openai import OpenAI, APIConnectionError, APIStatusError
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import ValidationError

from automation import dispatch
from fetch_jobs import create_schema, DATABASE_URL
from .api import LOCK
from .exports import export_one, sync
from .render import render
from .tailoring import CVError, PROMPT, Tailoring, load_inputs, validate

load_dotenv(Path(__file__).resolve().parents[1] / '.env')


def claim(db):
    return db.execute("""
        WITH next AS (
            SELECT id FROM generated_cvs WHERE status IN ('pending','processing')
              AND available_at <= now() ORDER BY available_at,id
            FOR UPDATE SKIP LOCKED LIMIT 1
        )
        UPDATE generated_cvs c SET status='processing',attempts=c.attempts+1,
            available_at=now()+interval '20 minutes',error=NULL
        FROM next n,job_evaluations e,cv_generation_sessions s
        WHERE c.id=n.id AND c.evaluation_id=e.id AND c.session_id=s.id
        RETURNING c.id,c.attempts,c.tailoring,c.tailoring_hash,c.template_hash,
                  s.model,e.job_input,e.evaluation
    """).fetchone()


# Every write checks the lease in case a worker resumed after being replaced.
GUARD = " WHERE id=%s AND attempts=%s AND status='processing'"


def process(db, client):
    row = claim(db)
    if not row:
        return False
    identity = (row['id'], row['attempts'])
    try:
        if row['attempts'] > 3:
            raise CVError("Repeated worker interruptions")
        inputs = load_inputs(row['model'])
        if inputs.tailoring_hash != row['tailoring_hash'] or inputs.template_hash != row['template_hash']:
            raise CVError('Profile or template changed. Start another session.')
        if row['tailoring'] is None:
            response = client.responses.parse(
                model=row['model'], instructions=PROMPT, store=False, text_format=Tailoring,
                input=json.dumps(dict(job=row['job_input'], assessment=row['evaluation'],
                                      candidate=inputs.catalogue)))
            result = response.output_parsed
            if response.status != 'completed' or not result:
                raise CVError('Incomplete or refused tailoring response')
            validate(result, inputs.catalogue)
            saved = db.execute("""UPDATE generated_cvs SET tailoring=%s,input_tokens=%s,
                output_tokens=%s""" + GUARD,
                (Jsonb(result.model_dump()), getattr(response.usage, 'input_tokens', None),
                 getattr(response.usage, 'output_tokens', None), *identity))
            if not saved.rowcount:
                return True
        else:
            result = Tailoring.model_validate(row['tailoring'])
            validate(result, inputs.catalogue)
        layout, source, pdf = render(inputs, result)
    except psycopg.Error:
        raise
    except Exception as exc:
        retry = isinstance(exc, APIConnectionError) or (
            isinstance(exc, APIStatusError) and (exc.status_code in (408, 409, 429) or exc.status_code >= 500))
        status = 'pending' if retry and row['attempts'] < 3 else 'failed'
        error = str(exc) if isinstance(exc, CVError) else type(exc).__name__
        if isinstance(exc, APIStatusError):
            error += f' (HTTP {exc.status_code})'
        if isinstance(exc, ValidationError):
            error = 'Model response did not match the CV schema'
        db.execute("""UPDATE generated_cvs SET status=%s,error=%s,
                     available_at=now()+attempts*interval '30 seconds'""" + GUARD,
                   (status,error,*identity))
        print(f"CV {row['id']}: {status} — {error}", flush=True)
    else:
        saved = db.execute("""UPDATE generated_cvs SET status='completed',rendered=%s,
                   tex_source=%s,pdf=%s,headshot=%s,completed_at=now()""" + GUARD,
                   (Jsonb(layout),source,pdf,inputs.photo,*identity))
        if saved.rowcount:
            export_one(db, row['id'])
    return True


if __name__ == '__main__':
    client = OpenAI(timeout=120, max_retries=0)
    with psycopg.connect(DATABASE_URL, autocommit=True, row_factory=dict_row) as db:
        create_schema(db)
        db.execute('SELECT pg_advisory_lock_shared(%s)', (LOCK,))
        print('Waiting for CV generation sessions', flush=True)
        sync(db)
        retry_at = time.monotonic() + 60
        while True:
            dispatch(db, cvs=True)
            if time.monotonic() >= retry_at:
                sync(db, missing_only=True)
                retry_at = time.monotonic() + 60
            if not process(db, client):
                time.sleep(3)
