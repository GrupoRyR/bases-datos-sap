-- Plan de cuentas de SAP Business One, para la app de Compras.
-- Conjunto MAESTROS, parte cuentas_contables (docs/contrato-robot.md §5 y §16.1).
-- Tabla de origen: OACT. Solo las columnas del contrato: nunca saldos ni movimientos.
-- Corre tal cual en el Query Manager de SAP B1, en SEGUREX y en HBT_SDERIVADOS:
-- sin parámetros y con nombres de tabla sin esquema (lo pone la conexión).
-- Los alias son los nombres de columna del contrato (§5.2). El código es texto.
-- VALIDAR CON EL CATÁLOGO: columnas tomadas de la documentación de SAP B1 (las mismas de
-- archivo/CONTABILIDAD/OACT.sql); confirmarlas con _CATALOGO\<empresa>\columnas (--catalogo)
-- antes de la primera corrida.
SELECT
    T0."AcctCode"                                   AS "codigo",
    T0."AcctName"                                   AS "nombre",
    T0."FormatCode"                                 AS "codigo_formato",
    -- Cuenta de detalle (se puede contabilizar en ella), no de título.
    CASE WHEN T0."Postable" = 'Y' THEN 'Y' ELSE 'N' END AS "imputable",
    T0."Levels"                                     AS "nivel",
    -- El AcctCode de la cuenta padre; vacío en el nivel 1.
    T0."FatherNum"                                  AS "cuenta_padre",
    CASE WHEN T0."Frozen" = 'N' THEN 'Y' ELSE 'N' END AS "activo"
FROM "OACT" T0
ORDER BY T0."AcctCode"
