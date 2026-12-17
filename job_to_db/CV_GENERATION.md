# Generating a tailored CV

From job_to_db with the existing database running, activate the backend environment
and install the Python requirements. Use three terminals for the API, CV worker
and frontend. The search and evaluation workers can be stopped if you have a
completed evaluation.

```sh
source .venv/bin/activate
python -m pip install -r requirements.txt
uvicorn api:app --reload
```

Fill in the API key in `job_to_db/.env`. This file is ignored by Git. Then run

```sh
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m cv_generation.worker
```

Run `npm run dev` from frontend. The process creating the session sets the model when a session is queued
(default gpt-6-luna, override with CV_MODEL in the API environment).

- Evaluations → Generate CV uses the selected completed evaluation regardless of
  score or deal breakers.
- CVs → Generate batch uses each job's most recent completed evaluation,
  excludes deal breakers and takes the highest scores strictly above the
  threshold (default 50). The limit defaults to five. These controls affect manual batches only.
- CVs → Generation history shows status and downloads. Review every claim
  against the original project record before sending a CV. A skill name or
  project ID check cannot establish that the generated prose is accurate.
- A failed run can be retried by queuing the evaluation again. Cached validated
  wording is reused for the same evaluation, catalogues, model and prompt/schema.
  Changing the template or photo triggers a new render when queued. A crash
  before the first database save can still incur an extra model call.

The request contains the job snapshot, evaluation, projects and technical skills.
The contact header and headshot stay local. Generated PDFs and TeX sources include
personal information. Keep the unauthenticated service bound to localhost.
Hard deletion of a job also deletes all its CVs and cached tailoring.

## LaTeX

The trusted local template is ../profile/resume.tex. Projects replaces the body
of the first cvitemize under the Projects heading. Skills replaces only the
Technologies line. The renderer removes the stray node command from the barline
macro and loads Latin Modern for scalable fonts on BasicTeX. The original source
is never written. Put headshot.png alongside any downloaded .tex before compiling.

Use pdfLaTeX with the packages in resume.tex and lmodern. This Mac has BasicTeX
and the additional enumitem, titlesec and wrapfig packages under job_to_db/.texmf.
On a new machine use a full TeX Live installation or install the missing packages
with the TeX distribution's package manager. Rendering uses an isolated temporary
directory, disables shell escape and rejects multipage or overfull output.

Run `python test_cvs.py` from job_to_db for the rolled-back PostgreSQL test.
It uses simulated model output, real LaTeX and a deliberate compilation failure
to exercise retry and caching. No API credentials are required for tests.

## Local copies

Each completed CV is exported under generated_cvs/ at the project root.
The folder name combines the CV ID and sanitized company name. Use Copy path
in the CVs tab to get the absolute path to Achraf_Djarallah_CV.pdf. The same
folder holds resume.tex, headshot.png, tailoring.json and a hidden ownership
marker. Keep the marker intact. The catalogue response in tailoring.json may
include compact alternatives or projects omitted from the final PDF.

PostgreSQL remains authoritative. Save personal edits elsewhere. The worker
checks all exports at startup and retries failed exports every minute.
Run `python -m cv_generation.exports` from job_to_db to restore missing files
without a model call. Older records use the current profile photo on first
export. New records retain their original headshot. Deleting a job in the
dashboard deletes managed copies. Separate manual downloads are unaffected.

New completed evaluations scoring strictly above 50 with no deal breakers
automatically request a CV, including evaluations started manually. Requests
survive worker downtime. Run python -m cv_generation.worker to consume them.
Automatic sessions use CV_MODEL from the worker environment. The dashboard
threshold applies only to manual batches. Historical completed evaluations
are not backfilled. Generation uses paid API calls and never submits applications.
