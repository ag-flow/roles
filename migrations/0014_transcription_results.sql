-- Migration 0014 : table de résultat des transcriptions, partitionnée à la journée.
--
-- Référence : docs/specs/v3/00-cadrage-service-de-transcription.md, décisions 6
-- et 7. Le transcript (JSON pivot complet) vit ici le temps de la rétention
-- (RESULT_RETENTION_DAYS), au lieu du bucket MinIO `corpus-transcripts`.
--
-- Pourquoi des partitions : faire expirer un jour est un DROP TABLE, immédiat
-- et sans lignes mortes, là où un DELETE quotidien de gros jsonb laisserait
-- une table gonflée que l'autovacuum poursuivrait sans fin.
--
-- Pourquoi les noms de partition sont construits ICI et non en Python : un
-- identifiant SQL ne se paramètre pas depuis asyncpg. format('%I') le fait
-- proprement côté serveur, sans f-string SQL dans le code applicatif.

CREATE TABLE transcription_results (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    source_item_id uuid NOT NULL REFERENCES source_items(id) ON DELETE CASCADE,
    tenant_id uuid NOT NULL,
    provider text NOT NULL,
    content jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    -- created_at est dans la clef parce que PostgreSQL l'exige : toute
    -- contrainte unique d'une table partitionnée contient la clef de partition.
    PRIMARY KEY (id, created_at)
) PARTITION BY RANGE (created_at);

CREATE INDEX transcription_results_item_idx
    ON transcription_results (source_item_id, created_at DESC);

-- Filet, pas chemin nominal : si le backend est resté arrêté plus longtemps que
-- les partitions créées d'avance, le worker écrit quand même. Sans elle,
-- l'INSERT échouerait et une transcription déjà PAYÉE serait perdue.
CREATE TABLE transcription_results_default
    PARTITION OF transcription_results DEFAULT;

CREATE FUNCTION ensure_transcription_results_partition(p_day date)
RETURNS boolean
LANGUAGE plpgsql
AS $$
DECLARE
    v_name text := 'transcription_results_' || to_char(p_day, 'YYYYMMDD');
    -- Bornes en UTC explicite : sinon elles suivraient le fuseau de la session
    -- et deux connexions découperaient les jours différemment.
    v_from timestamptz := p_day::timestamp AT TIME ZONE 'UTC';
    v_to timestamptz := (p_day + 1)::timestamp AT TIME ZONE 'UTC';
BEGIN
    -- Deux répliques du backend peuvent démarrer ensemble : sans verrou, elles
    -- passeraient toutes deux le test d'existence et l'une échouerait au CREATE.
    PERFORM pg_advisory_xact_lock(hashtext('transcription_results_partitions'));

    IF to_regclass(v_name) IS NOT NULL THEN
        RETURN false;
    END IF;

    -- PostgreSQL refuse de créer une partition dont la partition par défaut
    -- contient déjà des lignes. On laisse alors ce jour dans la partition par
    -- défaut : il reste lisible et la purge l'y retrouvera.
    IF EXISTS (
        SELECT 1 FROM transcription_results_default
        WHERE created_at >= v_from AND created_at < v_to
    ) THEN
        RETURN false;
    END IF;

    EXECUTE format(
        'CREATE TABLE %I PARTITION OF transcription_results FOR VALUES FROM (%L) TO (%L)',
        v_name, v_from, v_to
    );
    RETURN true;
END;
$$;

CREATE FUNCTION drop_transcription_results_before(p_cutoff timestamptz)
RETURNS integer
LANGUAGE plpgsql
AS $$
DECLARE
    v_name text;
    v_day date;
    v_dropped integer := 0;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext('transcription_results_partitions'));

    FOR v_name IN
        SELECT c.relname
        FROM pg_inherits i
        JOIN pg_class c ON c.oid = i.inhrelid
        WHERE i.inhparent = 'transcription_results'::regclass
          AND c.relname ~ '^transcription_results_[0-9]{8}$'
        ORDER BY c.relname
    LOOP
        v_day := to_date(right(v_name, 8), 'YYYYMMDD');
        -- Borne HAUTE : une partition à cheval sur le seuil contient encore des
        -- résultats valides, la lecture masque ceux qui sont déjà expirés.
        IF (v_day + 1)::timestamp AT TIME ZONE 'UTC' <= p_cutoff THEN
            EXECUTE format('DROP TABLE %I', v_name);
            v_dropped := v_dropped + 1;
        END IF;
    END LOOP;

    DELETE FROM transcription_results_default WHERE created_at < p_cutoff;

    RETURN v_dropped;
END;
$$;

-- Première semaine : le worker doit pouvoir écrire dès la fin de la migration.
SELECT ensure_transcription_results_partition((now() AT TIME ZONE 'UTC')::date + n)
FROM generate_series(0, 7) AS n;
