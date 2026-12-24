-- Migration 0020 : la transcription est faite par le backend, avec la clé de la
-- personne qui a soumis le travail (cadrage V3, décision 14).

ALTER TABLE transcription_jobs
    -- Clé qui paie. Supprimée pendant la transcription, le résultat reste dû.
    ADD COLUMN IF NOT EXISTS transcription_key_id uuid
        REFERENCES user_transcription_keys(id) ON DELETE SET NULL,
    -- Identifiant chez le service distant : après un redémarrage, le résultat
    -- déjà payé est relu au lieu d'être redemandé.
    ADD COLUMN IF NOT EXISTS provider_job_id text,
    ADD COLUMN IF NOT EXISTS next_attempt_at timestamptz;

-- Mois (UTC) auquel se rapporte `current_month_spend_usd` : une remise à zéro
-- manquée le 1er se rattrape, sinon une clé au plafond resterait bloquée un mois.
ALTER TABLE user_transcription_keys
    ADD COLUMN IF NOT EXISTS spend_month date NOT NULL
        DEFAULT date_trunc('month', now() AT TIME ZONE 'UTC')::date;

CREATE INDEX IF NOT EXISTS transcription_jobs_active_idx
    ON transcription_jobs (status, created_at)
    WHERE status IN ('pending', 'claimed');
CREATE INDEX IF NOT EXISTS transcription_jobs_key_idx
    ON transcription_jobs (transcription_key_id);
