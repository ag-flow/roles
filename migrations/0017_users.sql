-- Migration 0017 : comptes locaux (docflow globals, « STANDARD — Gestion des
-- utilisateurs »). Remplace le mot de passe administrateur posé dans le .env.

CREATE TABLE users (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    username text NOT NULL,
    -- HMAC de l'email normalisé : il sert à reconnaître une personne, jamais à
    -- lui écrire, donc l'adresse en clair n'a pas à être conservée.
    email_hash text NOT NULL,
    password_hash text NOT NULL,
    role text NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin')),
    -- Repris dans chaque jeton. Le premier admin garde un id fixe : sans cette
    -- valeur, un jeton émis avant une purge ouvrirait le compte recréé après.
    session_id uuid NOT NULL DEFAULT gen_random_uuid(),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX users_username_key ON users (tenant_id, lower(username));
CREATE UNIQUE INDEX users_email_hash_key ON users (tenant_id, email_hash);

-- Dernière valeur de PRUNE_USERS appliquée : l'application ne peut pas remettre
-- le drapeau à false elle-même, ses paramètres étant hors du conteneur.
CREATE TABLE users_prune_state (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    value text NOT NULL,
    applied_at timestamptz NOT NULL DEFAULT now()
);
