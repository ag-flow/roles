-- Migration 0023 : rythme d'un compte de réseau social, réglable (« 10 appels par
-- minute »). Un appel : une recherche de vidéos ou le téléchargement d'une vidéo.
-- Les deux colonnes nulles : pas de limite.

ALTER TABLE user_credentials
    ADD COLUMN IF NOT EXISTS rate_limit_jobs integer CHECK (rate_limit_jobs > 0),
    ADD COLUMN IF NOT EXISTS rate_limit_period_s integer CHECK (rate_limit_period_s > 0);

ALTER TABLE user_credentials DROP CONSTRAINT IF EXISTS user_credentials_rate_limit_complete;
ALTER TABLE user_credentials
    ADD CONSTRAINT user_credentials_rate_limit_complete
        CHECK ((rate_limit_jobs IS NULL) = (rate_limit_period_s IS NULL));

-- Une ligne par appel. Sur le job, une reprise après une panne écraserait l'appel
-- précédent et le rythme du compte serait dépassé.
CREATE TABLE IF NOT EXISTS account_calls (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    credentials_id uuid NOT NULL REFERENCES user_credentials(id) ON DELETE CASCADE,
    scraping_job_id uuid REFERENCES scraping_jobs(id) ON DELETE SET NULL,
    called_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS account_calls_account_idx ON account_calls (credentials_id, called_at);
CREATE INDEX IF NOT EXISTS account_calls_job_idx ON account_calls (scraping_job_id);
