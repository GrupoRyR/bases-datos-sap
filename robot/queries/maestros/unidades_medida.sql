-- Unidades de medida de SAP Business One, para la app de Compras.
-- Conjunto MAESTROS, parte unidades_medida (docs/contrato-robot.md §5 y §16.1).
-- Tabla de origen: OUOM.
-- Corre tal cual en el Query Manager de SAP B1, en SEGUREX y en HBT_SDERIVADOS:
-- sin parámetros y con nombres de tabla sin esquema (lo pone la conexión).
-- Los alias son los nombres de columna del contrato (§5.2). El código es texto;
-- numero_interno (UomEntry) es el que usan OITM y las líneas de los documentos.
-- VALIDAR CON EL CATÁLOGO: columnas tomadas de la documentación de SAP B1 (las mismas de
-- archivo/INVENTARIO/OUOM.sql); confirmarlas con _CATALOGO\<empresa>\columnas (--catalogo)
-- antes de la primera corrida.
SELECT
    T0."UomCode"                                    AS "codigo",
    T0."UomName"                                    AS "nombre",
    T0."UomEntry"                                   AS "numero_interno",
    CASE WHEN T0."Locked" = 'N' THEN 'Y' ELSE 'N' END AS "activo"
FROM "OUOM" T0
ORDER BY T0."UomCode"
