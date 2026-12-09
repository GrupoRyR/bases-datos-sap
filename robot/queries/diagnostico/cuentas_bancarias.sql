-- Diagnóstico: cómo guarda SAP las cuentas bancarias de los socios (OCRB). Solo conteos.
-- Va a la carpeta _DIAGNOSTICO (robot --diagnostico, las dos empresas); nunca se envía a la API.
-- Pedido de Tesorería 20261203-tesoreria-008 (orden 20261204-bases-sap-030): antes de
-- extraer las cuentas de proveedores y empleados EM enmascaradas dentro de HANA, saber
-- cuántas hay, de quién son y si el número viene en claro.
--
-- Una fila por grupo del socio:
--   EM, PN, PE    proveedor activo (OCRD."CardType" = 'S') con ese prefijo del código;
--   OTRO          proveedor activo con otro prefijo;
--   INACTIVO      proveedor con validFor = 'N' o frozenFor = 'Y' (la regla de proveedores.sql);
--   NO_PROVEEDOR  fila de OCRB cuyo CardCode no es proveedor (cliente, prospecto o sin socio).
-- Columnas:
--   socios                      proveedores del grupo, tengan o no cuenta (NO_PROVEEDOR: socios
--                               distintos con cuenta);
--   socios_con_cuenta           con al menos una fila en OCRB;
--   socios_varias_cuentas       con más de una fila en OCRB;
--   cuentas                     filas de OCRB (la suma de todos los grupos es el total de OCRB);
--   cuentas_con_numero          filas con OCRB."Account" no vacío (ni en blanco);
--   socios_con_defecto          socios con OCRD."DflAccount" no vacío;
--   socios_con_defecto_cifrada  socios con OCRD."EnDflAccnt" (cuenta por defecto cifrada) no vacío.
-- Un grupo sin socios no sale. Ningún número de cuenta, banco, nombre ni código de socio:
-- el código solo se usa adentro para unir y sacar el prefijo.
--
-- La columna cifrada de OCRB va aparte, en cuentas_bancarias_cifradas.sql: su nombre no
-- está confirmado y, si no existe, esta consulta igual sale.
--
-- Corre tal cual en el Query Manager de SAP B1 (SEGUREX y HBT_SDERIVADOS): sin parámetros
-- y con nombres de tabla sin esquema (lo pone la conexión).
-- VALIDAR CON DATOS REALES: el nombre de OCRB."Account" (número de cuenta, tomado de la
-- documentación de SAP B1; el catálogo de columnas ya guarda OCRB para confirmarlo); que
-- OCRB."CardCode" sea el código del socio; y que LENGTH sirva sobre OCRD."EnDflAccnt"
-- (que el catálogo muestra en OCRD) cualquiera que sea su tipo.
SELECT
    B."grupo"                                               AS "grupo",
    COUNT(*)                                                AS "socios",
    SUM(CASE WHEN B."cuentas" > 0 THEN 1 ELSE 0 END)        AS "socios_con_cuenta",
    SUM(CASE WHEN B."cuentas" > 1 THEN 1 ELSE 0 END)        AS "socios_varias_cuentas",
    SUM(B."cuentas")                                        AS "cuentas",
    SUM(B."cuentas_con_numero")                             AS "cuentas_con_numero",
    SUM(B."con_defecto")                                    AS "socios_con_defecto",
    SUM(B."con_defecto_cifrada")                            AS "socios_con_defecto_cifrada"
FROM (
    -- Proveedores, tengan o no cuentas.
    SELECT
        -- El CAST fija el largo del texto para las dos ramas del UNION.
        CAST(CASE
            WHEN T0."validFor" = 'N' OR T0."frozenFor" = 'Y' THEN 'INACTIVO'
            WHEN SUBSTRING(T0."CardCode", 1, 2) IN ('EM', 'PN', 'PE')
                THEN SUBSTRING(T0."CardCode", 1, 2)
            ELSE 'OTRO'
        END AS NVARCHAR(20))                                        AS "grupo",
        COALESCE(C."cuentas", 0)                                    AS "cuentas",
        COALESCE(C."cuentas_con_numero", 0)                         AS "cuentas_con_numero",
        CASE WHEN LENGTH(TRIM(T0."DflAccount")) > 0 THEN 1 ELSE 0 END AS "con_defecto",
        CASE WHEN LENGTH(T0."EnDflAccnt") > 0 THEN 1 ELSE 0 END      AS "con_defecto_cifrada"
    FROM "OCRD" T0
    LEFT JOIN (
        SELECT
            R0."CardCode"                                                   AS "socio",
            COUNT(*)                                                        AS "cuentas",
            SUM(CASE WHEN LENGTH(TRIM(R0."Account")) > 0 THEN 1 ELSE 0 END) AS "cuentas_con_numero"
        FROM "OCRB" R0
        GROUP BY R0."CardCode"
    ) C ON C."socio" = T0."CardCode"
    WHERE T0."CardType" = 'S'
    UNION ALL
    -- Cuentas de socios que no son proveedores, o de códigos que no están en OCRD.
    SELECT
        'NO_PROVEEDOR'                                              AS "grupo",
        C."cuentas"                                                 AS "cuentas",
        C."cuentas_con_numero"                                      AS "cuentas_con_numero",
        CASE WHEN LENGTH(TRIM(T1."DflAccount")) > 0 THEN 1 ELSE 0 END AS "con_defecto",
        CASE WHEN LENGTH(T1."EnDflAccnt") > 0 THEN 1 ELSE 0 END      AS "con_defecto_cifrada"
    FROM (
        SELECT
            R1."CardCode"                                                   AS "socio",
            COUNT(*)                                                        AS "cuentas",
            SUM(CASE WHEN LENGTH(TRIM(R1."Account")) > 0 THEN 1 ELSE 0 END) AS "cuentas_con_numero"
        FROM "OCRB" R1
        GROUP BY R1."CardCode"
    ) C
    LEFT JOIN "OCRD" T1 ON T1."CardCode" = C."socio"
    WHERE COALESCE(T1."CardType", '') <> 'S'
) B
GROUP BY B."grupo"
ORDER BY B."grupo"
