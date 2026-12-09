-- ============================================================================
-- COPIA de CxPWeb: CUENTAS_POR_PAGAR_WEB/etl/queries/saldos_favor.sql
-- Conjunto CUENTAS_POR_PAGAR, parte saldos_favor (docs/contrato-robot.md §14):
-- saldo abierto POSITIVO: anticipos, pagos y notas crédito sin cruzar.
-- Las etiquetas ("Código SN"...) se traducen a las columnas del contrato en
-- robot/etl/esquema.py. Corre tal cual en el Query Manager de SAP B1, en SEGUREX y en
-- HBT_SDERIVADOS (sin parámetros; el esquema lo pone la conexión).
-- NO se edita aquí: si cambia CxPWeb, se copia de nuevo, completa, debajo de este
-- bloque, con los mismos dos cambios (contrato §14.1; robot/tests/test_queries.py
-- compara el resultado con el archivo de CxPWeb):
--   1. Sin el filtro de cuentas (T0."Account" IN (...)) ni el del asiento excluido
--      (T0."TransId" <> 143851): cambian por empresa y el robot los pone afuera, por
--      las etiquetas "Cuenta visible" y "trans_id" (consultas.sql_cxp), con
--      HANA_<EMP>_CUENTAS_CXP y HANA_<EMP>_CXP_EXCLUIR_ASIENTOS. Por defecto Segurex
--      22050505 y 22100505, sin el asiento 143851; Derivados 22050550, 22100505 y sus
--      anticipos a proveedores 13300504 y 13301505 (saldo a favor: salen aquí). Las
--      2370xxxx (nómina) no entran a propósito.
--      Para verla a mano como la ve el robot, agrega esas dos condiciones al WHERE de
--      la consulta interna.
--   2. trans_id (JDT1.TransId) al final: con No. plazo (Line_ID) es la llave.
-- El filtro de prefijos del código del socio (PN y PI) queda como en CxPWeb, pero el
-- robot lo cambia al correr por los de HANA_<EMP>_CXP_PREFIJOS (consultas.sql_prefijos_cxp):
-- por defecto Segurex PN y PI, igual que aquí; Derivados además PE, sus proveedores del
-- exterior. Para verla a mano como Derivados, agrega OR T1."CardCode" LIKE 'PE%' dentro
-- de ese paréntesis.
-- Sin datos bancarios ni de transferencias (contrato §14.1).
-- VALIDAR CON DATOS REALES: --comparar en las dos empresas, Segurex contra CxPWeb y
-- Derivados contra el informe de antigüedad de saldos de proveedores (contrato §14.6).
-- ============================================================================
-- Saldos A FAVOR de los proveedores (anticipos, pagos y notas credito que no se
-- han cruzado contra la factura). Es la MISMA consulta que cxp.sql, con los mismos
-- filtros, exclusiones y las mismas 36 columnas en el mismo orden (etl/esquema.py
-- la mapea con la lista CXP). La UNICA diferencia es la condicion del saldo:
-- aqui saldo > 0; en cxp.sql, saldo < 0. Si cambia cxp.sql, cambiar esta igual.
--
-- Criterio de signo: aqui "Saldo" (col. 33), "Saldo vencido" y los rangos de
-- antiguedad vienen en POSITIVO (a favor de SEGUREX). "Por pagar" (col. 35) es el
-- saldo con el signo invertido, asi que aqui sale NEGATIVO: no se debe sumar.
--
-- Uso: la vista v_posibles_pagos_hechos (supabase/03_saldos_favor.sql) cruza estos
-- saldos contra las facturas abiertas de cxp para detectar pagos ya hechos que
-- falta cruzar en SAP. NO entra al reporte de cuentas por pagar.
--
-- Alcance (igual que cxp.sql):
--   * Solo proveedores PN (nacionales) y PI (internacionales).
--   * 22050505 = proveedores nacionales, 22100505 = proveedores del exterior.
--   * Se excluye el asiento 136536 (TransId 143851).
--
-- Se ejecuta tal cual desde el Query Manager de SAP Business One: sin parametros.
SELECT
    X."Código SN",
    X."Nombre SN",
    X."Nit",
    X."Grupo",
    X."Municipio",
    X."Cuenta visible",
    X."Tipo doc",
    X."Documento",
    X."Documento base",
    X."Referencia 1",
    X."No. referencia",
    X."Empleado ventas / compras",
    X."Total plazos",
    X."No. plazo",
    X."Condicion pago documento",
    X."Fecha contabilización",
    X."Fecha vencimiento",
    X."Fecha documento",
    X."Días",
    X."Límite crédito",
    X."Importe original",
    X."Saldo"                                                          AS "Saldo vencido",
    (X."Saldo" - X."Importe original")                                 AS "Valor abonado",
    CASE WHEN X."Días" <  0 THEN X."Saldo" ELSE 0 END                  AS "Sin vencer",
    CAST(0 AS DECIMAL(19,2))                                           AS "Valor cheques aplicados",
    CASE WHEN X."Días" BETWEEN   0 AND  30 THEN X."Saldo" ELSE 0 END   AS "0-30",
    CASE WHEN X."Días" BETWEEN  31 AND  60 THEN X."Saldo" ELSE 0 END   AS "31-60",
    CASE WHEN X."Días" BETWEEN  61 AND  90 THEN X."Saldo" ELSE 0 END   AS "61-90",
    CASE WHEN X."Días" BETWEEN  91 AND 120 THEN X."Saldo" ELSE 0 END   AS "91-120",
    CASE WHEN X."Días" BETWEEN 121 AND 150 THEN X."Saldo" ELSE 0 END   AS "121-150",
    CASE WHEN X."Días" BETWEEN 151 AND 180 THEN X."Saldo" ELSE 0 END   AS "151-180",
    CASE WHEN X."Días" > 180 THEN X."Saldo" ELSE 0 END                 AS "> 180",
    X."Saldo"                                                          AS "Saldo",
    CASE
        WHEN X."Días" <   0 THEN 'Sin vencer'
        WHEN X."Días" <=  30 THEN '0-30'
        WHEN X."Días" <=  60 THEN '31-60'
        WHEN X."Días" <=  90 THEN '61-90'
        WHEN X."Días" <= 120 THEN '91-120'
        WHEN X."Días" <= 150 THEN '121-150'
        WHEN X."Días" <= 180 THEN '151-180'
        ELSE '> 180'
    END                                                                AS "Rango",
    (- X."Saldo")                                                      AS "Por pagar",
    X."Documento original",
    X."trans_id"
