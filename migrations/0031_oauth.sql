-- Migration 0031 : accès donnés par une personne à une application (Claude), par OAuth.

CREATE TABLE oauth_grants (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    -- Pas de clé étrangère vers users : une identité Keycloak n'y figure pas.
    user_id uuid NOT NULL,
    username text NOT NULL,
    client_id text NOT NULL,
    client_name text NOT NULL,
    -- Adresse du MCP pour laquelle l'accès a été donné.
    resource text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    last_used_at timestamptz
);

CREATE INDEX oauth_grants_user_idx ON oauth_grants (user_id, created_at DESC);

CREATE TABLE oauth_tokens (
    -- Empreinte seule : une copie de la base ne doit ouvrir aucun compte.
    token_hash text PRIMARY KEY,
    grant_id uuid NOT NULL REFERENCES oauth_grants (id) ON DELETE CASCADE,
    kind text NOT NULL CHECK (kind IN ('code', 'access', 'refresh')),
    expires_at timestamptz NOT NULL,
    -- Gardé après usage : le présenter une seconde fois trahit un vol.
    used_at timestamptz,
    -- Pour un code seulement.
    redirect_uri text,
    code_challenge text,
    CHECK ((kind = 'code') = (redirect_uri IS NOT NULL AND code_challenge IS NOT NULL))
);

CREATE INDEX oauth_tokens_grant_idx ON oauth_tokens (grant_id);
