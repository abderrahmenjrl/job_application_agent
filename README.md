# Job automation

With Docker Desktop running, use `./start` from this folder or
`~/job_automation/start` from anywhere on this Mac. Open http://localhost:5173/.

The launcher reuses healthy services, starts PostgreSQL and Ever Jobs through
Docker Compose when needed, then starts FastAPI, Vite, collection, evaluation
and CV generation. Scheduled searches and queued work resume automatically
and can incur OpenAI charges. Logs share the terminal.

Ctrl+C stops only the local processes started by this command. Containers
and pre-existing processes stay running. If everything is already running,
the command reports readiness and exits. For a first switch from separate
terminals, stop those local processes once before running the launcher.

## Setup on a fresh checkout

Use Python 3.9+, Node with npm, Docker Compose, and the LaTeX setup described
in [CV generation](job_to_db/CV_GENERATION.md). Configure ever-jobs/.env and
set OPENAI_API_KEY in job_to_db/.env. Install the dependencies once.

```sh
python3 -m venv job_to_db/.venv
job_to_db/.venv/bin/python -m pip install -r job_to_db/requirements.txt
npm ci --prefix frontend
./start
```
