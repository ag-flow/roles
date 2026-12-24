-- Migration 0030 : texte complet qui accompagne la vidéo (légende, description). La
-- colonne existait pour un extrait que rien n'a jamais rempli.

ALTER TABLE source_items RENAME COLUMN description_excerpt TO caption;

-- Date lue sur la page de la vidéo. À part de `published_at`, approchée sur YouTube, qui
-- range les vidéos : la corriger en route les déplacerait entre deux pages d'une liste.
ALTER TABLE source_items ADD COLUMN exact_published_at timestamptz;
