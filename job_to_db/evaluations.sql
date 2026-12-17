CREATE TABLE IF NOT EXISTS evaluation_sessions (
    id bigserial PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT now(),
    model text NOT NULL,
    profile_hash text NOT NULL,
    prompt_version text NOT NULL
);

CREATE TABLE IF NOT EXISTS job_evaluations (
    id bigserial PRIMARY KEY,
    session_id bigint NOT NULL REFERENCES evaluation_sessions,
    job_key text NOT NULL REFERENCES jobs(dedup_key) ON DELETE CASCADE,
    input_hash text NOT NULL,
    job_input jsonb NOT NULL,
    status text NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','processing','completed','failed')),
    attempts integer NOT NULL DEFAULT 0,
    available_at timestamptz NOT NULL DEFAULT now(),
    evaluation jsonb,
    error text,
    evaluated_at timestamptz,
    input_tokens integer,
    output_tokens integer,
    CHECK ((status = 'completed') = (evaluation IS NOT NULL))
);

CREATE UNIQUE INDEX IF NOT EXISTS evaluation_once
ON job_evaluations(job_key, input_hash) WHERE status <> 'failed';

CREATE INDEX IF NOT EXISTS evaluation_queue
ON job_evaluations(available_at,id) WHERE status IN ('pending','processing');

CREATE INDEX IF NOT EXISTS evaluation_session_items ON job_evaluations(session_id);
