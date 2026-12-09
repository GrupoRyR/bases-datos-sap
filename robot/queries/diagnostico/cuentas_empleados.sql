-- Diagnóstico: cómo están las cuentas bancarias de los empleados en OHEM. Solo conteos.
-- Va a la carpeta _DIAGNOSTICO (robot --diagnostico, las dos empresas); nunca se envía a la API.
-- Pedido de Tesorería 20261203-tesoreria-008 (orden 20261204-bases-sap-031): cuentas_bancarias.sql
-- mostró que ningún proveedor EM de Segurex tiene cuenta de socio; antes de diseñar la
-- extracción hay que saber si la cuenta del empleado está en OHEM y cómo se liga a su
-- proveedor EM.
--
-- Una sola fila. Empleados (OHEM):
--   empleados, activos (Active = 'Y') y retirados (termDate no nulo);
--   con_cuenta          bankAcount no vacío (ni en blanco);
--   con_cuenta_cifrada  EnBnkAcct (la cuenta cifrada) no vacío;
--   con_banco           bankCode no vacío.
-- Liga con el socio, por BPLink y por el campo de usuario U_HBT_CardCode:
--   con_bplink / con_codigo_hbt  el campo no vacío;
--   *_proveedor_em               apunta a un socio de OCRD con CardType = 'S' cuyo código
--                                empieza por EM (activo o no);
--   *_otro_socio                 apunta a otro socio de OCRD;
--   *_sin_socio                  el código no está en OCRD.
-- Proveedores EM (OCRD, CardType = 'S', código EM..., activos con la regla de
-- proveedores.sql: ni validFor = 'N' ni frozenFor = 'Y'):
--   proveedores_em_activos       cuántos hay;
--   proveedores_em_sin_empleado  cuántos no tienen ningún empleado que apunte a ellos por
--                                BPLink ni por U_HBT_CardCode.
--
-- Ningún número de cuenta, banco, nombre ni código sale de HANA: de la cuenta y el banco
-- solo se mide el largo, y los códigos solo se usan adentro para unir. La cédula no se lee
-- ni para unir; tampoco el salario ni los datos de contacto.
--
-- Corre tal cual en el Query Manager de SAP B1 (SEGUREX y HBT_SDERIVADOS): sin parámetros
-- y con nombres de tabla sin esquema (lo pone la conexión).
-- VALIDAR CON DATOS REALES: los nombres de columna salen del catálogo del 2026-12-04; que
-- Active valga 'Y' o 'N'; que BPLink y U_HBT_CardCode guarden el CardCode del socio; que
-- U_HBT_CardCode exista también en Derivados (si no, la parte falla sola y lo demás sigue);
-- y que LENGTH sirva sobre EnBnkAcct cualquiera que sea su tipo.
SELECT
    A."empleados"                       AS "empleados",
    A."activos"                         AS "activos",
    A."retirados"                       AS "retirados",
    A."con_cuenta"                      AS "con_cuenta",
    A."con_cuenta_cifrada"              AS "con_cuenta_cifrada",
    A."con_banco"                       AS "con_banco",
    A."con_bplink"                      AS "con_bplink",
    A."bplink_proveedor_em"             AS "bplink_proveedor_em",
    A."bplink_otro_socio"               AS "bplink_otro_socio",
    A."bplink_sin_socio"                AS "bplink_sin_socio",
    A."con_codigo_hbt"                  AS "con_codigo_hbt",
    A."codigo_hbt_proveedor_em"         AS "codigo_hbt_proveedor_em",
    A."codigo_hbt_otro_socio"           AS "codigo_hbt_otro_socio",
    A."codigo_hbt_sin_socio"            AS "codigo_hbt_sin_socio",
    P."proveedores_em_activos"          AS "proveedores_em_activos",
    P."proveedores_em_sin_empleado"     AS "proveedores_em_sin_empleado"
