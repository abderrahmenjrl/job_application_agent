"""Integration tests with real pdfLaTeX, a simulated LLM and rolled-back PostgreSQL."""
import uuid
from pydantic import ValidationError
import tempfile
from pathlib import Path
from cv_generation.exports import sync, folder_for
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock, patch

import psycopg
from fastapi.testclient import TestClient
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pypdf import PdfReader

from api import app, get_db
from fetch_jobs import create_schema, DATABASE_URL
from cv_generation.worker import process
from cv_generation.render import bullet, layouts
from cv_generation.tailoring import Project, Tailoring, CVError, load_inputs, validate


def sample():
    rows = [
        ('glider-traffic', 'Developed a distributed glider traffic monitoring system using **Kafka** and **PySpark** to process live data, stored the results in **MongoDB**, and deployed the application with Docker and Kubernetes.',
         'Built a real-time glider tracking pipeline with **Kafka**, **PySpark** and MongoDB.'),
        ('distributed-make', 'Built a distributed Makefile executor in **Rust**, parsing build instructions and coordinating tasks across multiple worker nodes with **gRPC**.',
         'Built a **Rust** Makefile executor that coordinated tasks across worker nodes with **gRPC**.'),
        ('clinico', 'Designed the backend and **PostgreSQL** database for an ongoing medical appointment project and built an interactive calendar in **React**.',
         'Designed a **PostgreSQL** database and built a **React** calendar for medical appointments.'),
        ('human-activity-recognition', 'Trained **Python** classification models on smartphone accelerometer and gyroscope signals, achieving **94% accuracy** in human activity recognition.',
         'Achieved **94% accuracy** in human activity recognition with Python time-series classification.'),
        ('deca-compiler', 'Developed a **Deca compiler** in a team of five using **Java** and ANTLR4, implementing syntax analysis, contextual verification and code generation.',
         'Co-developed a Deca compiler using **Java** and **ANTLR4** in a five-person team.'),
        ('branch-prediction', 'Implemented a **C++** simulator with multiple branch prediction algorithms and optimized a configurable metapredictor through **trace-based analysis**.',
         'Optimized a **C++** branch prediction simulator through trace-based analysis.')]
    return Tailoring(selected_skills=['Python','Rust','Java','Kafka','PySpark','gRPC','Docker','Kubernetes','PostgreSQL'],
                     projects=[Project(project_id=k,description=d,compact_description=c) for k,d,c in rows])


def test_render():
    inputs = load_inputs('test')
    result = sample()
    validate(result, inputs.catalogue)
    variants = list(layouts(result))
    schema = Tailoring.model_json_schema()['properties']['projects']
    assert schema['minItems'] == schema['maxItems'] == 6
    for size in [0, 1, 2, 3, 4, 5, 7]:
        try:
            Tailoring(projects=(result.projects * 2)[:size], selected_skills=result.selected_skills)
        except ValidationError as exc:
            assert exc.errors()[0]['loc'] == ('projects',)
        else:
            raise AssertionError(f'Accepted {size} projects')
    duplicate = sample()
    duplicate.projects[-1] = duplicate.projects[0]
    try:
        validate(duplicate, inputs.catalogue)
    except CVError as exc:
        assert 'repeated project' in str(exc)
    else:
        raise AssertionError('Accepted duplicate projects')

    # Exhaust every compression level before dropping the lowest-ranked project.
    assert len(variants) == 27
    for count in range(6, 0, -1):
        for compact in range(count + 1):
            items = variants.pop(0)['projects']
            assert [p['project_id'] for p in items] == [p.project_id for p in result.projects[:count]]
            assert [p['compact'] for p in items] == [False] * (count - compact) + [True] * compact
    assert bullet('**94%** & C_1') == r'\item \textbf{94\%} \& C\_1'
    for invalid in ['No emphasis', '**invalid', r'**test** \input{file}']:
        result.projects[0].description = invalid
        try:
            validate(result, inputs.catalogue)
        except CVError:
            continue
        raise AssertionError(invalid)