FROM (
    SELECT
        T1."CardCode"                                     AS "Código SN",
        T1."CardName"                                     AS "Nombre SN",
        T1."LicTradNum"                                   AS "Nit",
        IFNULL(T2."GroupName", '')                        AS "Grupo",
        IFNULL(T1."City", '')                             AS "Municipio",
        T0."Account"                                      AS "Cuenta visible",
        -- El informe muestra en "Tipo doc" el nombre de la SERIE de numeracion
        -- (FactProv, DSS, SalIni, AsieCont), no el codigo de TransType.
        IFNULL(N."SeriesName", CAST(T0."TransType" AS VARCHAR(20)))    AS "Tipo doc",
        T0."BaseRef"                                      AS "Documento",
        CASE T0."TransType"
            WHEN 18 THEN 'Factura proveedores'
            WHEN 19 THEN 'Nota crédito de proveedor'
            WHEN 20 THEN 'Entrada de mercancías'
            WHEN 21 THEN 'Devolución de mercancías'
            WHEN 30 THEN 'Registro en el diario'
            WHEN 46 THEN 'Pago efectuado'
            ELSE CAST(T0."TransType" AS VARCHAR(30))
        END                                               AS "Documento base",
        T0."Ref1"                                         AS "Referencia 1",
        T0."Ref2"                                         AS "No. referencia",
        IFNULL(T3."SlpName", '')                          AS "Empleado ventas / compras",
        CAST(0 AS INTEGER)                                AS "Total plazos",
        T0."Line_ID"                                      AS "No. plazo",
        -- La condicion de la factura manda; si el asiento no es una factura, la del proveedor.
        COALESCE(TD."PymntGroup", T4."PymntGroup", '')    AS "Condicion pago documento",
        T0."RefDate"                                      AS "Fecha contabilización",
        T0."DueDate"                                      AS "Fecha vencimiento",
        T0."TaxDate"                                      AS "Fecha documento",
        DAYS_BETWEEN(T0."DueDate", CURRENT_DATE)          AS "Días",
        T1."CreditLine"                                   AS "Límite crédito",
        (T0."Debit" - T0."Credit")                        AS "Importe original",
        (T0."BalDueDeb" - T0."BalDueCred")                AS "Saldo",
        -- Numero de la factura del PROVEEDOR (NumAtCard). Verificado contra el
        -- Excel de junio 2026: coincide en 182 de 183 facturas aun abiertas.
        COALESCE(D18."NumAtCard", D19."NumAtCard", T0."Ref2", '')     AS "Documento original",
        T0."TransId"                                      AS "trans_id"
    FROM "JDT1" T0
    INNER JOIN "OCRD" T1  ON T0."ShortName" = T1."CardCode"
    LEFT  JOIN "OCRG" T2  ON T1."GroupCode" = T2."GroupCode"
    LEFT  JOIN "OSLP" T3  ON T1."SlpCode"   = T3."SlpCode"
    LEFT  JOIN "OCTG" T4  ON T1."GroupNum"  = T4."GroupNum"
    -- A lo sumo uno de OPCH/ORPC/OVPM casa con el TransId; OJDT casa siempre, por
    -- eso va de ultimo en el COALESCE de la serie.
    LEFT  JOIN "OPCH" D18 ON T0."TransId"   = D18."TransId"
    LEFT  JOIN "ORPC" D19 ON T0."TransId"   = D19."TransId"
    LEFT  JOIN "OVPM" D46 ON T0."TransId"   = D46."TransId"
    LEFT  JOIN "OJDT" D30 ON T0."TransId"   = D30."TransId"
    LEFT  JOIN "NNM1" N   ON N."Series"     = COALESCE(D18."Series", D19."Series", D46."Series", D30."Series")
    LEFT  JOIN "OCTG" TD  ON TD."GroupNum"  = COALESCE(D18."GroupNum", D19."GroupNum")
    WHERE T1."CardType" = 'S'
      AND (T1."CardCode" LIKE 'PN%' OR T1."CardCode" LIKE 'PI%')
      AND (T0."BalDueDeb" - T0."BalDueCred") > 0
) X
ORDER BY X."Nombre SN", X."Fecha vencimiento"
