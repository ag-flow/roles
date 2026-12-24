-- Migration 0027 : durées de conservation réglées depuis l'écran. Une seule ligne ;
-- tant qu'elle n'existe pas, les variables d'environnement du serveur valent.

CREATE TABLE IF NOT EXISTS instance_settings (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    audio_done_retention_h integer NOT NULL CHECK (audio_done_retention_h >= 0),
    audio_orphan_retention_h integer NOT NULL CHECK (audio_orphan_retention_h >= 1),
    result_retention_days integer NOT NULL CHECK (result_retention_days >= 1),
    updated_by uuid NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);
