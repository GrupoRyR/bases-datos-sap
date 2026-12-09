-- Diagnóstico: series de numeración del pago efectuado (objeto 46, OVPM). Solo configuración.
-- Va a la carpeta _DIAGNOSTICO (robot --diagnostico, las dos empresas); nunca se envía a la API.
-- Pedido de Tesorería 20261204-tesoreria-008 (orden 20261204-bases-sap-037): la serie que
-- lleva la plantilla DTW de pago efectuado.
--
-- Una fila por serie del objeto 46: su número (Series), su nombre (SeriesName), el indicador
-- de periodo (Indicator) y si está bloqueada (Locked). Nada más. La serie por defecto va
-- aparte, en series_pago_efectuado_defecto.sql (ONNM), para que esta salga aunque aquella falle.
--
-- Corre tal cual en el Query Manager de SAP B1 (SEGUREX y HBT_SDERIVADOS): sin parámetros
-- y con nombres de tabla sin esquema (lo pone la conexión). Las columnas están en el catálogo
-- de columnas de las dos empresas (2026-12-04).
SELECT
    T0."Series"      AS "serie",
    T0."SeriesName"  AS "nombre_serie",
    T0."Indicator"   AS "indicador",
    T0."Locked"      AS "bloqueada"
FROM "NNM1" T0
WHERE T0."ObjectCode" = '46'
ORDER BY T0."Series"
