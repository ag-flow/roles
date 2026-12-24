-- Migration 0021 : rythme de lancement des transcriptions, réglable par clé
-- (« 1 vidéo toutes les 5 minutes »). Les deux colonnes nulles : pas de limite.

ALTER TABLE user_transcription_keys
    ADD COLUMN IF NOT EXISTS rate_limit_jobs integer CHECK (rate_limit_jobs > 0),
    ADD COLUMN IF NOT EXISTS rate_limit_period_s integer CHECK (rate_limit_period_s > 0);

ALTER TABLE user_transcription_keys
    DROP CONSTRAINT IF EXISTS user_transcription_keys_rate_limit_complete;
ALTER TABLE user_transcription_keys
    ADD CONSTRAINT user_transcription_keys_rate_limit_complete
        CHECK ((rate_limit_jobs IS NULL) = (rate_limit_period_s IS NULL));

-- Une ligne par demande acceptée par le service distant. Sur le job, une relance
-- écraserait la précédente et le rythme serait dépassé. `user_id` survit à la
-- suppression de la clé : la file de cette personne avançait.
CREATE TABLE IF NOT EXISTS transcription_launches (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    transcription_key_id uuid REFERENCES user_transcription_keys(id) ON DELETE SET NULL,
    user_id uuid NOT NULL,
    launched_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS transcription_launches_key_idx
    ON transcription_launches (transcription_key_id, launched_at);
CREATE INDEX IF NOT EXISTS transcription_launches_user_idx
    ON transcription_launches (user_id, launched_at);