FROM (
    -- Una fila con los conteos de los empleados.
    SELECT
        COUNT(*)                                                                    AS "empleados",
        COALESCE(SUM(CASE WHEN E."Active" = 'Y' THEN 1 ELSE 0 END), 0)               AS "activos",
        COALESCE(SUM(CASE WHEN E."termDate" IS NOT NULL THEN 1 ELSE 0 END), 0)       AS "retirados",
        COALESCE(SUM(CASE WHEN LENGTH(TRIM(E."bankAcount")) > 0 THEN 1 ELSE 0 END), 0) AS "con_cuenta",
        COALESCE(SUM(CASE WHEN LENGTH(E."EnBnkAcct") > 0 THEN 1 ELSE 0 END), 0)      AS "con_cuenta_cifrada",
        COALESCE(SUM(CASE WHEN LENGTH(TRIM(E."bankCode")) > 0 THEN 1 ELSE 0 END), 0)   AS "con_banco",
        COALESCE(SUM(CASE WHEN E."liga_bp" = 1 THEN 1 ELSE 0 END), 0)                AS "con_bplink",
        COALESCE(SUM(CASE WHEN E."liga_bp" = 1 AND B."CardType" = 'S'
                               AND B."CardCode" LIKE 'EM%' THEN 1 ELSE 0 END), 0)    AS "bplink_proveedor_em",
        COALESCE(SUM(CASE WHEN E."liga_bp" = 1 AND B."CardCode" IS NOT NULL
                               AND NOT (B."CardType" = 'S' AND B."CardCode" LIKE 'EM%')
                          THEN 1 ELSE 0 END), 0)                                     AS "bplink_otro_socio",
        COALESCE(SUM(CASE WHEN E."liga_bp" = 1 AND B."CardCode" IS NULL
                          THEN 1 ELSE 0 END), 0)                                     AS "bplink_sin_socio",
        COALESCE(SUM(CASE WHEN E."liga_hbt" = 1 THEN 1 ELSE 0 END), 0)               AS "con_codigo_hbt",
        COALESCE(SUM(CASE WHEN E."liga_hbt" = 1 AND H."CardType" = 'S'
                               AND H."CardCode" LIKE 'EM%' THEN 1 ELSE 0 END), 0)    AS "codigo_hbt_proveedor_em",
        COALESCE(SUM(CASE WHEN E."liga_hbt" = 1 AND H."CardCode" IS NOT NULL
                               AND NOT (H."CardType" = 'S' AND H."CardCode" LIKE 'EM%')
                          THEN 1 ELSE 0 END), 0)                                     AS "codigo_hbt_otro_socio",
        COALESCE(SUM(CASE WHEN E."liga_hbt" = 1 AND H."CardCode" IS NULL
                          THEN 1 ELSE 0 END), 0)                                     AS "codigo_hbt_sin_socio"
    FROM (
        SELECT
            T0."Active"                                                         AS "Active",
            T0."termDate"                                                       AS "termDate",
            T0."bankAcount"                                                     AS "bankAcount",
            T0."EnBnkAcct"                                                      AS "EnBnkAcct",
            T0."bankCode"                                                       AS "bankCode",
            T0."BPLink"                                                         AS "BPLink",
            T0."U_HBT_CardCode"                                                 AS "U_HBT_CardCode",
            CASE WHEN LENGTH(TRIM(T0."BPLink")) > 0 THEN 1 ELSE 0 END           AS "liga_bp",
            CASE WHEN LENGTH(TRIM(T0."U_HBT_CardCode")) > 0 THEN 1 ELSE 0 END   AS "liga_hbt"
        FROM "OHEM" T0
    ) E
    LEFT JOIN "OCRD" B ON B."CardCode" = E."BPLink"
    LEFT JOIN "OCRD" H ON H."CardCode" = E."U_HBT_CardCode"
) A
CROSS JOIN (
    -- Una fila con los proveedores EM activos y los que ningún empleado liga.
    -- L: los códigos que ligan los empleados, sin repetir (UNION sin ALL), para que cada
    -- proveedor salga una sola vez en el LEFT JOIN.
    SELECT
        COUNT(*)                                                                    AS "proveedores_em_activos",
        COALESCE(SUM(CASE WHEN L."c" IS NULL THEN 1 ELSE 0 END), 0)                 AS "proveedores_em_sin_empleado"
    FROM "OCRD" S
    LEFT JOIN (
        SELECT X."BPLink" AS "c" FROM "OHEM" X WHERE LENGTH(TRIM(X."BPLink")) > 0
        UNION
        SELECT Y."U_HBT_CardCode" FROM "OHEM" Y WHERE LENGTH(TRIM(Y."U_HBT_CardCode")) > 0
    ) L ON L."c" = S."CardCode"
    WHERE S."CardType" = 'S'
      AND S."CardCode" LIKE 'EM%'
      AND NOT (COALESCE(S."validFor", '') = 'N' OR COALESCE(S."frozenFor", '') = 'Y')
) P
