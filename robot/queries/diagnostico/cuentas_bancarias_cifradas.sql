-- Diagnóstico: cuántas cuentas bancarias de los socios (OCRB) tienen el número cifrado.
-- Solo conteos. Va a la carpeta _DIAGNOSTICO (robot --diagnostico, las dos empresas); nunca
-- se envía a la API. Pedido de Tesorería 20261203-tesoreria-008 (orden 20261204-bases-sap-030).
--
-- Aparte de cuentas_bancarias.sql a propósito: el nombre de la columna cifrada de OCRB no
-- está confirmado. Si no existe, esta parte falla sola (queda como error en el resumen) y
-- los demás conteos salen igual.
--
-- Una fila por grupo del socio, con los mismos grupos de cuentas_bancarias.sql (EM, PN, PE,
-- OTRO, INACTIVO, NO_PROVEEDOR): las filas de OCRB y cuántas tienen la columna cifrada no
-- vacía. El valor cifrado nunca sale: solo se mide su largo dentro de HANA.
--
-- Corre tal cual en el Query Manager de SAP B1 (SEGUREX y HBT_SDERIVADOS): sin parámetros
-- y con nombres de tabla sin esquema (lo pone la conexión).
-- VALIDAR CON DATOS REALES: el nombre de OCRB."EnAccount" (supuesto por analogía con
-- OCRD."EnDflAccnt"; confirmarlo en _CATALOGO\<EMPRESA>\columnas, que ya guarda OCRB) y que
-- LENGTH sirva sobre ella cualquiera que sea su tipo.
SELECT
    B."grupo"                                               AS "grupo",
    COUNT(*)                                                AS "cuentas",
    SUM(CASE WHEN LENGTH(B."cifrada") > 0 THEN 1 ELSE 0 END) AS "cuentas_cifradas"
FROM (
    SELECT
        CAST(CASE
            WHEN COALESCE(T0."CardType", '') <> 'S' THEN 'NO_PROVEEDOR'
            WHEN T0."validFor" = 'N' OR T0."frozenFor" = 'Y' THEN 'INACTIVO'
            WHEN SUBSTRING(T0."CardCode", 1, 2) IN ('EM', 'PN', 'PE')
                THEN SUBSTRING(T0."CardCode", 1, 2)
            ELSE 'OTRO'
        END AS NVARCHAR(20))                                AS "grupo",
        R0."EnAccount"                                      AS "cifrada"
    FROM "OCRB" R0
    LEFT JOIN "OCRD" T0 ON T0."CardCode" = R0."CardCode"
) B
GROUP BY B."grupo"
ORDER BY B."grupo"
