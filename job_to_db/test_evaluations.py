"""Integration test against PostgreSQL, rolled back in an isolated schema."""
import uuid
from types import SimpleNamespace
from unittest.mock import Mock

import psycopg
from fastapi.testclient import TestClient
from psycopg.rows import dict_row
from openai import APIConnectionError

from api import app, get_db
from fetch_jobs import create_schema, DATABASE_URL
from evaluate_jobs import Evaluation, process, claim


def test_pipeline():
    with psycopg.connect(DATABASE_URL, row_factory=dict_row) as db, db.transaction(force_rollback=True):
        schema = "test_" + uuid.uuid4().hex
        db.execute("CREATE SCHEMA " + schema)
        db.execute("SET LOCAL search_path TO " + schema)
        create_schema(db)
        create_schema(db)
        db.execute("""INSERT INTO jobs(dedup_key,title,url,description,raw)
            VALUES ('a','Developer','url','Python','{}'),('b','Analyst','url','  ','{}')""")
        db.execute("ALTER TABLE jobs ADD COLUMN status text DEFAULT 'new'")
        db.execute("UPDATE jobs SET status='skip', source='linkedin' WHERE dedup_key='a'")
        create_schema(db)
        create_schema(db)
        assert db.execute("SELECT * FROM legacy_job_decisions").fetchall() == [
            {"dedup_key": "a", "status": "skip"}]
        app.dependency_overrides[get_db] = lambda: db
        try:
            api = TestClient(app, base_url="http://localhost")
            path = "/api/evaluations"
            stats = api.get(path).json()
            assert stats["eligible"] == stats["missing"] == 1
            assert api.post(path,json={"limit":1}).json()["queued"] == 1
            assert api.post(path,json={}).status_code == 409
            client = Mock()
            client.responses.parse.return_value = SimpleNamespace(
                status="completed",usage=None,output_parsed=Evaluation(
                    match_score=85,summary="Good",matching_skills=["Python"],
                    missing_required_skills=[],missing_optional_skills=[],deal_breakers=[],
                    uncertainties=[],relevant_project_ids=[],consulting_firm="unknown",
                    recruiting_agency_posting="yes"))
            assert claim(db) and not claim(db)
            db.execute("UPDATE job_evaluations SET available_at=now()")
            assert process(db,client) and not process(db,client)
            assert api.get(path+"/results").json()["items"][0]["evaluation"]["match_score"] == 85
            assert api.get(path).json()["eligible"] == 0
            db.execute("UPDATE jobs SET description='Java' WHERE dedup_key='a'")
            assert api.post(path,json={}).status_code == 202
            client.responses.parse.side_effect = APIConnectionError(request=Mock())
            assert process(db,client) and not process(db,client)
            db.execute("UPDATE job_evaluations SET available_at=now()")
            client.responses.parse.side_effect = RuntimeError()
            assert process(db,client)
            assert api.get(path).json()["sessions"][0]["failed"] == 1
            assert api.get(path).json()["eligible"] == 1
            assert api.get("/api/jobs").json()["total"] == 2
            jobs = api.get("/api/jobs?q=linkedin&days=7").json()
            assert jobs["total"] == 1 and "status" not in jobs["items"][0]
            assert "status" not in api.get("/api/job?key=a").json()
            assert api.patch("/api/job?key=a", json={"status":"skip"}).status_code == 405
            def remove(keys):
                return api.request("DELETE", "/api/jobs", json={"keys": keys}).status_code

            assert remove([]) == 422
            assert remove(["a", "missing"]) == 409
            assert api.get("/api/jobs").json()["total"] == 2
            assert remove(["a"]) == 204
            assert api.get("/api/job?key=a").status_code == 404
            assert api.get("/api/job?key=b").status_code == 200
            assert not db.execute("SELECT FROM job_evaluations").fetchall()
            assert not db.execute("SELECT FROM legacy_job_decisions").fetchall()
            db.execute("DROP TABLE legacy_job_decisions")
            db.execute("INSERT INTO jobs(dedup_key,title,url,raw) VALUES ('c','Test','url','{}')")
            assert remove(["b", "c"]) == 204
            assert api.get("/api/jobs").json()["total"] == 0
        finally:
            app.dependency_overrides.clear()


if __name__ == "__main__":
    test_pipeline()
    print("Evaluation checks passed")
