# Job evaluations

From job_to_db, activate the virtual environment in each backend terminal with
`source .venv/bin/activate`. Install dependencies with `python -m pip install -r requirements.txt`.
Start PostgreSQL with `docker compose up -d db`. The API and workers automatically
apply the additive schema. They must use the same DATABASE_URL.

1. Run `uvicorn api:app --reload`. Set EVALUATION_MODEL in the API environment to override gpt-6-luna.
2. In a separate terminal with OPENAI_API_KEY set, run `python evaluate_jobs.py`.
   Keep the key out of Vite and source control. The worker immediately consumes any queued sessions.
3. In frontend, run `npm run dev`. Open http://localhost:5173 and choose Evaluations.
4. Choose a job limit (1–500) and start a session. Each session takes the newest
   eligible postings. Manual sessions are optional.
   Inspect progress and failures via the session selector. All completed results include history.

The evaluator sends the Education section through the end of resume.tex, projects.json,
preferences.json and posting data to OpenAI. Review these files before launching.
The session stores the posting snapshot, profile hash,
model and prompt version. If the profile or prompt changes before processing,
that item fails and can be queued again. Completed items are eligible again if
the posting input, profile, prompt/schema or model changes.

Claims expire after five minutes. Transient errors retry up to three total attempts.
A crash after a paid request but before saving can cause another charge.
Failed items are eligible in subsequent sessions. Check the error before relaunching.
Distinct job keys are evaluated independently, even if they refer to the same vacancy.

Run `python test_evaluations.py` for a rolled-back PostgreSQL integration test
using a fake provider. It requires permission to create a schema.

Jobs contain posting data only. On upgrade, non-default manual decisions are
copied to legacy_job_decisions before removing jobs.status. The archive is
historical only and is never used for filtering or evaluation.

New jobs automatically request evaluation. The evaluation worker waits for a
nonblank description, then creates an automatic session using EVALUATION_MODEL
from its environment. Duplicates do not retrigger. Historical imports and
terminal failures can be processed manually. Running the worker incurs API
charges for eligible new jobs, including those from scheduled searches.
Successful evaluations above 50 without deal breakers also request a CV.
Restart both downstream workers after this upgrade.
