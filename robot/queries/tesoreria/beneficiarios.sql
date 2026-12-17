-- Beneficiaries of Tesorería's payments: every business partner with CardType = 'S',
-- employees included (CardCode starting with EM).
-- Dataset TESORERIA, part beneficiarios (docs/contrato-robot.md §15.3). Source tables: OCRD and
-- the default contact in OCPR (OCPR.CardCode = OCRD.CardCode and OCPR.Name = OCRD.CntctPrsn).
-- Runs as-is in the SAP B1 Query Manager, in SEGUREX and in HBT_SDERIVADOS: no parameters, no
-- WITH and table names without schema (the connection sets it).
-- It returns the raw e-mails of the partner and of its default contact: the robot takes the
-- first valid address and computes "tipo" (empleado / proveedor) in robot/etl/tesoreria.py.
-- documento, tipo_documento and the e-mails are personal data (Ley 1581): never to the log, and
-- TESORERIA writes no CSV (contract §15.2).
-- Two contacts with the same name in one partner would duplicate the row: the subquery keeps
-- one row per CardCode and Name, with the smallest non-empty E_MailL.
-- VALIDAR CON DATOS REALES: that validFor = 'N' or frozenFor = 'Y' really marks the partner as
-- inactive (same rule as maestros/proveedores.sql, contract §5.1).
SELECT
    T0."CardCode"                                   AS "codigo",
    T0."CardName"                                   AS "nombre",
    T0."LicTradNum"                                 AS "documento",
    -- Colombian localization UDF (NVARCHAR(50)), same rule as MAESTROS (contract §5.2).
    T0."U_HBT_TipDoc"                               AS "tipo_documento",
    T0."E_Mail"                                     AS "correo_socio",
    C."E_MailL"                                     AS "correo_contacto",
    CASE WHEN T0."validFor" = 'N' OR T0."frozenFor" = 'Y'
         THEN 'N' ELSE 'Y' END                      AS "activo"
FROM "OCRD" T0
LEFT JOIN (
    SELECT P."CardCode", P."Name",
           MIN(CASE WHEN LENGTH(TRIM(P."E_MailL")) > 0 THEN P."E_MailL" END) AS "E_MailL"
    FROM "OCPR" P
    GROUP BY P."CardCode", P."Name"
) C ON C."CardCode" = T0."CardCode" AND C."Name" = T0."CntctPrsn"
WHERE T0."CardType" = 'S'
ORDER BY T0."CardCode"
