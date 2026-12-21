-- Diagnóstico: si las órdenes de compra usan dos campos de usuario, para Compras (decisión D3 de
-- bases-compras: qué campo lleva la referencia de la orden). Solo conteos. Va a la carpeta
-- _DIAGNOSTICO (robot --diagnostico, las dos empresas); nunca se envía a la API. Tarea BC-01 de
-- bases-compras (ticket 20261218-compras-018).
--
-- Todas las órdenes de compra de OPOR (abiertas, cerradas y canceladas). Una fila:
--   ordenes               cuántas órdenes;
--   id_pedido_app_lleno   U_SGX_IdPedidoApp («ID Pedido App», numérico de 6) lleno: ni NULL, ni
--                         en blanco, ni 0;
--   id_pedido_app_vacio   las demás;
--   pedido_interno_lleno  U_hbt_NumPedidoInterno («Pedido Interno», alfanumérico de 30) con algo
--                         además de espacios;
--   pedido_interno_vacio  las demás.
-- Cualquiera de los dos campos puede no existir en una empresa (los SGX_ son de Segurex): entonces la
-- consulta falla y el robot la repite con NULL en las dos columnas de ese campo (las líneas marcadas
-- con @opor_id_pedido_app o @opor_pedido_interno, diagnostico.sql_sin_campo), primero sin cada campo
-- y después sin los dos, y lo dice en el log. Ningún número de orden, socio ni valor de los campos
-- sale de HANA: solo conteos.
--
-- Corre tal cual en el Query Manager de SAP B1 (SEGUREX y HBT_SDERIVADOS): sin parámetros y con
-- nombres de tabla sin esquema (lo pone la conexión).
-- VALIDAR CON EL CATÁLOGO: los dos campos y su tipo salen de _CATALOGO\SGX\campos_usuario
-- (2026-12-20); en Derivados no están confirmados. El CAST a texto sirve para los dos tipos.
SELECT
    COUNT(T0."DocEntry")                                                                                      AS "ordenes",
    COUNT(CASE WHEN IFNULL(TRIM(CAST(T0."U_SGX_IdPedidoApp" AS NVARCHAR(254))), '') NOT IN ('', '0') THEN 1 END)  AS "id_pedido_app_lleno",  -- @opor_id_pedido_app
    COUNT(CASE WHEN IFNULL(TRIM(CAST(T0."U_SGX_IdPedidoApp" AS NVARCHAR(254))), '') IN ('', '0') THEN 1 END)      AS "id_pedido_app_vacio",  -- @opor_id_pedido_app
    COUNT(CASE WHEN IFNULL(LENGTH(TRIM(T0."U_hbt_NumPedidoInterno")), 0) > 0 THEN 1 END)                       AS "pedido_interno_lleno",  -- @opor_pedido_interno
    COUNT(CASE WHEN IFNULL(LENGTH(TRIM(T0."U_hbt_NumPedidoInterno")), 0) = 0 THEN 1 END)                       AS "pedido_interno_vacio"  -- @opor_pedido_interno
FROM "OPOR" T0
