-- Migration 0034 : relancer un travail oublie les échecs des comptes pour leur mise de
-- côté, mais les effaçait aussi du compte d'erreurs montré à la personne. Les échecs
-- oubliés avant cette migration ne sont pas retrouvables.

ALTER TABLE account_calls ADD COLUMN IF NOT EXISTS lifted boolean NOT NULL DEFAULT false;

-- Un compte sans libellé s'affiche « Compte 2 ». Le numéro est gardé, et non déduit du rang :
-- révoquer un compte renommerait les suivants, et leurs vidéos passées avec eux.
ALTER TABLE user_credentials ADD COLUMN IF NOT EXISTS number integer;

UPDATE user_credentials c SET number = ranked.rank
FROM (SELECT id, row_number() OVER (PARTITION BY user_id, platform ORDER BY created_at, id) AS rank
        FROM user_credentials) ranked
WHERE ranked.id = c.id AND c.number IS NULL;

ALTER TABLE user_credentials ALTER COLUMN number SET NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS user_credentials_number_key
    ON user_credentials (user_id, platform, number);
