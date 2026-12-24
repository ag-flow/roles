-- Migration 0025 : résultat de chaque appel fait avec un compte. Un compte qui
-- échoue plusieurs fois de suite est mis de côté, sans quoi il userait toutes les
-- vidéos en attente. Null : appel en cours, interrompu, ou d'avant cette migration.

ALTER TABLE account_calls ADD COLUMN IF NOT EXISTS failed boolean;
