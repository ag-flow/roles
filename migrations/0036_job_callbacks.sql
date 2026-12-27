-- Migration 0036 : rappeler l'adresse donnée par le client à la fin d'un travail.

CREATE TABLE IF NOT EXISTS job_callbacks (
    job_id uuid PRIMARY KEY REFERENCES acquisition_requests (id) ON DELETE CASCADE,
    tenant_id uuid NOT NULL,
    -- waiting : le travail dure ; pending : à envoyer ; sent : 200 reçu ; abandoned : essais épuisés.
    status text NOT NULL DEFAULT 'waiting'
        CHECK (status IN ('waiting', 'pending', 'sent', 'abandoned')),
    -- Adresse, headers et secret HMAC, chiffrés ensemble : l'adresse aussi peut porter un jeton.
    target_encrypted bytea,
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    next_attempt_at timestamptz,
    last_error text,
    job_finished_at timestamptz,
    closed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    -- Un accès confié pour un seul usage ne survit pas à cet usage.
    CONSTRAINT job_callbacks_target_while_open
        CHECK ((status IN ('waiting', 'pending')) = (target_encrypted IS NOT NULL)),
    CONSTRAINT job_callbacks_pending_has_date
        CHECK ((status = 'pending') = (next_attempt_at IS NOT NULL))
);

CREATE INDEX IF NOT EXISTS job_callbacks_open_idx
    ON job_callbacks (status, next_attempt_at) WHERE status IN ('waiting', 'pending');
