-- Bank accounts of the suppliers Tesorería pays: one row per account in OCRB of a business
-- partner with CardType = 'S' (employees' accounts are not in SAP: they live in the payroll).
-- Dataset TESORERIA, part cuentas_bancarias (docs/contrato-robot.md §15.4). Source tables: OCRB,
-- the partner in OCRD (its default bank and account) and the bank's name in ODSC.
-- Runs as-is in the SAP B1 Query Manager, in SEGUREX and in HBT_SDERIVADOS: no parameters, no
-- WITH and table names without schema (the connection sets it).
-- THE ONLY DATA QUERY THAT READS AN ACCOUNT NUMBER: "numero" and the partner's default account
-- "cuenta_defecto". The robot keeps them only in memory: it normalizes the number, computes
-- ultimos4, huella and por_defecto, seals the number for Tesorería, signs the row and drops the
-- raw rows (robot/etl/tesoreria.py). No number goes to a CSV, the log, a state file, an error
-- or a request (contract §15.2). The diagnostic and the catalog never read these columns.
-- ODSC can repeat a BankCode (one row per country): the subquery keeps one name per code, the
-- smallest, so an account is never duplicated.
-- VALIDAR CON EL CATÁLOGO (contract §15.9), before BASES_SAP_TESORERIA is turned on: the key
-- column of OCRB, the number column, the account type column, whether OCRB has its own active
-- flag and whether the ODSC join also needs the country. Each one is marked below.
SELECT
    R0."CardCode"                                   AS "codigo_socio",
    -- VALIDAR CON EL CATÁLOGO: the stable key column of OCRB (expected AbsEntry), with
    -- COUNT(*) equal to COUNT(DISTINCT ...) in each company. Never the number.
    R0."AbsEntry"                                   AS "id_cuenta",
    R0."BankCode"                                   AS "banco_codigo",
    B."BankName"                                    AS "banco_nombre",
    -- VALIDAR CON EL CATÁLOGO: the account type column is unknown (an OCRB field or a UDF of
    -- the Colombian localization). Until the coordinator confirms the real column (§15.9) it
    -- goes as NULL; it must be in place before the switch is turned on.
    CAST(NULL AS NVARCHAR(50))                      AS "tipo_cuenta",
    -- VALIDAR CON EL CATÁLOGO: the number column of OCRB (expected Account).
    R0."Account"                                    AS "numero",
    T0."BankCode"                                   AS "banco_defecto",
    T0."DflAccount"                                 AS "cuenta_defecto",
    -- VALIDAR CON EL CATÁLOGO: whether OCRB has its own active flag. Until then every account
    -- that is in SAP is active; one that stops coming is inactivated by the API (§4.1).
    'Y'                                             AS "activo"
FROM "OCRB" R0
INNER JOIN "OCRD" T0 ON T0."CardCode" = R0."CardCode"
-- VALIDAR CON EL CATÁLOGO: whether the join to ODSC also needs the country (ODSC."CountryCod"
-- against OCRB."Country").
LEFT JOIN (
    SELECT D."BankCode", MIN(D."BankName") AS "BankName"
    FROM "ODSC" D
    GROUP BY D."BankCode"
) B ON B."BankCode" = R0."BankCode"
WHERE T0."CardType" = 'S'
ORDER BY R0."CardCode", R0."AbsEntry"
