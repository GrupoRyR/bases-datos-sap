-- Centros de costo de SAP Business One, para la app de Compras.
-- Conjunto MAESTROS, parte centros_costo (docs/contrato-robot.md §5 y §16.1).
-- Tabla de origen: OPRC.
-- Corre tal cual en el Query Manager de SAP B1, en SEGUREX y en HBT_SDERIVADOS:
-- sin parámetros y con nombres de tabla sin esquema (lo pone la conexión).
-- Los alias son los nombres de columna del contrato (§5.2). El código es texto.
-- VALIDAR CON EL CATÁLOGO: columnas tomadas de la documentación de SAP B1 (las mismas de
-- archivo/CONTABILIDAD/OPRC.sql); confirmarlas con _CATALOGO\<empresa>\columnas (--catalogo)
-- antes de la primera corrida.
SELECT
    T0."PrcCode"                                    AS "codigo",
    T0."PrcName"                                    AS "nombre",
    T0."DimCode"                                    AS "dimension",
    T0."ValidFrom"                                  AS "valido_desde",
    T0."ValidTo"                                    AS "valido_hasta",
    CASE WHEN T0."Active" = 'Y' THEN 'Y' ELSE 'N' END AS "activo"
FROM "OPRC" T0
ORDER BY T0."PrcCode"
