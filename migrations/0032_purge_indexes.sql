-- Migration 0032 : purge d'un travail.
-- Chaque vidéo supprimée fait chercher ses jobs : sans index, une grosse chaîne
-- relirait les deux files en entier autant de fois qu'elle a de vidéos.

CREATE INDEX IF NOT EXISTS scraping_jobs_item_idx ON scraping_jobs (source_item_id);
CREATE INDEX IF NOT EXISTS transcription_jobs_item_idx ON transcription_jobs (source_item_id);
