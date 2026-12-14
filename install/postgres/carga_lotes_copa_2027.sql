-- Carga dos lotes de etiquetas da Copa do Mundo Feminina 2027 (TB_ETIQUETA_LOTE).
--
-- Um lote por modelo impresso, todos no grupo e sem evento:
--   * RIO a DRAW (00001-17000): UM_LOCAL, lotes de sede. Aguardam o evento da
--     sede: só podem ser usados depois de ligados a ele na página do evento;
--   * ALL (17001-21000): TODOS, vale em qualquer evento da Copa;
--   * DO NOT USE / NÃO USE (21001-25000): NAO_PERMITIDO.
-- A sigla e a cor (medida na imagem da arte) compõem o desenho exibido
-- no teste e etiquetagem. Modelo e regras em modelo_etiquetas.md.
--
-- Idempotente: grava os lotes que ainda não existem no grupo e completa a sigla e
-- a cor dos que já existem com a mesma numeração. Se um lote já
-- cadastrado se sobrepuser a um novo sem ser igual a ele (ex.: o antigo lote
-- UM_LOCAL 00001-17000), a carga para e desfaz tudo: remova-o antes.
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
            ('RIO',                  '#FB7405', 'UM_LOCAL',          1,  2000),
            ('BHZ',                  '#009AB4', 'UM_LOCAL',       2001,  4000),
            ('BRS',                  '#CF307B', 'UM_LOCAL',       4001,  5500),
            ('FTL',                  '#6A2694', 'UM_LOCAL',       5501,  7500),
            ('PTA',                  '#76880A', 'UM_LOCAL',       7501,  9000),
            ('RCF',                  '#047B21', 'UM_LOCAL',       9001, 10500),
            ('SAL',                  '#0150AE', 'UM_LOCAL',      10501, 12000),
            ('SAO',                  '#87411E', 'UM_LOCAL',      12001, 14000),
            ('IBC',                  '#D39E04', 'UM_LOCAL',      14001, 16000),
            ('DRAW',                 '#5C5C5D', 'UM_LOCAL',      16001, 17000),
            ('ALL',                  '#B57D02', 'TODOS',         17001, 21000),
            ('DO NOT USE / NÃO USE', '#D50100', 'NAO_PERMITIDO', 21001, 25000)
        ) AS t (sigla, cor, permissao, inicial, final)
    LOOP
        -- O lote já existe: só completa a sigla e a cor, se faltarem.
        UPDATE "TB_ETIQUETA_LOTE"
        SET "SG_LOTE" = coalesce("SG_LOTE", lote.sigla),
            "CO_COR" = coalesce("CO_COR", lote.cor)
        WHERE "ID_GRUPO_EVENTO" = grupo_id
          AND "NU_INICIAL" = lote.inicial
          AND "NU_FINAL" = lote.final;
        IF FOUND THEN
            CONTINUE;
        END IF;
        IF EXISTS (
            SELECT 1 FROM "TB_ETIQUETA_LOTE"
            WHERE "ID_GRUPO_EVENTO" = grupo_id
              AND "NU_INICIAL" <= lote.final
              AND "NU_FINAL" >= lote.inicial
        ) THEN
            RAISE EXCEPTION 'Um lote do grupo se sobrepõe a % (% a %). Remova-o antes da carga.',
                lote.sigla, lote.inicial, lote.final;
        END IF;

        INSERT INTO "TB_ETIQUETA_LOTE"
            ("ID_GRUPO_EVENTO", "ID_EVENTO", "CO_PERMISSAO", "NU_INICIAL", "NU_FINAL",
             "SG_LOTE", "CO_COR")
        VALUES (grupo_id, NULL, lote.permissao, lote.inicial, lote.final,
                lote.sigla, lote.cor);
        RAISE NOTICE 'Lote % (% a %) cadastrado.', lote.sigla, lote.inicial, lote.final;
    END LOOP;
END
$$;

COMMIT;
