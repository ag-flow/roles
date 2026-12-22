-- Migration 0015 : retrait du dépôt docflow (cadrage V3, décision 9).
--
-- Le résultat vit dans transcription_results (migration 0014) jusqu'à ce que
-- l'appelant vienne le lire : le service ne dépose plus rien ailleurs, et
-- `transcribed` devient l'état terminal de succès d'un item.
--
-- Suppressions DESTRUCTIVES et assumées : les références docflow et les curseurs
-- de lecture n'ont plus aucun lecteur. Les documents déjà déposés dans docflow
-- ne sont pas touchés.

UPDATE source_items
SET status = 'transcribed', updated_at = now()
WHERE status IN ('depositing', 'deposited');

DROP TABLE IF EXISTS corpus_pull_cursors;

ALTER TABLE source_items
    DROP COLUMN IF EXISTS docflow_doc_id,
    DROP COLUMN IF EXISTS docflow_slug,
    DROP COLUMN IF EXISTS deposited_at;

ALTER TABLE acquisition_requests
    DROP COLUMN IF EXISTS docflow_target;
