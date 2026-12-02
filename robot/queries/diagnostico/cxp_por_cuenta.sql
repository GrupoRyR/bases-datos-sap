-- Diagnóstico: en qué cuentas contables están los saldos abiertos de los proveedores.
-- Va a la carpeta _DIAGNOSTICO (robot --diagnostico, las dos empresas); nunca se envía a la API.
-- El informe «Antigüedad de saldos de proveedores» de Derivados trae 51 líneas abiertas
-- que CUENTAS_POR_PAGAR no trae (facturas en USD de proveedores del exterior, pagos a
-- cuenta y asientos). CUENTAS_POR_PAGAR solo lee las cuentas de HANA_<EMP>_CUENTAS_CXP
-- (por defecto Segurex 22050505 y 22100505; Derivados 22050550, 22100505 y, desde el
-- 2026-12-02, los anticipos 13300504 y 13301505); esta cuenta dice en qué cuentas están
-- todas, para decidir cuáles agregar.
--
-- Líneas abiertas como en cuentas_por_pagar/cuentas_por_pagar.sql y saldos_favor.sql: una
-- línea del diario (JDT1) de un socio proveedor (OCRD."CardType" = 'S') con saldo
-- BalDueDeb - BalDueCred distinto de 0 (las dos partes: negativo, por pagar; positivo, a
-- favor). Sin filtro de fechas, como esas consultas: el saldo abierto de hoy. A propósito,
-- sin el filtro de cuentas, sin el de asientos excluidos y sin el de prefijo del código
-- (esas consultas solo traen los que empiezan por PN o PI): por eso sale el prefijo.
--
-- Una fila por cuenta (JDT1."Account"), tipo de transacción (JDT1."TransType": 18 factura,
-- 19 nota crédito, 30 asiento, 46 pago efectuado...), moneda y prefijo (las dos primeras
-- letras del código del socio), con las líneas, los proveedores distintos y la suma del
-- saldo en moneda local redondeada a 2 decimales. La moneda es JDT1."FCCurrency" (la
-- moneda extranjera de la línea) o LOCAL si no tiene. Ningún nombre, NIT, documento ni
-- referencia.
--
-- Corre tal cual en el Query Manager de SAP B1 (SEGUREX y HBT_SDERIVADOS): sin parámetros
-- y con nombres de tabla sin esquema (lo pone la conexión).
-- VALIDAR CON DATOS REALES: que JDT1."FCCurrency" venga vacío en las líneas en pesos y
-- con la moneda (USD) en las de moneda extranjera; y que el informe de antigüedad de
-- saldos de proveedores se haya sacado a la fecha de hoy, para comparar con este saldo.
SELECT
    L."cuenta"                  AS "cuenta",
    L."tipo_transaccion"        AS "tipo_transaccion",
    L."moneda"                  AS "moneda",
    L."prefijo"                 AS "prefijo",
    COUNT(*)                    AS "lineas",
    COUNT(DISTINCT L."socio")   AS "proveedores",
    ROUND(SUM(L."saldo"), 2)    AS "saldo"
FROM (
    SELECT
        T0."Account"                                        AS "cuenta",
        T0."TransType"                                      AS "tipo_transaccion",
        COALESCE(NULLIF(T0."FCCurrency", ''), 'LOCAL')      AS "moneda",
        SUBSTRING(T1."CardCode", 1, 2)                      AS "prefijo",
        T0."ShortName"                                      AS "socio",
        (T0."BalDueDeb" - T0."BalDueCred")                  AS "saldo"
    FROM "JDT1" T0
    INNER JOIN "OCRD" T1 ON T0."ShortName" = T1."CardCode"
    WHERE T1."CardType" = 'S'
      AND (T0."BalDueDeb" - T0."BalDueCred") <> 0
) L
GROUP BY L."cuenta", L."tipo_transaccion", L."moneda", L."prefijo"
ORDER BY L."cuenta", L."tipo_transaccion", L."moneda", L."prefijo"