def test_pipeline():
    with tempfile.TemporaryDirectory() as tmp, patch('cv_generation.exports.ROOT', Path(tmp)):
        assert folder_for(1, '../ACME & Co') == Path(tmp) / '001_ACME_Co'
        assert folder_for(1, 'ACME') != folder_for(2, 'ACME')
        with patch("cv_generation.exports.atomic_write", side_effect=PermissionError()):
            from cv_generation.exports import managed_folder
            try:
                managed_folder(1, 'ACME', create=True)
            except PermissionError:
                assert not folder_for(1, 'ACME').exists()
        run_pipeline()


def run_pipeline():
    with psycopg.connect(DATABASE_URL, row_factory=dict_row) as db, db.transaction(force_rollback=True):
        schema = 'test_' + uuid.uuid4().hex
        db.execute('CREATE SCHEMA ' + schema)
        db.execute('SET LOCAL search_path TO ' + schema)
        create_schema(db)
        create_schema(db)
        db.execute("""INSERT INTO evaluation_sessions(model,profile_hash,prompt_version)
                      VALUES ('mock','hash','v1')""")
        for key,score,issues in [('a',51,[]),('b',50,[]),('c',99,['conflict'])]:
            db.execute("INSERT INTO jobs(dedup_key,title,url,raw) VALUES (%s,'Role','url','{}')",(key,))
            db.execute("""INSERT INTO job_evaluations(session_id,job_key,input_hash,job_input,status,evaluation)
                VALUES (1,%s,'x','{"title":"Test","description":"Software"}','completed',%s)""",
                (key,Jsonb(dict(match_score=score,deal_breakers=issues))))
        app.dependency_overrides[get_db] = lambda: db
        try:
            api = TestClient(app, base_url="http://localhost")
            endpoint = '/api/cvs'
            assert api.get(endpoint).json()['eligible'] == 1
            assert api.post(endpoint,json={}).json()['queued'] == 1
            assert api.post(endpoint,json={}).status_code == 409
            client = Mock()
            client.responses.parse.return_value = SimpleNamespace(
                status='completed',output_parsed=sample(),usage=None)
            with patch('cv_generation.worker.render',side_effect=CVError('Test compilation failure')):
                assert process(db,client)
            assert api.get(endpoint).json()['items'][0]['status'] == 'failed'
            queued = api.post(endpoint,json={}).json()
            assert queued['queued'] == 1
            assert process(db,client) and not process(db,client)
            assert client.responses.parse.call_count == 1
            assert 'mailto' not in client.responses.parse.call_args.kwargs['input']
            item = api.get(endpoint, params={'session':queued['id']}).json()['items'][0]
            assert item['status'] == 'completed', item
            assert len(item['rendered']['projects']) == 6
            file = endpoint + '/' + str(item['id']) + '/file'
            pdf = api.get(file).content
            path = Path(item['pdf_path'])
            assert path.read_bytes() == pdf and path.stat().st_mode & 0o077 == 0
            assert (path.parent / 'headshot.png').is_file()
            assert (path.parent / 'tailoring.json').is_file()
            path.unlink()
            with patch('cv_generation.exports.atomic_write', side_effect=PermissionError()):
                assert sync(db) == 0
            assert sync(db, missing_only=True) == 1
            assert path.read_bytes() == pdf and client.responses.parse.call_count == 1
            assert len(PdfReader(BytesIO(pdf)).pages) == 1
            source = api.get(file+'?tex=true').text
            assert r'\textbf{Kafka}' in source and 'TOEFL 109/120' in source
            assert api.post(endpoint,json={'evaluation_id':2}).status_code == 202
            assert api.request('DELETE','/api/jobs',json={'keys':['a']}).status_code == 204
            assert not path.parent.exists()
            assert api.get(file).status_code == 404
            assert len(api.get(endpoint).json()['items']) == 1
        finally:
            app.dependency_overrides.clear()


if __name__ == '__main__':
    test_render()
    test_pipeline()
    print('CV checks passed')
