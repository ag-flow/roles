-- Migration 0035 : la même vidéo publiée sur plusieurs réseaux n'est téléchargée qu'une fois.

-- Vidéo gardée à la place de celle-ci (`status = 'duplicate'`). NULL quand son travail a été
-- purgé après lecture : la vidéo reste un doublon, sinon purger la ferait repayer.
ALTER TABLE source_items ADD COLUMN IF NOT EXISTS duplicate_of uuid
    REFERENCES source_items (id) ON DELETE SET NULL;

-- La personne a demandé cette vidéo malgré le rapprochement : il ne doit pas être refait.
ALTER TABLE source_items ADD COLUMN IF NOT EXISTS not_duplicate boolean NOT NULL DEFAULT false;

-- Sans lui, chaque vidéo supprimée ferait relire toute la table.
CREATE INDEX IF NOT EXISTS source_items_duplicate_of_idx
    ON source_items (duplicate_of) WHERE duplicate_of IS NOT NULL;
