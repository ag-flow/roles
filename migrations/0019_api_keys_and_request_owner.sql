-- Migration 0019 : clés d'API personnelles, et propriétaire d'un travail.

CREATE TABLE api_keys (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    -- Pas de clé étrangère vers users : une identité Keycloak n'y figure pas.
    user_id uuid NOT NULL,
    username text NOT NULL,
    name text NOT NULL,
    -- Début de la clé, seul moyen pour une personne de la reconnaître ensuite.
    prefix text NOT NULL,
    -- Empreinte seule : une copie de la base ne doit ouvrir aucun compte.
    key_hash text NOT NULL UNIQUE,
    created_at timestamptz NOT NULL DEFAULT now(),
    last_used_at timestamptz
);

CREATE INDEX api_keys_user_idx ON api_keys (user_id, created_at DESC);

-- NULL : soumis par la passerelle MCP, dont le jeton partagé n'identifie personne.
ALTER TABLE acquisition_requests ADD COLUMN user_id uuid;

CREATE INDEX acquisition_requests_user_idx
    ON acquisition_requests (user_id, created_at DESC)
    WHERE user_id IS NOT NULL;
