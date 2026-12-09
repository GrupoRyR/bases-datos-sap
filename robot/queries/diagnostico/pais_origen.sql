-- Diagnóstico: país de origen de los artículos activos. Solo conteos.
-- Va a la carpeta _DIAGNOSTICO (robot --diagnostico, las dos empresas); nunca se envía a la API.
-- Orden 20261209-bases-sap-044, pedido del Panel 20261209-panel-003: antes de agregar el país de
-- origen a MAESTROS, cuántos artículos activos lo tienen en OITM."CountryOrg" y cuántos países
-- distintos hay.
--
-- Una fila con:
--   articulos_activos  artículos activos (como en maestros/articulos.sql: ni validFor = 'N' ni
--                      frozenFor = 'Y');
--   con_pais           con CountryOrg no vacío;
--   sin_pais           con CountryOrg vacío o NULL;
--   paises_distintos   valores distintos de CountryOrg, sin espacios a los lados.
-- Ningún código ni nombre de artículo, ni país, sale de HANA.
--
-- Corre tal cual en el Query Manager de SAP B1 (SEGUREX y HBT_SDERIVADOS): sin parámetros y con
-- nombres de tabla sin esquema (lo pone la conexión).
-- VALIDAR CON DATOS REALES: que CountryOrg guarde el código del país (OCRY) y no texto libre.
SELECT
    COUNT(*)                                                                    AS "articulos_activos",
    COUNT(CASE WHEN LENGTH(TRIM(T0."CountryOrg")) > 0 THEN 1 END)               AS "con_pais",
    COUNT(CASE WHEN IFNULL(LENGTH(TRIM(T0."CountryOrg")), 0) = 0 THEN 1 END)    AS "sin_pais",
    COUNT(DISTINCT CASE WHEN LENGTH(TRIM(T0."CountryOrg")) > 0
                        THEN TRIM(T0."CountryOrg") END)                         AS "paises_distintos"
FROM "OITM" T0
WHERE IFNULL(T0."validFor", '') <> 'N'
  AND IFNULL(T0."frozenFor", '') <> 'Y'
