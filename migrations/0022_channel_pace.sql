-- Migration 0022 : rythme de téléchargement de chaque chaîne, réglable. Par défaut
-- 1 vidéo toutes les 5 minutes, chaînes déjà soumises comprises. Les deux
-- colonnes nulles : pas de limite.

ALTER TABLE sources
    ADD COLUMN IF NOT EXISTS rate_limit_jobs integer DEFAULT 1 CHECK (rate_limit_jobs > 0),
    ADD COLUMN IF NOT EXISTS rate_limit_period_s integer DEFAULT 300
        CHECK (rate_limit_period_s > 0);

ALTER TABLE sources DROP CONSTRAINT IF EXISTS sources_rate_limit_complete;
ALTER TABLE sources
    ADD CONSTRAINT sources_rate_limit_complete
        CHECK ((rate_limit_jobs IS NULL) = (rate_limit_period_s IS NULL));

-- Lu à chaque prise de travail, toutes les deux secondes.
CREATE INDEX IF NOT EXISTS scraping_jobs_download_claimed_idx
    ON scraping_jobs (source_id, claimed_at) WHERE command = 'download';
