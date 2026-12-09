-- Archivo: detalle del árbol de permisos (UPT1).
-- Carpeta USUARIOS_Y_PERMISOS (plan §5), foto completa cada domingo (aaaa-mm-dd.csv, 52 semanas).
-- Solo va a la carpeta BASES_SAP_CSV_DIR; nunca se envía a la API.
-- Corre tal cual en el Query Manager de SAP B1, en SEGUREX y en HBT_SDERIVADOS:
-- sin parámetros y con nombres de tabla sin esquema (lo pone la conexión).
-- Columnas confirmadas con _CATALOGO\<empresa>\columnas (2026-11-29, iguales en SGX y SDC).
SELECT
    T0."PermId",
    T0."FormId",
    T0."VisOrder"
FROM "UPT1" T0
ORDER BY T0."PermId", T0."FormId"
