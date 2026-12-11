-- Diagnóstico: cuántos proveedores tienen correo, para el maestro de beneficiarios de Tesorería.
-- Solo conteos. Va a la carpeta _DIAGNOSTICO (robot --diagnostico, las dos empresas); nunca se
-- envía a la API. Orden 20261211-bases-sap-052 (tarea TB-01), tickets de Tesorería
-- 20261203-tesoreria-008 y 20261211-tesoreria-012: el correo de cada proveedor sale de
-- OCRD."E_Mail" y, si está vacío, del "E_MailL" de su contacto por defecto: la fila de OCPR con el
-- mismo CardCode y "Name" = OCRD."CntctPrsn".
--
-- Proveedores: OCRD."CardType" = 'S' y CardCode que no empieza por EM (los empleados).
-- Dos filas:
--   alcance            'todos': todos los proveedores;
--                      'activos': los que no están inactivos ni congelados (ni validFor = 'N' ni
--                      frozenFor = 'Y', como en maestros/proveedores.sql);
--   proveedores        cuántos;
--   con_correo         E_Mail no vacío (sin espacios a los lados);
--   con_correo_valido  E_Mail con una sola @, algo antes, y un punto con algo a cada lado después
--                      de ella. Revisión simple con LIKE: no valida el formato completo;
--   con_varios         E_Mail con ';' o ',' (varios correos en el campo);
--   solo_contacto      E_Mail vacío y el contacto por defecto con E_MailL no vacío;
--   con_correo_fe      U_HBT_MailRecep_FE no vacío: el correo de recepción de factura electrónica,
--                      solo para comparar. Si el campo no existe en la empresa, la consulta falla;
--                      el robot la repite con NULL en esa columna (la línea marcada con @correo_fe,
--                      diagnostico.sql_sin_correo_fe) y lo dice en el log;
--   sin_ninguno        ni E_Mail ni el E_MailL del contacto por defecto.
-- Ningún correo, nombre ni código sale de HANA: solo conteos. Si hubiera dos contactos con el
-- mismo nombre en un proveedor, vale el que tenga correo y el proveedor cuenta una vez.
--
-- Corre tal cual en el Query Manager de SAP B1 (SEGUREX y HBT_SDERIVADOS): sin parámetros y con
-- nombres de tabla sin esquema (lo pone la conexión).
-- VALIDAR CON DATOS REALES: que validFor / frozenFor marquen de verdad los proveedores activos;
-- que el contacto por defecto sea el de OCPR."Name" = OCRD."CntctPrsn"; que TRIM sirva sobre
-- U_HBT_MailRecep_FE (si es un campo de texto largo y falla, el log trae el error de HANA).
SELECT
    A."alcance"                                                                 AS "alcance",
    COUNT(T0."CardCode")                                                        AS "proveedores",
    COUNT(CASE WHEN LENGTH(TRIM(T0."E_Mail")) > 0 THEN 1 END)                   AS "con_correo",
    COUNT(CASE WHEN TRIM(T0."E_Mail") LIKE '%_@_%._%'
                AND TRIM(T0."E_Mail") NOT LIKE '%@%@%' THEN 1 END)              AS "con_correo_valido",
    COUNT(CASE WHEN T0."E_Mail" LIKE '%;%' OR T0."E_Mail" LIKE '%,%' THEN 1 END)  AS "con_varios",
    COUNT(CASE WHEN IFNULL(LENGTH(TRIM(T0."E_Mail")), 0) = 0
                AND C."largo_correo" > 0 THEN 1 END)                            AS "solo_contacto",
    COUNT(CASE WHEN LENGTH(TRIM(T0."U_HBT_MailRecep_FE")) > 0 THEN 1 END)       AS "con_correo_fe",  -- @correo_fe
    COUNT(CASE WHEN T0."CardCode" IS NOT NULL
                AND IFNULL(LENGTH(TRIM(T0."E_Mail")), 0) = 0
                AND IFNULL(C."largo_correo", 0) = 0 THEN 1 END)                 AS "sin_ninguno"
FROM (
    SELECT CAST('todos' AS NVARCHAR(10)) AS "alcance", 1 AS "orden" FROM "DUMMY"
    UNION ALL SELECT 'activos', 2 FROM "DUMMY"
) A
LEFT JOIN "OCRD" T0
       ON T0."CardType" = 'S'
      AND T0."CardCode" NOT LIKE 'EM%'
      AND (A."alcance" = 'todos'
           OR (IFNULL(T0."validFor", '') <> 'N' AND IFNULL(T0."frozenFor", '') <> 'Y'))
LEFT JOIN (
    SELECT P."CardCode", P."Name", MAX(IFNULL(LENGTH(TRIM(P."E_MailL")), 0)) AS "largo_correo"
    FROM "OCPR" P
    GROUP BY P."CardCode", P."Name"
) C ON C."CardCode" = T0."CardCode" AND C."Name" = T0."CntctPrsn"
GROUP BY A."alcance", A."orden"
ORDER BY A."orden"
