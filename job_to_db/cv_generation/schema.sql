CREATE TABLE IF NOT EXISTS cv_generation_sessions (
    id bigserial PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT now(),
    score_threshold int CHECK (score_threshold BETWEEN 0 AND 99),
    model text NOT NULL
);

-- The evaluation is the immutable snapshot of the job and assessment.
CREATE TABLE IF NOT EXISTS generated_cvs (
    id bigserial PRIMARY KEY,
    session_id bigint NOT NULL REFERENCES cv_generation_sessions,
    evaluation_id bigint NOT NULL REFERENCES job_evaluations ON DELETE CASCADE,
    tailoring_hash text NOT NULL,
    template_hash text NOT NULL,
    status text NOT NULL DEFAULT 'pending'
      CHECK (status IN ('pending','processing','completed','failed')),
    available_at timestamptz NOT NULL DEFAULT now(),
    attempts int NOT NULL DEFAULT 0,
    error text,
    tailoring jsonb,
    input_tokens int,
    output_tokens int,
    rendered jsonb,
    tex_source text,
    pdf bytea,
    completed_at timestamptz,
    CHECK (status <> 'completed' OR
        (pdf IS NOT NULL AND tex_source IS NOT NULL AND rendered IS NOT NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS cv_version
ON generated_cvs(evaluation_id,tailoring_hash,template_hash) WHERE status <> 'failed';
CREATE INDEX IF NOT EXISTS cv_pending ON generated_cvs(available_at,id)
WHERE status IN ('pending','processing');
CREATE INDEX IF NOT EXISTS cv_evaluation ON generated_cvs(evaluation_id,id DESC);
CREATE INDEX IF NOT EXISTS cv_session ON generated_cvs(session_id);

ALTER TABLE generated_cvs ADD COLUMN IF NOT EXISTS pdf_path text,
    ADD COLUMN IF NOT EXISTS export_error text,
    ADD COLUMN IF NOT EXISTS headshot bytea;
-- Persist cleanup requests in the same transaction as the job deletion.
CREATE TABLE IF NOT EXISTS cv_export_cleanup (
    cv_id bigint PRIMARY KEY,
    company text
);
