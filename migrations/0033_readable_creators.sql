-- Migration 0033 : noms de producteurs lisibles.
-- La 0029 a recopié l'adresse sans la décoder (`cl%c3%a9a`), et les vidéos en ont hérité ;
-- les envois suivants donnent `cléa` : le même producteur apparaissait deux fois.

CREATE FUNCTION pg_temp.readable_creator(name text) RETURNS text LANGUAGE plpgsql AS $$
DECLARE
    raw bytea := '';
    part text;
BEGIN
    FOR part IN SELECT m[1] FROM regexp_matches(name, '%[0-9a-fA-F]{2}|.', 'g') AS m LOOP
        raw := raw || CASE
            WHEN length(part) = 3 THEN decode(substr(part, 2), 'hex')
            ELSE convert_to(part, 'UTF8')
        END;
    END LOOP;
    -- ICU : avec le réglage « C » d’une base, `lower` laisserait « É » en majuscule.
    RETURN lower(convert_from(raw, 'UTF8') COLLATE "und-x-icu");
EXCEPTION
    -- Laissé tel quel : un nom illisible ne doit pas empêcher le backend de démarrer.
    WHEN character_not_in_repertoire OR untranslatable_character THEN
        RETURN name;
END;
$$;

UPDATE sources SET creator = pg_temp.readable_creator(creator)
WHERE creator ~ '%[0-9a-fA-F]{2}';

UPDATE source_items SET creator = pg_temp.readable_creator(creator)
WHERE creator ~ '%[0-9a-fA-F]{2}';

DROP FUNCTION pg_temp.readable_creator(text);
