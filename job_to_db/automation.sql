-- Persist only new events. Installing the triggers never schedules historical data.
CREATE TABLE IF NOT EXISTS evaluation_requests (
    job_key text PRIMARY KEY REFERENCES jobs(dedup_key) ON DELETE CASCADE,
    requested_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS cv_requests (
    evaluation_id bigint PRIMARY KEY REFERENCES job_evaluations ON DELETE CASCADE,
    requested_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE evaluation_sessions ADD COLUMN IF NOT EXISTS automatic boolean NOT NULL DEFAULT false;
ALTER TABLE cv_generation_sessions ADD COLUMN IF NOT EXISTS automatic boolean NOT NULL DEFAULT false;

CREATE OR REPLACE FUNCTION request_evaluation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO evaluation_requests(job_key) VALUES (NEW.dedup_key) ON CONFLICT DO NOTHING;
    RETURN NEW;
END $$;
CREATE OR REPLACE TRIGGER new_job_evaluation AFTER INSERT ON jobs
FOR EACH ROW EXECUTE FUNCTION request_evaluation();

CREATE OR REPLACE FUNCTION request_cv() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.status='completed' AND (TG_OP='INSERT' OR OLD.status <> 'completed')
        AND (NEW.evaluation->>'match_score')::int > 50
        AND NEW.evaluation->'deal_breakers'='[]'::jsonb THEN
        INSERT INTO cv_requests(evaluation_id) VALUES (NEW.id) ON CONFLICT DO NOTHING;
    END IF;
    RETURN NEW;
END $$;
CREATE OR REPLACE TRIGGER completed_evaluation_cv AFTER INSERT OR UPDATE OF status ON job_evaluations
FOR EACH ROW EXECUTE FUNCTION request_cv();
