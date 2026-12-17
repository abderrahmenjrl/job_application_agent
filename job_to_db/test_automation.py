"""Check durable handoffs against PostgreSQL without calling a model."""
import uuid
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from automation import dispatch
from fetch_jobs import create_schema, DATABASE_URL


def test_handoffs():
    with psycopg.connect(DATABASE_URL, row_factory=dict_row) as db, db.transaction(force_rollback=True):
        schema = 'test_' + uuid.uuid4().hex
        db.execute('CREATE SCHEMA ' + schema)
        db.execute('SET LOCAL search_path TO ' + schema)
        create_schema(db)
        db.execute("""INSERT INTO jobs(dedup_key,title,url,description,raw)
            SELECT k,'Role','url',CASE WHEN k='late' THEN ' ' ELSE 'Python' END,'{}'
            FROM unnest(ARRAY['a','b','c','d','late','deleted']) k""")
        db.execute("DELETE FROM jobs WHERE dedup_key='deleted'")
        create_schema(db)
        dispatch(db)
        assert db.execute('SELECT * FROM job_evaluations').rowcount == 4
        db.execute("UPDATE jobs SET description='Python' WHERE dedup_key='late'")
        dispatch(db)
        dispatch(db)
        assert db.execute('SELECT * FROM job_evaluations').rowcount == 5
        for key,score,issues in [('a',51,[]),('b',50,[]),('c',88,['location']),('late',90,[])]:
            db.execute("UPDATE job_evaluations SET status='completed',evaluation=%s WHERE job_key=%s",
                       (Jsonb(dict(match_score=score,deal_breakers=issues)),key))
        db.execute("UPDATE job_evaluations SET status='failed' WHERE job_key='d'")
        dispatch(db,cvs=True)
        dispatch(db,cvs=True)
        rows = db.execute("""SELECT job_key FROM generated_cvs c
            JOIN job_evaluations e ON e.id=c.evaluation_id
            JOIN cv_generation_sessions s ON s.id=c.session_id WHERE s.automatic""").fetchall()
        assert sorted(r['job_key'] for r in rows) == ['a','late']
        assert db.execute("SELECT FROM cv_requests").rowcount == 0


if __name__ == '__main__':
    test_handoffs()
    print('Automatic handoffs passed')
