-- Migration 0029 : producteur de chaque vidéo, tel que la plateforme le nomme, et celui
-- que nomme l'adresse envoyée. NULL quand on ne le sait pas.

ALTER TABLE source_items ADD COLUMN IF NOT EXISTS creator text;
ALTER TABLE sources ADD COLUMN IF NOT EXISTS creator text;

-- Pour ce qui est déjà en base, seule l'adresse peut encore le dire.
UPDATE sources
SET creator = lower(substring(url FROM '^https?://[^/]+/@([^/?#]+)'))
WHERE platform IN ('youtube', 'tiktok') AND url ~ '^https?://[^/]+/@[^/?#]';

UPDATE sources
SET creator = lower(substring(url FROM '^https?://[^/]+/([^/?#]+)'))
WHERE platform = 'instagram'
  AND lower(substring(url FROM '^https?://[^/]+/([^/?#]+)')) NOT IN
      ('p', 'reel', 'reels', 'tv', 'share', 'stories', 'explore', 'accounts', 'direct');
