-- Diagnóstico: bancos propios de la empresa (DSC1) y su cuenta de mayor. Solo configuración.
-- Va a la carpeta _DIAGNOSTICO (robot --diagnostico, las dos empresas); nunca se envía a la API.
-- Pedido de Tesorería 20261204-tesoreria-008 (orden 20261204-bases-sap-037): la cuenta de
-- la transferencia (TransferAccount) de la plantilla DTW de pago efectuado, por banco propio.
--
-- Una fila por banco propio y cuenta de mayor:
--   banco                 código del banco (DSC1."BankCode");
--   nombre_banco          su nombre en ODSC (mismo código y mismo país que la cuenta);
--   cuenta_mayor          la cuenta de mayor de la cuenta bancaria (DSC1."GLAccount");
--   nombre_cuenta_mayor   el nombre de esa cuenta en el plan de cuentas (OACT);
--   cuentas               cuántas cuentas bancarias propias tienen ese banco y esa cuenta de mayor.
-- El número de la cuenta bancaria no se lee: ni en claro, ni cifrado, ni el IBAN
-- (test_queries.py lo prohíbe en toda consulta que lea DSC1 u ODSC, salvo el archivo BANCOS).
-- DSC1 solo guarda las cuentas de la empresa: ningún dato de clientes ni proveedores.
--
-- Corre tal cual en el Query Manager de SAP B1 (SEGUREX y HBT_SDERIVADOS): sin parámetros
-- y con nombres de tabla sin esquema (lo pone la conexión). Las columnas están en el catálogo
-- de columnas de las dos empresas (2026-12-04).
SELECT
    T0."BankCode"    AS "banco",
    B."BankName"     AS "nombre_banco",
    T0."GLAccount"   AS "cuenta_mayor",
    A."AcctName"     AS "nombre_cuenta_mayor",
    COUNT(*)         AS "cuentas"
FROM "DSC1" T0
LEFT JOIN "ODSC" B ON B."BankCode" = T0."BankCode" AND B."CountryCod" = T0."Country"
LEFT JOIN "OACT" A ON A."AcctCode" = T0."GLAccount"
GROUP BY T0."BankCode", B."BankName", T0."GLAccount", A."AcctName"
ORDER BY T0."BankCode", T0."GLAccount"
