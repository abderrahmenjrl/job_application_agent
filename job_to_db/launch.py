"""Start the local dashboard and workers together. Run via ../start."""
import fcntl
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

import psycopg
from dotenv import dotenv_values

from fetch_jobs import API_URL, DATABASE_URL, WORKER_LOCK

BACK = Path(__file__).resolve().parent
FRONT = BACK.parent / 'frontend'
PYTHON = sys.executable
children = {}


def request(url):
    try:
        with urlopen(url, timeout=2) as response:
            return response.read()
    except (OSError, URLError):
        return b''


def database_ready():
    try:
        with psycopg.connect(DATABASE_URL, connect_timeout=2):
            return True
    except psycopg.OperationalError:
        return False


def worker_running(lock):
    with psycopg.connect(DATABASE_URL, connect_timeout=3) as db:
        return db.execute("""SELECT EXISTS(SELECT FROM pg_locks WHERE locktype='advisory'
            AND granted AND objid=%s AND database=(SELECT oid FROM pg_database
            WHERE datname=current_database()))""", (lock,)).fetchone()[0]


def check_children():
    for name, process in children.items():
        code = process.poll()
        if code is not None:
            raise RuntimeError(f'{name} exited with code {code}. Check the logs above.')


def logs(name, process):
    for line in process.stdout:
        print(f'[{name}] {line.rstrip()}')


def launch(name, command, folder):
    process = subprocess.Popen(command, cwd=folder, start_new_session=True,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               text=True, errors='replace', stdin=subprocess.DEVNULL)
    children[name] = process
    threading.Thread(target=logs, args=(name, process), daemon=True).start()


def ensure(name, ready, command, folder=BACK, docker=False):
    if ready():
        print(f'{name} already running')
        return
    print(f'Starting {name}…')
    if docker:
        if subprocess.run(['docker', 'compose', 'up', '-d', '--no-recreate', command],
                          cwd=folder).returncode:
            raise RuntimeError(f'Could not start {name}. Check Docker Desktop.')
    else:
        launch(name, command, folder)
    deadline = time.monotonic() + 60
    while not ready():
        check_children()
        if time.monotonic() >= deadline:
            raise RuntimeError(f'{name} did not become ready in 60 seconds')
        time.sleep(0.5)
    print(f'{name} ready')


def shutdown():
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    for sig, seconds in [(signal.SIGTERM, 6), (signal.SIGKILL, 1)]:
        for process in children.values():
            try:
                os.killpg(process.pid, sig)
            except ProcessLookupError:
                pass
        deadline = time.monotonic() + seconds
        while any(p.poll() is None for p in children.values()) and time.monotonic() < deadline:
            time.sleep(0.1)
        if all(p.poll() is not None for p in children.values()):
            return


def main():
    if 'DATABASE_URL' in os.environ and not database_ready():
        raise RuntimeError('Cannot reach the configured DATABASE_URL.')
    ensure('PostgreSQL', database_ready, 'db', docker=True)
    if API_URL == 'http://localhost:3001/api/jobs/search':
        ensure('Ever Jobs', lambda: b'"healthy"' in request('http://localhost:3001/health'),
               'ever-jobs-api', BACK.parent / 'ever-jobs', docker=True)
    else:
        print('Using configured EVER_JOBS_URL')

    workers = [('Collector', WORKER_LOCK, ['fetch_jobs.py', 'worker']),
               ('Evaluator', WORKER_LOCK + 2, ['evaluate_jobs.py']),
               ('CV generator', WORKER_LOCK + 4, ['-m', 'cv_generation.worker'])]
    if not (os.getenv('OPENAI_API_KEY') or dotenv_values(BACK / '.env').get('OPENAI_API_KEY')):
        raise RuntimeError('Set OPENAI_API_KEY in job_to_db/.env before starting the workers.')

    def api_ready():
        data = request('http://localhost:8000/api/health')
        return bool(data) and json.loads(data).get('database') is True

    ensure('API', api_ready, [PYTHON, '-m', 'uvicorn', 'api:app', '--port', '8000', '--no-access-log'])
    ensure('Dashboard', lambda: b'<title>Job dashboard</title>' in request('http://localhost:5173/'),
           ['node', 'node_modules/vite/bin/vite.js'], FRONT)
    for name, lock, args in workers:
        ensure(name, lambda: worker_running(lock), [PYTHON, '-u', *args])
    check_children()
    print('Ready at http://localhost:5173/ — automatic AI processing can incur API charges.')
    if children:
        print('Ctrl+C stops only these services: ' + ', '.join(children))
        while True:
            time.sleep(1)
            check_children()


if __name__ == '__main__':
    with open(__file__) as lockfile:
        try:
            fcntl.flock(lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            sys.exit('Launcher already running.')
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
        try:
            main()
        except KeyboardInterrupt:
            print('Stopping services…')
        except (RuntimeError, OSError, psycopg.Error, ValueError) as exc:
            sys.exit(str(exc))
        finally:
            shutdown()
