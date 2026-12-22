-- Migration 0016 : retrait des clefs d'objet S3 (cadrage V3, décision 10).
--
-- Plus aucun stockage objet : l'audio passe par un volume local (0012) et le
-- transcript par transcription_results (0014).
--
-- Suppression DESTRUCTIVE et assumée. Les transcripts produits avant 0014 ne sont
-- PAS repris : un item ancien se lit comme expiré. Leurs fichiers restent dans le
-- volume MinIO de la cible, que rien ne supprime, sous le nom `<id de l'item>.json`.

ALTER TABLE source_items DROP COLUMN IF EXISTS transcript_s3_key;
ALTER TABLE transcription_jobs DROP COLUMN IF EXISTS result_s3_key;
