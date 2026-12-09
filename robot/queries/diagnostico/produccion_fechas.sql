-- Diagnóstico: cómo se fechan las entradas de producto terminado de Segurex (OIGN).
-- Va a la carpeta _DIAGNOSTICO (robot --diagnostico, solo SGX); nunca se envía a la API.
-- Ticket del Panel 20261130-panel-003: el Panel reparte la producción por la fecha
-- del documento (OIGN."DocDate", ver produccion/produccion_terminado.sql). Si la
-- entrada se digita al día siguiente y queda con la fecha de digitación, la
-- producción cae en el día equivocado.
--
-- Una fila por caso, con el número de documentos (DocEntry distintos):
--   igual         DocDate = CreateDate;
--   un_dia_antes  DocDate es exactamente un día antes de CreateDate;
--   otra          cualquier otra diferencia (también fechada después de creada).
-- Un caso sin documentos no sale; el robot lo muestra en 0. Solo conteos: ninguna
-- cantidad, valor, artículo ni nombre.
--
-- Mismos filtros de produccion_terminado.sql (línea ligada a una OT de BEAS y artículo
-- de un grupo PRODUCTO TERMINADO), salvo la ventana: aquí son las entradas CREADAS
-- desde hace 30 días hasta hoy (CreateDate), para ver también las de fecha vieja.
--
-- Corre tal cual en el Query Manager de SAP B1 (SEGUREX): sin parámetros y con nombres
-- de tabla sin esquema (lo pone la conexión).
-- VALIDAR CON DATOS REALES: que OIGN."CreateDate" sea el día en que se digitó la
-- entrada (SAP B1 la guarda sin hora; la hora va en CreateTS).
SELECT
    D."relacion"                    AS "relacion",
    COUNT(DISTINCT D."doc_entry")   AS "documentos"
FROM (
    SELECT
        G0."DocEntry"                                              AS "doc_entry",
        CASE DAYS_BETWEEN(CAST(G0."DocDate" AS DATE), CAST(G0."CreateDate" AS DATE))
            WHEN 0 THEN 'igual'
            WHEN 1 THEN 'un_dia_antes'
            ELSE 'otra'
        END                                                        AS "relacion"
    FROM "OIGN" G0
    INNER JOIN "IGN1" G1 ON G1."DocEntry" = G0."DocEntry"
    LEFT JOIN "OITM" I ON I."ItemCode"   = G1."ItemCode"
    LEFT JOIN "OITB" B ON B."ItmsGrpCod" = I."ItmsGrpCod"
    WHERE G1."U_beas_belnrid" > 0
      AND UPPER(COALESCE(B."ItmsGrpNam", '')) LIKE 'PRODUCTO TERMINADO%'
      AND CAST(G0."CreateDate" AS DATE) >= ADD_DAYS(CURRENT_DATE, -30)
      AND CAST(G0."CreateDate" AS DATE) <= CURRENT_DATE
) D
GROUP BY D."relacion"
ORDER BY D."relacion"
