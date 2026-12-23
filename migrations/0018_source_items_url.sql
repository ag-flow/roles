-- Migration 0018 : adresse de chaque vidéo découverte.
--
-- Elle ne se reconstruit pas depuis platform_item_id : celle de TikTok contient
-- le nom du compte. NULL pour les vidéos découvertes avant cette migration, dont
-- aucune n'a jamais pu être téléchargée (BUG-01) ; leur source se soumet à nouveau.

ALTER TABLE source_items ADD COLUMN url text;
