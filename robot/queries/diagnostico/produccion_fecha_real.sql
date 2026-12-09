-- Diagnóstico: si BEAS guarda la fecha real del trabajo aparte de la fecha del documento.
-- Va a la carpeta _DIAGNOSTICO (robot --diagnostico, solo SGX); nunca se envía a la API.
-- Ticket del Panel 20261201-panel-001: produccion_fechas.sql mostró que las entradas de
-- producto terminado (OIGN) quedan con DocDate = CreateDate, el día en que se digitan.
-- Aquí se busca otro campo con el día en que de verdad se trabajó, frente al DocDate.
--
-- Fuentes (fecha candidata de cada entrada):
--   oign_taxdate     OIGN."TaxDate" de la entrada;
--   arbzeit_inicio   el ANFZEIT más temprano de sus reportes de tiempo (BEAS_ARBZEIT);
--   arbzeit_fin      el ENDZEIT más tardío de esos reportes;
--   arbzeit_docdate  el DocDate más tardío de esos reportes (su fecha de contabilización).
-- Los reportes son los de BEAS_ARBZEIT no anulados (CANCEL = 0) con PostInDocEntry igual
-- al DocEntry de la entrada.
--
-- Relaciones (la fecha de la fuente frente al DocDate de la entrada):
--   igual         el mismo día;
--   un_dia_antes  exactamente un día antes;
--   antes_mas     dos días antes o más;
--   despues       después del DocDate;
--   sin_dato      la fuente está vacía (la entrada no tiene reportes de tiempo ligados).
--
-- Una fila por fuente y relación, con el número de documentos (DocEntry distintos). Una
-- combinación sin documentos no sale; el robot la muestra en 0. Solo conteos: ninguna
-- cantidad, valor, artículo ni nombre.
--
-- Las mismas entradas de produccion_fechas.sql: mismos filtros de produccion_terminado.sql
-- (línea ligada a una OT de BEAS y artículo de un grupo PRODUCTO TERMINADO) y las CREADAS
-- desde hace 30 días hasta hoy (CreateDate).
--
-- Corre tal cual en el Query Manager de SAP B1 (SEGUREX): sin parámetros y con nombres
-- de tabla sin esquema (lo pone la conexión).
-- VALIDAR CON DATOS REALES: que BEAS_ARBZEIT."PostInDocEntry" ligue el reporte de tiempo
-- con la entrada de producto terminado (OIGN."DocEntry") que generó, y no con otro tipo de
-- documento que tenga el mismo número; y que ANFZEIT y ENDZEIT sean el inicio y el fin del
-- trabajo reportado.
SELECT
    R."fuente"                      AS "fuente",
    R."relacion"                    AS "relacion",
    COUNT(DISTINCT R."doc_entry")   AS "documentos"
FROM (
    SELECT
        V."doc_entry"                       AS "doc_entry",
        V."fuente"                          AS "fuente",
        CASE
            WHEN V."dias" IS NULL THEN 'sin_dato'
            WHEN V."dias" = 0     THEN 'igual'
            WHEN V."dias" = 1     THEN 'un_dia_antes'
            WHEN V."dias" > 1     THEN 'antes_mas'
            ELSE 'despues'
        END                                 AS "relacion"
    FROM (
        -- Días desde la fecha de la fuente hasta el DocDate (positivo: la fuente es anterior).
        SELECT
            D."doc_entry"                   AS "doc_entry",
            F."fuente"                      AS "fuente",
            DAYS_BETWEEN(
                CASE F."fuente"
                    WHEN 'oign_taxdate'    THEN D."tax_date"
                    WHEN 'arbzeit_inicio'  THEN D."arbzeit_inicio"
                    WHEN 'arbzeit_fin'     THEN D."arbzeit_fin"
                    WHEN 'arbzeit_docdate' THEN D."arbzeit_docdate"
                END,
                D."fecha_documento"
            )                               AS "dias"
        FROM (
            -- Una fila por entrada, con las fechas de sus reportes de tiempo.
            SELECT
                E."doc_entry"                       AS "doc_entry",
                E."fecha_documento"                 AS "fecha_documento",
                E."tax_date"                        AS "tax_date",
                MIN(CAST(Z."ANFZEIT" AS DATE))      AS "arbzeit_inicio",
                MAX(CAST(Z."ENDZEIT" AS DATE))      AS "arbzeit_fin",
                MAX(CAST(Z."DocDate" AS DATE))      AS "arbzeit_docdate"
            FROM (
                SELECT DISTINCT
                    G0."DocEntry"                   AS "doc_entry",
                    CAST(G0."DocDate" AS DATE)      AS "fecha_documento",
                    CAST(G0."TaxDate" AS DATE)      AS "tax_date"
                FROM "OIGN" G0
                INNER JOIN "IGN1" G1 ON G1."DocEntry" = G0."DocEntry"
                LEFT JOIN "OITM" I ON I."ItemCode"   = G1."ItemCode"
                LEFT JOIN "OITB" B ON B."ItmsGrpCod" = I."ItmsGrpCod"
                WHERE G1."U_beas_belnrid" > 0
                  AND UPPER(COALESCE(B."ItmsGrpNam", '')) LIKE 'PRODUCTO TERMINADO%'
                  AND CAST(G0."CreateDate" AS DATE) >= ADD_DAYS(CURRENT_DATE, -30)
                  AND CAST(G0."CreateDate" AS DATE) <= CURRENT_DATE
            ) E
            LEFT JOIN "BEAS_ARBZEIT" Z ON Z."PostInDocEntry" = E."doc_entry"
                                      AND Z."CANCEL" = 0
            GROUP BY E."doc_entry", E."fecha_documento", E."tax_date"
        ) D
        CROSS JOIN (
            -- El CAST fija el largo del texto para todas las ramas del UNION.
            SELECT CAST('oign_taxdate' AS NVARCHAR(20)) AS "fuente" FROM "DUMMY"
            UNION ALL SELECT 'arbzeit_inicio'  FROM "DUMMY"
            UNION ALL SELECT 'arbzeit_fin'     FROM "DUMMY"
            UNION ALL SELECT 'arbzeit_docdate' FROM "DUMMY"
        ) F
    ) V
) R
GROUP BY R."fuente", R."relacion"
ORDER BY R."fuente", R."relacion"
