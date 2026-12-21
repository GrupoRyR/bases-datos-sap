-- Órdenes de compra de SAP Business One (solo el encabezado), para la app de Compras.
-- Conjunto COMPRAS, parte ordenes_compra (docs/contrato-robot.md §16.3). Tabla de origen: OPOR.
-- Corre tal cual en el Query Manager de SAP B1, en SEGUREX y en HBT_SDERIVADOS:
-- sin parámetros y con nombres de tabla sin esquema (lo pone la conexión).
--
-- Llave natural: "doc_entry". Los alias son los nombres del contrato, en su orden.
--
-- Ventana sin parámetros: las órdenes con DocDate O UpdateDate desde el primer día de la ventana
-- de VENTAS (el mes en curso más los últimos 7 días del mes anterior). Así, una orden vieja que
-- se cierra o se cancela vuelve a llegar con su estado nuevo. El robot calcula ese día en HANA
-- (ventana_desde) y, en la carga inicial, cambia las dos apariciones por la fecha pedida.
--
-- referencia_app: el campo de usuario con el número de la compra en la app de Compras todavía
-- no existe en SAP; hasta entonces la expresión marcada va en NULL. Cambiarla es un PATCH del
-- contrato.
--
-- VALIDAR CON EL CATÁLOGO: que OPOR.UpdateTS exista en las dos empresas (contrato §16.5) y las
-- demás columnas, tomadas de la documentación de SAP B1, con _CATALOGO\<empresa>\columnas
-- (--catalogo) antes de la primera carga.
SELECT
    T0."DocEntry"                                   AS "doc_entry",
    T0."DocNum"                                     AS "numero_documento",
    T0."DocDate"                                    AS "fecha",
    T0."CardCode"                                   AS "codigo_proveedor",
    CASE T0."DocStatus" WHEN 'O' THEN 'abierto'
                        WHEN 'C' THEN 'cerrado' END AS "estado",
    CASE WHEN T0."CANCELED" <> 'N' THEN 'Y' ELSE 'N' END AS "cancelada",
    CAST(NULL AS NVARCHAR(50))                      AS "referencia_app", -- @referencia_app
    -- UpdateDate + UpdateTS (entero HHMMSS) como hora local de Bogotá. Sin UpdateTS
    -- se toma 00:00:00; sin UpdateDate se usa CreateDate (contrato §5.1).
    ADD_SECONDS(
        CAST(IFNULL(T0."UpdateDate", T0."CreateDate") AS TIMESTAMP),
        CASE WHEN T0."UpdateDate" IS NULL OR T0."UpdateTS" IS NULL THEN 0
             ELSE FLOOR(T0."UpdateTS" / 10000) * 3600
                  + MOD(FLOOR(T0."UpdateTS" / 100), 100) * 60
                  + MOD(T0."UpdateTS", 100)
        END)                                        AS "actualizado_en_sap"
FROM "OPOR" T0
WHERE T0."DocDate" >= ADD_DAYS(CURRENT_DATE, -6 - DAYOFMONTH(CURRENT_DATE))
   OR T0."UpdateDate" >= ADD_DAYS(CURRENT_DATE, -6 - DAYOFMONTH(CURRENT_DATE))
ORDER BY T0."DocEntry"
