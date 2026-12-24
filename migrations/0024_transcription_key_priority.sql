-- Migration 0024 : ordre d'usage des services de transcription. Le plus petit
-- numéro sert d'abord ; le suivant ne sert que lorsqu'il est complet. Remplace
-- « primaire » et « secours », le second n'ayant jamais eu d'effet.
-- Pas d'unicité : à égalité, la clé la plus ancienne passe d'abord.

ALTER TABLE user_transcription_keys ADD COLUMN priority integer;

UPDATE user_transcription_keys k
SET priority = ranked.position
FROM (
    SELECT id, row_number() OVER (
        PARTITION BY user_id ORDER BY is_primary DESC NULLS LAST, created_at, id
    ) AS position
    FROM user_transcription_keys
) ranked
WHERE ranked.id = k.id;

ALTER TABLE user_transcription_keys ALTER COLUMN priority SET NOT NULL;

DROP INDEX IF EXISTS user_transcription_keys_one_primary_per_user;
ALTER TABLE user_transcription_keys
    DROP COLUMN is_primary,
    DROP COLUMN is_fallback;
