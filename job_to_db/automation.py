"""Consume durable handoffs in the downstream worker, using the manual queue locks."""
from fastapi import HTTPException


def dispatch(db, *, cvs=False):
    if cvs:
        from cv_generation.api import LOCK, Batch, launch
        candidates = """SELECT evaluation_id AS key FROM cv_requests
            ORDER BY requested_at,evaluation_id LIMIT 100"""
        remove = "DELETE FROM cv_requests WHERE evaluation_id=ANY(%s)"
    else:
        from evaluation_api import LOCK, launch
        candidates = """SELECT job_key AS key FROM evaluation_requests r
            JOIN jobs j ON j.dedup_key=r.job_key
            WHERE j.description ~ '[^[:space:]]'
            ORDER BY requested_at, job_key LIMIT 100"""
        remove = "DELETE FROM evaluation_requests WHERE job_key=ANY(%s)"

    try:
        with db.transaction():
            db.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK + 1,))
            keys = [r['key'] for r in db.execute(candidates).fetchall()]
            if not keys:
                return
            if cvs:
                launch(db, Batch(limit=len(keys)), keys)
            else:
                launch(db, len(keys), keys)
            db.execute(remove, (keys,))
    except HTTPException as exc:
        # Invalid profile files must not lose requests or stop manual processing.
        print(f"Automatic queue deferred: {exc.detail}", flush=True)
