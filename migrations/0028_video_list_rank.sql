-- Migration 0028 : place de chaque vidéo dans la liste donnée par la plateforme, de la
-- plus récente à la plus ancienne. YouTube n'y joint pas les dates de publication.

ALTER TABLE source_items ADD COLUMN IF NOT EXISTS list_rank integer;
