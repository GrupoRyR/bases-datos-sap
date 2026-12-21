-- Diagnóstico: cómo está escrito el NIT de los proveedores y cuántos hay por tipo de documento,
-- para Compras y la app contable. Solo conteos. Va a la carpeta _DIAGNOSTICO (robot --diagnostico,
-- las dos empresas); nunca se envía a la API. Tarea BC-01 de bases-compras (ticket
-- 20261218-compras-018).
--
-- Proveedores: OCRD con CardType = 'S'. Cada proveedor cuenta en su grupo y en uno o dos alcances:
--   grupo    'EM' si el CardCode empieza por EM (los empleados); 'resto' los demás;
--   alcance  'todos': todos los proveedores del grupo;
--            'activos': los que no están inactivos ni congelados (ni validFor = 'N' ni
--            frozenFor = 'Y', como en maestros/proveedores.sql).
-- Filas seccion;clave;cantidad, con cantidad = cuántos proveedores:
--   tipo_documento   clave <grupo>|<alcance>|<tipo>: el U_HBT_TipDoc sin espacios a los lados, o
--                    (vacio) si está en NULL o en blanco.
--   patron_nit       clave <grupo>|<alcance>|<patrón>: el patrón del LicTradNum, uno solo por
--                    proveedor, el primero que cumple en este orden:
--                    vacio_o_na        NULL, en blanco o N/A (sin espacios a los lados y sin
--                                      importar mayúsculas);
--                    digitos_guion_dv  solo dígitos ASCII, un guion ASCII (-) y un solo dígito
--                                      después (900000001-1);
--                    solo_digitos      solo dígitos ASCII;
--                    guion_no_ascii    trae un guion que no es el ASCII: U+2010 a U+2015 (guiones y
--                                      rayas) o U+2212 (signo menos), buscados uno por uno con
--                                      LOCATE y NCHAR (8208 a 8213 y 8722);
--                    puntos_miles      dígitos ASCII en grupos de tres separados por puntos (el
--                                      primero de 1 a 3), con o sin un guion ASCII y un dígito al
--                                      final (900.000.001-1, 900.000.001);
--                    letras_o_prefijo  trae letras ASCII (A-Z, a-z), o algo que no es dígito antes
--                                      del primer guion ASCII (9000.000.001-1, NIT900000001-1);
--                    otra_puntuacion   lo demás: espacios (también al final), dos dígitos después del
--                                      guion, otros signos o letras con tilde.
--                    Salvo en vacio_o_na, el NIT se revisa tal cual, sin recortar espacios.
--   patron_por_tipo  clave <grupo>|<alcance>|<patrón>|<tipo>: los dos cruzados.
-- La clasificación se hace dentro de HANA: ningún CardCode, nombre ni NIT sale de la consulta, solo
-- el grupo, el alcance, el patrón, el tipo de documento y cuántos.
--
-- Corre tal cual en el Query Manager de SAP B1 (SEGUREX y HBT_SDERIVADOS): sin parámetros y con
-- nombres de tabla sin esquema (lo pone la conexión).
-- VALIDAR CON DATOS REALES: que validFor / frozenFor marquen de verdad los proveedores activos;
-- que U_HBT_TipDoc sea un código corto de texto (CC, CE, NIT, PA o un código de la DIAN) en las dos
-- empresas.
SELECT
    X."seccion"                    AS "seccion",
    X."clave"                      AS "clave",
    COUNT(X."seccion")             AS "cantidad"
FROM (
    -- Cada proveedor una vez por cada alcance (A) en el que entra y por cada sección (S).
    SELECT
        S."seccion",
        S."orden",
        CASE S."seccion"
            WHEN 'tipo_documento' THEN P."grupo" || '|' || A."alcance" || '|' || P."tipo_documento"
            WHEN 'patron_nit'     THEN P."grupo" || '|' || A."alcance" || '|' || P."patron"
            ELSE P."grupo" || '|' || A."alcance" || '|' || P."patron" || '|' || P."tipo_documento"
        END AS "clave"
    FROM (
        -- Los proveedores ya clasificados: de aquí no sale ningún código ni NIT.
        SELECT
            CASE WHEN T0."CardCode" LIKE 'EM%' THEN 'EM' ELSE 'resto' END AS "grupo",
            CASE WHEN IFNULL(T0."validFor", '') <> 'N' AND IFNULL(T0."frozenFor", '') <> 'Y'
                 THEN 1 ELSE 0
            END AS "activo",
            CASE WHEN IFNULL(LENGTH(TRIM(CAST(T0."U_HBT_TipDoc" AS NVARCHAR(50)))), 0) = 0 THEN '(vacio)'
                 ELSE TRIM(CAST(T0."U_HBT_TipDoc" AS NVARCHAR(50)))
            END AS "tipo_documento",
            CASE
                WHEN IFNULL(LENGTH(TRIM(T0."LicTradNum")), 0) = 0
                  OR UPPER(TRIM(T0."LicTradNum")) = 'N/A'                              THEN 'vacio_o_na'
                WHEN T0."LicTradNum" LIKE_REGEXPR '^[0-9]+-[0-9]$'                     THEN 'digitos_guion_dv'
                WHEN T0."LicTradNum" LIKE_REGEXPR '^[0-9]+$'                           THEN 'solo_digitos'
                WHEN LOCATE(T0."LicTradNum", NCHAR(8208)) > 0
                  OR LOCATE(T0."LicTradNum", NCHAR(8209)) > 0
                  OR LOCATE(T0."LicTradNum", NCHAR(8210)) > 0
                  OR LOCATE(T0."LicTradNum", NCHAR(8211)) > 0
                  OR LOCATE(T0."LicTradNum", NCHAR(8212)) > 0
                  OR LOCATE(T0."LicTradNum", NCHAR(8213)) > 0
                  OR LOCATE(T0."LicTradNum", NCHAR(8722)) > 0                          THEN 'guion_no_ascii'
                WHEN T0."LicTradNum" LIKE_REGEXPR '^[0-9]{1,3}(\.[0-9]{3})+(-[0-9]){0,1}$' THEN 'puntos_miles'
                WHEN T0."LicTradNum" LIKE_REGEXPR '[A-Za-z]|^[^-]*[^0-9-][^-]*-'       THEN 'letras_o_prefijo'
                ELSE 'otra_puntuacion'
            END AS "patron"
        FROM "OCRD" T0
        WHERE T0."CardType" = 'S'
    ) P
    INNER JOIN (
        SELECT CAST('todos' AS NVARCHAR(10)) AS "alcance" FROM "DUMMY"
        UNION ALL SELECT 'activos' FROM "DUMMY"
    ) A ON A."alcance" = 'todos' OR P."activo" = 1
    CROSS JOIN (
        SELECT CAST('tipo_documento' AS NVARCHAR(20)) AS "seccion", 1 AS "orden" FROM "DUMMY"
        UNION ALL SELECT 'patron_nit', 2 FROM "DUMMY"
        UNION ALL SELECT 'patron_por_tipo', 3 FROM "DUMMY"
    ) S
) X
GROUP BY X."orden", X."seccion", X."clave"
ORDER BY X."orden", X."clave"
