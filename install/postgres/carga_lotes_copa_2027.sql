-- Carga dos lotes de etiquetas da Copa do Mundo Feminina 2027 (TB_LOTE_ETIQUETA).
--
-- Três lotes do grupo inteiro, sem evento: valem em qualquer sede da Copa.
--   * 00001-17000 (RIO a DRAW): UM_LOCAL, a etiqueta fica na sede em que for usada;
--   * 17001-21000 (ALL): TODOS;
--   * 21001-25000 (NÃO USE): NAO_PERMITIDO.
-- Não depende de os eventos das sedes estarem cadastrados. Modelo e regras em
-- modelo_etiquetas.md.
--
-- Idempotente: grava só os lotes que ainda não existem no grupo.
--
-- Uso: psql -d DB_EVENTOS -f carga_lotes_copa_2027.sql

BEGIN;

SET LOCAL search_path TO "SC_EVENTOS";

DO $$
DECLARE
    grupo_id integer;
    lote record;
BEGIN
    SELECT "ID_GRUPO_EVENTO" INTO grupo_id
    FROM "TB_GRUPO_EVENTO"
    WHERE "NO_GRUPO_EVENTO" = 'Copa do Mundo Feminina 2027';
    IF grupo_id IS NULL THEN
        RAISE EXCEPTION 'Grupo "Copa do Mundo Feminina 2027" não cadastrado.';
    END IF;

    FOR lote IN
        SELECT *
        FROM (VALUES
            ('UM_LOCAL',          1, 17000),
            ('TODOS',         17001, 21000),
            ('NAO_PERMITIDO', 21001, 25000)
        ) AS t (permissao, inicial, final)
    LOOP
        IF EXISTS (
            SELECT 1 FROM "TB_LOTE_ETIQUETA"
            WHERE "ID_GRUPO_EVENTO" = grupo_id
              AND "NU_INICIAL" = lote.inicial
              AND "NU_FINAL" = lote.final
        ) THEN
            CONTINUE;
        END IF;

        INSERT INTO "TB_LOTE_ETIQUETA"
            ("ID_GRUPO_EVENTO", "ID_EVENTO", "CO_PERMISSAO", "NU_INICIAL", "NU_FINAL")
        VALUES (grupo_id, NULL, lote.permissao, lote.inicial, lote.final);
        RAISE NOTICE 'Lote % (% a %) cadastrado.', lote.permissao, lote.inicial, lote.final;
    END LOOP;
END
$$;

COMMIT;
