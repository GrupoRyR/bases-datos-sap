-- Diagnóstico: serie por defecto del pago efectuado (objeto 46, OVPM) en ONNM. Solo configuración.
-- Va a la carpeta _DIAGNOSTICO (robot --diagnostico, las dos empresas); nunca se envía a la API.
-- Pedido de Tesorería 20261204-tesoreria-008 (orden 20261204-bases-sap-037), junto con
-- series_pago_efectuado.sql (NNM1).
--
-- Una fila por fila de ONNM del objeto 46 (normalmente una): la serie por defecto de la empresa.
-- La que tenga cada usuario por su cuenta (NNM2) no entra.
--
-- Corre tal cual en el Query Manager de SAP B1 (SEGUREX y HBT_SDERIVADOS): sin parámetros
-- y con nombres de tabla sin esquema (lo pone la conexión).
-- VALIDAR CON DATOS REALES: ONNM no estaba en el catálogo de columnas (el robot no la leía);
-- "DfltSeries" y "ObjectCode" salen de la documentación de SAP B1. Si esta parte falla y
-- series_pago_efectuado no, casi seguro es el nombre de "DfltSeries": confírmalo en
-- _CATALOGO\<empresa>\columnas después del próximo catálogo.
SELECT
    T0."DfltSeries"  AS "serie_por_defecto"
FROM "ONNM" T0
WHERE T0."ObjectCode" = '46'
