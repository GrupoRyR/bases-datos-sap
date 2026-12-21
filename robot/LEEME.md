# Robot de Bases de datos SAP

Saca los datos maestros, la cartera, las ventas, los pedidos abiertos y las órdenes de compra de SAP Business One (Segurex, SGX, y Soluciones y Derivados, SDC) por la VPN Sophos, guarda un respaldo en CSV y los envía a la app. El contrato con la app está en `docs/contrato-robot.md`.

Corre en el PC de TI con Windows y Python 3.14.

## Cómo trabaja

Cada ejecución tiene dos fases, a propósito:

1. **Con VPN:** conecta Sophos, hace todas las consultas a SAP HANA y baja la VPN.
2. **Sin VPN:** escribe los CSV en `BASES_SAP_CSV_DIR` y envía las corridas a la app.

El perfil de la VPN es de túnel completo: mientras está arriba no hay internet. Por eso la VPN solo se usa mientras se consulta SAP, y nunca se habla con la app con la VPN arriba.

La VPN también la usan otros robots (cartera y cuentas por pagar). Para no bajarles el túnel:

- El robot no corre a 15 minutos o menos de sus horas: **00:00, 05:00, 06:00, 12:00 y 12:30** (Bogotá, `BASES_SAP_FRANJAS_BLOQUEADAS`).
- Un candado (`robot\state\robot.lock`) deja correr un solo proceso del robot a la vez. Guarda el pid de quien lo tiene. Si ese proceso ya no existe (murió sin soltarlo), el siguiente lo toma enseguida, lo deja en el log como error y avisa por correo (etapa `CANDADO`). En Windows también cuenta como muerto un pid que ahora es de un proceso que arrancó después del candado. Si no se puede saber si el proceso vive, o si el candado no trae pid, a las 3 horas se da por vencido y se toma.
- Un cierre nativo (por ejemplo, una violación de acceso dentro del driver de HANA) mata el proceso sin dejar error en `robot.log`. Para esos casos el robot escribe la pila de Python de cada hilo en `robot\logs\fallos_nativos.log`; ese archivo solo cambia cuando hay un cierre así, y su fecha de modificación es la del cierre. Windows también lo anota en el Visor de eventos (Aplicación, «Error de aplicación» de `pythonw.exe`).

## Instalación

Desde la carpeta `robot\`:

```powershell
py -3.14 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Configuración

1. Copia `.env.example` como `.env` en la carpeta `robot\`.
2. TI llena las credenciales: la VPN, HANA (un usuario por empresa), la llave de la API y, si quieres alertas, el correo.

3. Los precios salen de la lista pública de cada empresa, buscada por **número** (no por nombre): `HANA_SGX_LISTA_PRECIOS` (por defecto `1`) y `HANA_SDC_LISTA_PRECIOS` (vacía: Derivados todavía no tiene lista pública). Sin número, esa empresa manda su MAESTROS sin la parte `precios` (contrato §4.1): la nocturna no falla y no consulta precios. Una solicitud de solo precios de esa empresa falla al instante, en la nocturna o en la revisión de cada minuto, con un mensaje que dice qué variable poner; no arrastra a las solicitudes de todo MAESTROS de la misma empresa. Cuando Derivados defina su lista, pon su número en `HANA_SDC_LISTA_PRECIOS` y los precios vuelven solos.
4. La cartera sale de las cuentas contables de cada empresa: `HANA_SGX_CUENTAS_CARTERA` (por defecto `13050505,13050510,13051005`; la 13050510 es «Deudores comerciales difícil cobro» y con ella la cartera cuadra con el informe de cartera por edades de SAP) y `HANA_SDC_CUENTAS_CARTERA` (por defecto `13050501,13051005`), separadas por coma y solo dígitos. Casi nunca hay que tocarlas.
5. Las cuentas por pagar (contrato §14) salen de las cuentas de proveedores de cada empresa: `HANA_SGX_CUENTAS_CXP` (por defecto `22050505,22100505`, proveedores nacionales y del exterior) y `HANA_SDC_CUENTAS_CXP` (por defecto `22050550,22100505,13300504,13301505`: proveedor nacional y extranjero, y los anticipos a proveedores, que van a `saldos_favor`; las `2370xxxx` de nómina no entran a propósito). `HANA_SGX_CXP_EXCLUIR_ASIENTOS` (por defecto `143851`, decisión de tesorería) y `HANA_SDC_CXP_EXCLUIR_ASIENTOS` (por defecto ninguno) son los asientos (`TransId`) que no se traen. Separados por coma y solo dígitos; vacías, valen los de por defecto, así que para no excluir ninguno (por ejemplo, quitar el 143851 de Segurex) se pone `ninguno`. Las cuentas no aceptan `ninguno`. `HANA_SGX_CXP_PREFIJOS` (por defecto `PN,PI`, como CxPWeb) y `HANA_SDC_CXP_PREFIJOS` (por defecto `PN,PI,PE`: `PE` son los proveedores del exterior de Derivados) son los prefijos del código del socio que entran; separados por coma, solo mayúsculas y dígitos, y vacías valen los de por defecto. Un valor inválido en cualquiera de estas variables usa el de por defecto y el robot no corre hasta corregirlo (lo dice al validar la configuración). El conjunto va encendido por defecto; para apagarlo, `BASES_SAP_CUENTAS_POR_PAGAR=false`: ver «Cuentas por pagar».
6. Las ventas (facturas, notas débito y notas crédito de clientes) salen de la consulta del gestor de cartera, copiada en `queries\ventas\ventas.sql` con una sola columna propia más: `Ganancia bruta` (`GrssProfit` de `INV1`/`RIN1`, con signo), que cuadra con la del Análisis de ventas de SAP al peso. No llevan variables: en Derivados el robot cambia el id del pedido de la app (`U_SGX_IdPedidoApp`, que solo existe en Segurex) por un vacío.
7. Los pedidos abiertos (líneas de pedidos de clientes con cantidad pendiente) salen de `queries\pedidos\pedidos.sql`. Tampoco llevan variables: en Derivados el robot cambia el id del pedido de la app (`U_SGX_IdPedidoApp`) y la familia (`U_GSP_FAMILIA`), que solo existen en Segurex, por un vacío.

8. La carpeta de los CSV es `BASES_SAP_CSV_DIR`. Si no la pones, el robot usa `C:\Users\Claude\Documents\CEREBRO\SAP\BASES_DE_DATOS`, la carpeta real del PC de TI. En cualquier otro PC ponla siempre a mano, con una ruta **fuera del repo**: los CSV traen datos de SAP y nunca se suben a Git.
9. TESORERIA (contrato §15, los beneficiarios de los pagos de Tesorería) va **apagado por defecto**, al revés de las cuentas por pagar: sin la variable, vacía o en `false`, el robot no lo extrae, no lo envía, no lo compara y una solicitud suya falla como la de un conjunto desconocido; con `true` (o `1`, `si`) se enciende, pero el robot igual se niega, con la línea `TESORERIA incompleto: falta cuentas_bancarias` en el log, hasta que exista la parte `cuentas_bancarias`. Nunca escribe CSV ni entra al diagnóstico.

```
BASES_SAP_TESORERIA=false
```

El `.env` nunca se sube a Git. Los CSV quedan en `BASES_SAP_CSV_DIR`, fuera del repo.

### Cifrado con HANA (TLS)

La conexión a HANA va cifrada con TLS, como en el robot del gestor de cartera. Dos variables, las dos encendidas por defecto:

- `HANA_ENCRYPT`: cifra la conexión.
- `HANA_SSL_VALIDATE`: comprueba el certificado del servidor.

Solo `false`, `0`, `no` o `n` las apagan; vacía, ausente o con un valor que no se entiende (por ejemplo `ture`), quedan encendidas, para que un error de tipeo no apague el cifrado.

Hoy producción corre con `HANA_SSL_VALIDATE=false`: HANA no tiene un certificado disponible, así que la conexión va cifrada pero sin validar el certificado, expuesta a un intermediario activo. El robot lo deja en el log como advertencia en cada ejecución. `HANA_ENCRYPT=false` solo si el servidor no soporta TLS, y avisa a TI: el tráfico entre la VPN y HANA viajaría en claro (también queda como advertencia).

La prueba real es `run_robot.py --diagnostico`. Si el resumen no trae fallos de HANA, la conexión cifrada funciona. Al final muestra el modo configurado (`Modo TLS configurado para HANA: cifrado sí, validación de certificado no.`). Si la conexión falla por TLS, el error en `robot\logs\robot.log` explica qué cambiar. El correo solo dice que revises el log.

## Primera ejecución con SAP real

Antes de programar las tareas, corre esto desde `robot\etl` (no envía nada a la app):

```powershell
..\.venv\Scripts\python.exe run_robot.py --catalogo
..\.venv\Scripts\python.exe run_robot.py --diagnostico
```

Con lo que dejan en `_CATALOGO` y `_DIAGNOSTICO`, revisa lo que las consultas marcan como `VALIDAR CON DATOS REALES`:

- [ ] `OITM` tiene la columna `UpdateTS` (hora del cambio, `HHMMSS`).
- [ ] El número de la lista de precios **pública** en `OPLN` de cada empresa (`_DIAGNOSTICO\<empresa>\listas_precios`). Segurex: la 1 (`LISTA PUBLICO`). Derivados todavía no tiene una definida.
- [ ] `@HBT_MUNICIPIO` existe en Derivados y trae los municipios.
- [ ] `CRD1.County` guarda el código del municipio.
- [ ] `activo`: que `validFor = 'N'` o `frozenFor = 'Y'` marque de verdad a los socios y artículos inactivos.
- [ ] Los catálogos de Compras (contrato §16.1, marcados `VALIDAR CON EL CATÁLOGO`): que las columnas de `queries\maestros\cuentas_contables.sql` (`OACT`), `centros_costo.sql` (`OPRC`) y `unidades_medida.sql` (`OUOM`) estén en `_CATALOGO\<empresa>\columnas` de las dos empresas con esos nombres.
- [ ] La cartera de Derivados (cuentas 13050501 y 13051005) da las mismas cifras que el informe de cartera de SAP. Segurex usa 13050505, 13050510 y 13051005 (suma 3.629.899.418,80 en el informe de cartera por edades de SAP). La consulta es una sola (`queries\cartera\cartera.sql`) y el robot se queda con las cuentas de cada empresa.
- [x] Las ventas de cada empresa (`_DIAGNOSTICO\<empresa>\ventas`) contra el informe de ventas de SAP, por mes de `fecha_contabilizacion`, y lo que la consulta marca como `VALIDAR CON DATOS REALES` (el campo `U_SGX_IdPedidoApp` en Segurex, el pedido, el costo y el precio de lista). El resumen muestra el `ventana_desde` que dio HANA. Comprobado por el coordinador el 2026-12-09: VENTAS es igual al «Análisis de ventas» de SAP al centavo en los 15 meses de 09/2025 a 11/2026, en las dos empresas.
- [ ] Los pedidos de cada empresa (`_DIAGNOSTICO\<empresa>\pedidos`) contra el informe estándar de pedidos de cliente pendientes de SAP, sacado a la misma hora: líneas, pedidos y valor pendiente (`total_pendiente`), con los pedidos en otra moneda aparte. Y lo que la consulta marca como `VALIDAR CON DATOS REALES`: `U_SGX_IdPedidoApp` en `ORDR` y `U_GSP_FAMILIA` en `OITM` de Segurex, `LineTotal` y `GrssProfit` en pesos en un pedido en otra moneda, y `unitMsr` lleno en las dos empresas.
- [ ] PRODUCCION (`_DIAGNOSTICO\SGX\produccion_*`) contra las consultas originales del tablero, como dice el §12 del contrato, y lo que las consultas marcan como `VALIDAR CON DATOS REALES`: que `BELNR_ID`, `BELPOS_ID` y `POS_ID` sean enteros, que el despiece y las rutas no repitan su llave, qué deja una entrada de producto terminado anulada y cuánto tarda la consulta de costos. En `produccion_fecha_real`, que `PostInDocEntry` de `BEAS_ARBZEIT` ligue el reporte de tiempo con su entrada de producto terminado (`OIGN`).
- [ ] CUENTAS_POR_PAGAR (`_DIAGNOSTICO\<empresa>\cuentas_por_pagar` y `saldos_favor`), antes de su primera nocturna (contrato §14.6; `BASES_SAP_CUENTAS_POR_PAGAR` va encendido por defecto): Segurex contra CxPWeb a la misma hora (filas y `por_pagar` por cuenta) y Derivados contra el informe «Antigüedad de saldos de proveedores» de SAP (total por pagar y proveedores con saldo, por cuenta). Que `trans_id` + `no_plazo` no se repitan. Si el informe trae líneas que CUENTAS_POR_PAGAR no trae, compáralas con `_DIAGNOSTICO\<empresa>\cxp_por_cuenta` (todas las cuentas con saldo abierto de proveedores, por tipo de transacción, moneda y prefijo) para ver en qué cuentas y con qué prefijo están, y decidir cuáles agregar a `HANA_<EMP>_CUENTAS_CXP` o `HANA_<EMP>_CXP_PREFIJOS`. En Derivados ya entran por defecto los extranjeros `PE` y los anticipos de `13300504` y `13301505` (estos, en `saldos_favor`); las `2370xxxx` de nómina del informe no entran a propósito, así que no cuentan como diferencia. La consulta marca como `VALIDAR CON DATOS REALES` que `FCCurrency` venga vacío en las líneas en pesos.
- [ ] Los nombres de columna del archivo (`queries\archivo`) contra `_CATALOGO\<empresa>\columnas`.
- [ ] Cuentas bancarias de los socios (pedido de Tesorería `20261203-tesoreria-008`): en `_CATALOGO\<empresa>\columnas`, los nombres reales de las columnas de `OCRB`, sobre todo la del número (`Account`) y la cifrada (la consulta supone `EnAccount`, por analogía con `EnDflAccnt` de `OCRD`). Si `_DIAGNOSTICO\<empresa>\cuentas_bancarias_cifradas` sale con error, casi seguro es ese nombre: corrígelo en `queries\diagnostico\cuentas_bancarias_cifradas.sql` y vuelve a correr el diagnóstico. Con `cuentas_bancarias` se ve si SAP guarda el número en claro o cifrado.
- [ ] Cuentas de los empleados (mismo pedido, orden `20261204-bases-sap-031`): en `_DIAGNOSTICO\<empresa>\cuentas_empleados`, si la cuenta está en claro (`con_cuenta`) o cifrada (`con_cuenta_cifrada`) y por cuál campo se liga cada empleado a su proveedor `EM` (`BPLink` o `U_HBT_CardCode`). La consulta marca como `VALIDAR CON DATOS REALES` que `Active` valga `Y` o `N` y que esos dos campos guarden el `CardCode`. Si en Derivados falla, revisa primero que exista `U_HBT_CardCode` en `_CATALOGO\SDC\columnas`.
- [ ] Ventas frente al reporte «ventas detalladas» de SAP (pedido del Panel `20261204-panel-005`, orden `20261204-bases-sap-036`): en `_DIAGNOSTICO\SGX\ventas_vs_reporte`, que `total_reporte` dé la columna «Total» del reporte por mes y canal, y `total_robot` la de `v_ventas`. La diferencia se reparte en `total_robot_sin_fila_en_reporte` (líneas que el reporte no trae) y `total_extra_por_repeticion` (copias que el reporte suma de más), más la de fórmula (`total_formula_reporte - total_robot`).
- [ ] País de origen (pedido `20261209-panel-003`, orden `20261209-bases-sap-044`): en `_DIAGNOSTICO\<empresa>\pais_origen` y en la línea «País de origen» del log, cuántos artículos activos tienen `CountryOrg` y cuántos países distintos hay, para decidir si MAESTROS lo lleva.
- [ ] Entregas y unidades de D1 (pregunta del Panel `20261210-panel-002`, orden `20261211-bases-sap-050`): en `_DIAGNOSTICO\SDC\entregas_series` y `entregas_repetidas` y en la línea «Entregas» del log, si las «mulas» de D1 (`CN1046AS`) salen de una sola serie y si algún número de entrega se repite entre series (entonces el Panel no puede contarlas por `entrega` sola); en `_DIAGNOSTICO\<empresa>\unidades_d1` y la línea «Unidades de medida de D1», qué textos de `unitMsr` traen sus líneas, para leer las cajas por unidad. `queries\diagnostico\entregas_series.sql` marca como `VALIDAR CON DATOS REALES` que las entregas canceladas lleven `CANCELED` distinto de `N`.
- [ ] Correos de proveedores (tickets de Tesorería `20261203-tesoreria-008` y `20261211-tesoreria-012`, orden `20261211-bases-sap-052`): en `_DIAGNOSTICO\<empresa>\correos_proveedores` y en la línea «Correos de proveedores» del log, cuántos proveedores tienen correo en `E_Mail`, cuántos solo en el contacto por defecto y cuántos ninguno, para fijar la regla del correo del maestro de beneficiarios (TB-04). `queries\diagnostico\correos_proveedores.sql` marca como `VALIDAR CON DATOS REALES` el filtro de activos y el contacto por defecto; si sale el aviso de `U_HBT_MailRecep_FE`, mira su error en el log.
- [ ] Pagos efectuados (ticket de Tesorería `20261214-tesoreria-013`, orden `20261214-bases-sap-053`): en `_DIAGNOSTICO\<empresa>\pagos_efectuados` y en la línea «Pagos efectuados» del log, cuántos pagos de proveedor se cruzan con facturas, cuántos quedan a cuenta, por qué medio y desde qué cuentas se pagan. `queries\diagnostico\pagos_efectuados.sql` marca como `VALIDAR CON EL CATÁLOGO` las columnas de `VPM2` (si fallan, la parte queda en error en el resumen) y como `VALIDAR CON DATOS REALES` que el total del pago (suma de los cuatro medios) sea su `DocTotal`.
- [ ] NIT de proveedores y campos de las órdenes de compra (ticket de Compras `20261218-compras-018`, tarea BC-01 de bases-compras): en `_DIAGNOSTICO\<empresa>\nit_proveedores` y en la línea «NIT de proveedores» del log, cuántos proveedores hay por `U_HBT_TipDoc` (sobre todo CE y PA) y cómo está escrito su NIT; en `_DIAGNOSTICO\<empresa>\opor_campos` y en la línea «Campos de órdenes de compra», si las órdenes de compra usan `U_SGX_IdPedidoApp` y `U_hbt_NumPedidoInterno` (decisión D3). `queries\diagnostico\nit_proveedores.sql` marca como `VALIDAR CON DATOS REALES` el filtro de activos y que `U_HBT_TipDoc` sea un código corto; `queries\diagnostico\opor_campos.sql` marca como `VALIDAR CON EL CATÁLOGO` los dos campos en Derivados. Si sale el aviso de un campo de `OPOR`, mira su error en el log.
- [ ] Ciudad de envío (pedido `20261204-panel-004` punto 3): en `_DIAGNOSTICO\<empresa>\ciudad_envio`, cuántas facturas y notas crédito traen `CityS` y cuántas el municipio `U_HBT_MunMedS` con nombre en `@HBT_MUNICIPIO` (el que muestra el reporte de gerencia). Decidido (orden `20261204-bases-sap-037`): `Ciudad envío` de VENTAS es el nombre del municipio y, si falta, `CityS`. Los meses cargados antes de `c790afd` la tienen vacía hasta que el coordinador corre un `--complemento-ventas` de cada mes, que desde la orden `20261209-bases-sap-044` también la llena (contrato §10.5).
- [ ] Configuración de pagos (pedido de Tesorería `20261204-tesoreria-008`): si `_DIAGNOSTICO\<empresa>\series_pago_efectuado_defecto` sale con error y `series_pago_efectuado` no, casi seguro es el nombre `DfltSeries` de `ONNM`: confírmalo en `_CATALOGO\<empresa>\columnas` después del próximo catálogo (ya la lleva, porque el robot ahora lee `ONNM`) y corrígelo en `queries\diagnostico\series_pago_efectuado_defecto.sql`.
- [ ] El tamaño de `ADOC`, `ADO1`, `AJDT` y `AJD1` en `_CATALOGO\<empresa>\tablas` antes de activar `BASES_SAP_ARCHIVO_HISTORIAL_DOCUMENTOS`.

Si algo no cuadra, corrige la consulta en `robot\queries` y vuelve a correr el diagnóstico.

La primera vez, los registros del archivo (auditoría y tasas de cambio) traen **todo el historial** con la VPN arriba. Para que eso no caiga en la nocturna, córrelos una vez a mano, en una hora tranquila y fuera de las franjas:

```powershell
..\.venv\Scripts\python.exe run_robot.py --archivo registros
```

Desde ahí, cada noche solo se suman los días nuevos.

## Modos

Todos se corren desde `robot\etl` con el Python del `.venv`.

| Comando | Qué hace | Usa la API |
|---|---|---|
| `run_robot.py --completa` | Nocturna: MAESTROS, CARTERA, VENTAS, PEDIDOS y COMPRAS de las dos empresas, PRODUCCION de Segurex, CUENTAS_POR_PAGAR de las dos empresas (encendido por defecto; para apagarlo, `BASES_SAP_CUENTAS_POR_PAGAR=false`: ver «Cuentas por pagar»), TESORERIA solo con `BASES_SAP_TESORERIA=true` (punto 9 de «Configuración»), la foto diaria de cartera y los registros del archivo. Toma también las solicitudes listas. Si salió bien, al final hace la comparación diaria con SAP (ver «Comparación con SAP») | Sí |
| `run_robot.py --archivo fotos` | Domingo: fotos de las tablas del archivo y el catálogo | No |
| `run_robot.py --archivo registros` | Solo los registros del archivo (auditoría y tasas de cambio) | No |
| `run_robot.py --catalogo` | Solo el catálogo de tablas y columnas. Las columnas, solo de las tablas que leen las consultas del robot (también `OCRB`, por el diagnóstico de cuentas bancarias): nombre, tipo y largo, nunca valores | No |
| `run_robot.py --carga-produccion --desde AAAA-MM-DD` | Una vez, a mano: PRODUCCION de Segurex desde esa fecha (ver «Producción») | Sí |
| `run_robot.py --carga-compras [--empresa SGX] [--desde AAAA-MM-DD]` | Una vez, a mano: COMPRAS de las dos empresas (o de `--empresa`) desde el 2026-11-01 (o `--desde`) (ver «Compras») | Sí |
| `run_robot.py --historico-ventas --desde AAAA-MM` | Una vez, a mano: VENTAS mes por mes antes de la ventana nocturna (ver «Histórico de ventas») | Sí |
| `run_robot.py --complemento-ventas --desde AAAA-MM` | A mano: llena `kilos`, `codigo_envio`, `ciudad_envio`, `familia_gsp`, `entrega` y `unidad_medida` de VENTAS mes por mes, como el histórico (ver «Complemento de ventas») | Sí |
| `run_robot.py --diagnostico` | Extrae MAESTROS, CARTERA, VENTAS, PEDIDOS, PRODUCCION (solo Segurex), CUENTAS_POR_PAGAR y COMPRAS con sus conteos; no envía nada. Nunca lee TESORERIA. En las dos empresas cuenta además en qué cuentas están las líneas abiertas de los proveedores (`CardType` `S`, saldo distinto de 0), sin el filtro de cuentas, de asientos excluidos ni de prefijo de CUENTAS_POR_PAGAR: líneas, proveedores y saldo por cuenta, tipo de transacción, moneda (`LOCAL` o la extranjera) y prefijo del código del socio (`_DIAGNOSTICO\<empresa>\cxp_por_cuenta` y una línea del log por empresa con las cuentas y las líneas, sin montos). También en las dos empresas cuenta cómo guarda SAP las cuentas bancarias de los socios (`OCRB`), por grupo del socio (proveedores activos por prefijo `EM`, `PN`, `PE` u `OTRO`; `INACTIVO`; `NO_PROVEEDOR` para clientes o códigos sin socio): socios, socios con cuenta y con más de una, filas, filas con número y socios con cuenta por defecto en `OCRD`, en claro (`DflAccount`) o cifrada (`EnDflAccnt`) (`_DIAGNOSTICO\<empresa>\cuentas_bancarias`); y aparte, cuántas filas tienen llena la columna cifrada de `OCRB` (`_DIAGNOSTICO\<empresa>\cuentas_bancarias_cifradas`, aparte porque ese nombre no está confirmado y, si falla, lo demás sale igual). Una línea del log por cada una. Ningún número, banco ni código de socio. Y cuenta cómo están las cuentas de los empleados en `OHEM` (`_DIAGNOSTICO\<empresa>\cuentas_empleados`, una fila y una línea del log): empleados, activos (`Active = 'Y'`) y retirados (`termDate`), cuántos con cuenta en claro (`bankAcount`) o cifrada (`EnBnkAcct`) y con banco (`bankCode`), cuántos ligados a un socio por `BPLink` o por `U_HBT_CardCode` (a un proveedor `EM`, a otro socio o a un código que no está en `OCRD`) y cuántos proveedores `EM` activos no tienen ningún empleado que los ligue. De la cuenta y el banco solo se mide si están llenos; la cédula no se lee ni para unir. Para el Panel, en las dos empresas suma por mes de `DocDate` y canal las ventas del robot frente al reporte «VENTAS_DETALLADAS» de SAP (la consulta guardada de Segurex, con sus uniones: una fila por dirección de envío del cliente y solo artículos con precio en `LISTA PUBLICO`), con lo que ese reporte deja fuera y lo que repite (`_DIAGNOSTICO\<empresa>\ventas_vs_reporte` y una línea del log con las sumas de la ventana; también las líneas de solo impuesto, que VENTAS deja en 0, con la fórmula del reporte, y de las líneas que el reporte no trae, las de documentos de servicio). Compara además VENTAS neta con la contabilidad: por mes y cuenta de ingreso (clase 4), el Crédito − Débito del libro mayor (`JDT1`) por `RefDate`, partido por tipo de transacción (factura, nota crédito, asiento manual, otros) y por fecha del documento de origen, con VENTAS neta del mes al lado (`_DIAGNOSTICO\<empresa>\ventas_vs_contabilidad` y una línea del log con los meses que se apartan más de 0,5 %). Y cuenta por tipo de documento si las facturas y notas crédito traen la ciudad de envío en `CityS` o en el municipio `U_HBT_MunMedS` (`_DIAGNOSTICO\<empresa>\ciudad_envio`). Solo sumas y conteos: ningún cliente, documento ni artículo. Para la plantilla DTW de pago efectuado de Tesorería trae la configuración de pagos, con una línea del log por cada parte: las series del objeto 46 en `NNM1` (`_DIAGNOSTICO\<empresa>\series_pago_efectuado`: serie, nombre, indicador y si está bloqueada), la serie por defecto en `ONNM` (`_DIAGNOSTICO\<empresa>\series_pago_efectuado_defecto`, aparte porque `ONNM` no está confirmada en el catálogo) y los bancos propios de `DSC1` con su nombre en `ODSC`, su cuenta de mayor y el nombre de esa cuenta en `OACT`, y cuántas cuentas hay por banco y cuenta de mayor (`_DIAGNOSTICO\<empresa>\bancos_propios`). El número de cuenta bancaria no se lee. Para el Panel cuenta también los artículos activos de `OITM` (ni `validFor = 'N'` ni `frozenFor = 'Y'`, como en MAESTROS) con y sin país de origen (`CountryOrg`) y cuántos países distintos hay (`_DIAGNOSTICO\<empresa>\pais_origen` y una línea del log por empresa), sin códigos ni nombres de artículo. En Segurex cuenta además las entradas de producto terminado (`OIGN`) creadas en los últimos 30 días según su fecha: igual a la de creación, un día antes u otra diferencia (`_DIAGNOSTICO\SGX\produccion_fechas` y una línea del log). Sobre esas mismas entradas compara con su fecha (`DocDate`) otras fechas que podrían ser las del trabajo real: el `TaxDate` de la entrada y, de sus reportes de tiempo de BEAS (`BEAS_ARBZEIT` no anulados, ligados por `PostInDocEntry`), el inicio más temprano, el fin más tardío y su fecha de contabilización; por cada una cuenta las entradas con la fecha igual, un día antes, dos o más días antes, después o sin dato (`_DIAGNOSTICO\SGX\produccion_fecha_real` y una línea del log por fecha). Solo conteos, sin cantidades ni artículos. Para la pregunta del Panel `20261210-panel-002` (orden `20261211-bases-sap-050`), desde el 2025-01-01 y para D1 (`CN1046AS`): en las dos empresas, los textos de unidad de medida (`unitMsr`) de las líneas de facturas y notas crédito de D1 no canceladas, tal cual los guarda SAP, con cuántas líneas trae cada uno, de más a menos (`_DIAGNOSTICO\<empresa>\unidades_d1`: `unidad_medida;lineas`; sin líneas de D1 el CSV sale vacío y el log lo dice); y solo en Derivados, por serie, las entregas no canceladas de la ventana (por fecha de la entrega) y las de D1, que son las que son base de una línea de una factura de D1 no cancelada de la ventana (por fecha de la factura, como el Panel saca `entrega`) (`_DIAGNOSTICO\SDC\entregas_series`: `serie;nombre_serie;entregas;entregas_d1`), y cuántos números de entrega (`DocNum`) salen en más de una serie, en todas las entregas y en las de D1 (`_DIAGNOSTICO\SDC\entregas_repetidas`: `alcance;numeros_repetidos`), con una línea del log cada una. Solo conteos, textos de unidad y nombres de serie: ningún número de documento ni monto. D1 y la fecha son `SOCIO_D1` y `DESDE_D1` en `etl\diagnostico.py`; las consultas los traen marcados (`-- @socio_d1`, `-- @desde_d1`) para correr tal cual en el Query Manager. Para el maestro de beneficiarios de Tesorería (orden `20261211-bases-sap-052`, tarea TB-01), en las dos empresas cuenta los correos de los proveedores (`CardType` `S`, sin los `EM`), en todos y en los activos (ni `validFor = 'N'` ni `frozenFor = 'Y'`): cuántos tienen `E_Mail` en `OCRD`, cuántos con una sola `@` y un punto después (revisión simple), cuántos con varios correos (`;` o `,`), cuántos sin `E_Mail` pero con correo (`E_MailL`) en su contacto por defecto (`OCPR` con `Name` igual a `CntctPrsn`), cuántos con el correo de recepción de factura electrónica (`U_HBT_MailRecep_FE`, solo para comparar) y cuántos sin ninguno (`_DIAGNOSTICO\<empresa>\correos_proveedores`: `alcance;proveedores;con_correo;con_correo_valido;con_varios;solo_contacto;con_correo_fe;sin_ninguno`, y una línea «Correos de proveedores» del log por empresa). Si `U_HBT_MailRecep_FE` no existe en una empresa, la consulta se repite sin él, `con_correo_fe` sale vacío en el CSV y `null` en el log, y un aviso trae el error de HANA. Solo conteos: ningún correo, nombre ni código. Para la pregunta de Tesorería `20261214-tesoreria-013` (orden `20261214-bases-sap-053`), en las dos empresas cuenta y suma los pagos efectuados (`OVPM`) no cancelados con `DocDate` de los últimos 182 días (`_DIAGNOSTICO\<empresa>\pagos_efectuados`: `seccion;clave;pagos;total`, con `total` en moneda local redondeado a pesos, y una línea «Pagos efectuados» del log por empresa, solo con conteos). Secciones: `doc_type`, una fila por `DocType`; `cruce`, los de proveedor (`S`) con líneas de factura en `VPM2` (`con_facturas`, `InvType` 18), con otras líneas (`solo_otras_lineas`) o sin líneas o con `PayNoDoc = 'Y'` (`a_cuenta`), más `mixto` (con facturas y `NoDocSum` mayor que 0); `medio`, por transferencia, efectivo, cheque y tarjeta (un pago con dos medios cuenta en los dos); `cuenta_transferencia`, por cuenta de mayor del banco propio (`TrsfrAcct`) y `DocType`, en `<cuenta>|<DocType>`; y `muestra`, hasta 3 pagos por caso y `DocType`, del más reciente al más antiguo, en `<caso>|<DocNum>|<fecha>|<DocType>|<con facturas Y/N>` y sin total. Ningún tercero, NIT, referencia, comentario ni número de cuenta bancaria. Para Compras y la app contable (tarea BC-01 de bases-compras, ticket `20261218-compras-018`), en las dos empresas cuenta los proveedores (`OCRD` con `CardType` `S`) por grupo (`EM` si el código empieza por `EM`, `resto` los demás) y alcance (`activos`: ni `validFor = 'N'` ni `frozenFor = 'Y'`; `todos`) (`_DIAGNOSTICO\<empresa>\nit_proveedores`: `seccion;clave;cantidad`, y una línea «NIT de proveedores» del log por empresa con los totales por grupo y alcance y, de los activos sin `EM`, los patrones y los tipos). Secciones: `tipo_documento`, por `U_HBT_TipDoc` (`(vacio)` si está en blanco), en `<grupo>|<alcance>|<tipo>`; `patron_nit`, por cómo está escrito el NIT (`LicTradNum`), en `<grupo>|<alcance>|<patrón>`, con el primer patrón que cumple: `vacio_o_na` (vacío o `N/A`), `digitos_guion_dv` (dígitos, guion y un dígito, como `900000001-1`), `solo_digitos`, `guion_no_ascii` (un guion o una raya Unicode, de U+2010 a U+2015, o el signo menos U+2212, buscados con `LOCATE` y `NCHAR`), `puntos_miles` (dígitos en grupos de tres separados por puntos, con o sin guion y dígito al final, como `900.000.001-1`), `letras_o_prefijo` (letras, o algo que no es dígito antes del guion, como `9000.000.001-1`) u `otra_puntuacion` (lo demás: espacios, también al final, dos dígitos después del guion); y `patron_por_tipo`, los dos cruzados, en `<grupo>|<alcance>|<patrón>|<tipo>`. La clasificación se hace dentro de HANA: ningún código, nombre ni NIT sale de la consulta. Y cuenta las órdenes de compra (`OPOR`, todas) con `U_SGX_IdPedidoApp` lleno (ni vacío ni 0) o vacío y con `U_hbt_NumPedidoInterno` lleno o vacío (`_DIAGNOSTICO\<empresa>\opor_campos`: `ordenes;id_pedido_app_lleno;id_pedido_app_vacio;pedido_interno_lleno;pedido_interno_vacio`, y una línea «Campos de órdenes de compra» del log por empresa). Si uno de los dos campos no existe en una empresa, la consulta se repite con `NULL` en su lugar (sin cada uno y después sin los dos), sus columnas salen vacías en el CSV, el log dice «no existe en la empresa» y un aviso trae el error de HANA. Solo conteos | No |
| `run_robot.py --comparar` | Solo lee: compara los totales de MAESTROS, CARTERA, VENTAS y, salvo que esté apagado, CUENTAS_POR_PAGAR, y TESORERIA solo encendido (o los de `--conjunto`) en SAP con los de la app y guarda el resultado en la app (ver «Comparación con SAP») | Sí |
| `run_robot.py --tras-despliegue` | Lo lanza solo la revisión de cada minuto: corre los complementos pendientes de `complementos.toml` y al final la comparación de VENTAS con SAP (ver «Actualización automática») | Sí |
| `run_robot.py --vigilar` | Vigilante (03:45 y 07:00): prueba la salida a internet, corre la completa si hoy no hay una buena y avisa si no pudo reparar (ver «Vigilante») | Sí, si corre la completa |
| `revisar_solicitudes.py` | Se actualiza al commit desplegado (ver «Actualización automática»), toma hasta 20 solicitudes de la app (MAESTROS, CARTERA, VENTAS, PEDIDOS, PRODUCCION, CUENTAS_POR_PAGAR, COMPRAS o, encendido, TESORERIA) y las corre; sin solicitudes no sube la VPN | Sí |

Opciones de `run_robot.py`:

- `--empresa SGX` o `--empresa SDC`: solo esa empresa (se puede repetir). Por defecto, las dos. No va con `--vigilar`, que siempre revisa las dos.
- `--sin-vpn`: no maneja la VPN; úsalo si ya la conectaste a mano.
- `--forzar`: corre `--completa`, `--carga-produccion`, `--carga-compras`, `--historico-ventas`, `--complemento-ventas`, `--comparar`, `--archivo` o `--vigilar` aunque sea dentro de una franja bloqueada. Sin él, si arrancan dentro de una franja (por ejemplo, el PC prendió tarde), esperan a que pase. Úsalo solo si sabes que los otros robots no están corriendo. Con `--vigilar` solo salta la espera al arrancar: la completa de reparación y la cadena respetan las franjas igual (ver «Vigilante»).
- `--conjunto MAESTROS`, `--conjunto CARTERA`, `--conjunto VENTAS`, `--conjunto CUENTAS_POR_PAGAR` o `--conjunto TESORERIA`: solo con `--comparar`, compara solo ese conjunto (se puede repetir), aunque CUENTAS_POR_PAGAR esté apagado. TESORERIA apagado o incompleto se niega con una línea en el log y sale con `2`, sin tocar SAP ni la API. Por defecto, los cuatro primeros, salvo CUENTAS_POR_PAGAR si `BASES_SAP_CUENTAS_POR_PAGAR=false`, y TESORERIA si está encendido.
- `--desde` y `--hasta`: solo para `--carga-produccion` y `--carga-compras` (`--desde AAAA-MM-DD`; en compras es opcional y por defecto `2026-11-01`), `--historico-ventas` y `--complemento-ventas` (`--desde AAAA-MM`, `--hasta AAAA-MM`).

Si el robot está ocupado (otra ejecución tiene el candado), `--completa`, `--carga-produccion`, `--carga-compras`, `--historico-ventas`, `--complemento-ventas`, `--comparar`, `--tras-despliegue`, `--archivo` y `--vigilar` esperan hasta 20 minutos; `--catalogo` y `--diagnostico` salen enseguida y te piden intentar de nuevo en unos minutos.

Códigos de salida: `0` todo bien, `1` algún fallo, `2` configuración incompleta, `130` cancelado con Ctrl+C.

## Ventas

Cada corrida de VENTAS (la nocturna o una solicitud) trae el mes en curso más los últimos 7 días del mes anterior, por `fecha_contabilizacion` (`DocDate`), y la app reemplaza solo esa ventana; lo anterior no se toca (contrato §10).

- El primer día de la ventana (`ventana_desde`) lo calcula HANA con la misma expresión de la consulta, en la misma conexión, antes y después de extraer. Nunca se usa el reloj del PC.
- Si cambió entre las dos lecturas (la extracción cruzó la medianoche), se repite la extracción una vez; si vuelve a cambiar, esa corrida falla.
- Si alguna fila trae una `fecha_contabilizacion` anterior a `ventana_desde`, la corrida falla antes de enviar nada.
- `kilos` es el peso de la línea, con el signo de `cantidad` (ver «Complemento de ventas»). Solo Derivados lo trae; en Segurex va vacío.
- `codigo_envio` va después de `kilos`: el código de la dirección de envío del documento (`ShipToCode` de la factura o la nota crédito; en Derivados, el CEDI). Lo traen las dos empresas; va vacío si el documento no tiene dirección de envío.
- Las tres últimas columnas (orden `20261209-bases-sap-044`, contrato §10), en las corridas `completa`, de solicitud e `historico`:
  - `familia_gsp`: la familia de producto del artículo (`OITM.U_GSP_FAMILIA`), la «Familia» del informe gerencial de ventas; no es `familia`, que es el grupo del artículo. Solo Segurex tiene el campo: en Derivados el robot cambia la expresión marcada con `-- @familia_gsp` por un `NULL` y la columna va vacía, nunca `''`.
  - `entrega`: el número de la entrega de la que sale la línea de factura (`BaseRef` cuando `BaseType = 15`). Va vacía si la línea no sale de una entrega y en todas las notas crédito.
  - `unidad_medida`: la unidad de venta de la línea tal como la muestra SAP (`unitMsr` de la línea de la factura o la nota crédito), en las dos empresas.
- `ganancia_bruta` es la ganancia de cada línea según SAP (`GrssProfit`), con signo negativo en las notas crédito. No se calcula con el costo de inventario (`costo_total`), que se desvía cerca de 0,5 % de lo que muestra SAP. Para revisarla, suma `ganancia_bruta` del 01 al 16/11/2026 en el CSV de `VENTAS\<empresa>`: SGX 294.070.622,59 y SDC 604.768.247,13.
- Si la extracción falla antes de que HANA dé la ventana (por ejemplo, no conectó la VPN), la corrida no se puede abrir para marcarla fallida: el fallo va al correo y sus solicitudes vencen solas en la app.

## Histórico de ventas

La nocturna solo trae la ventana (el mes en curso más los últimos 7 días del anterior). Los meses de antes se cargan **una vez, a mano**, con el histórico (contrato §10.4):

```powershell
.venv\Scripts\python.exe etl\run_robot.py --historico-ventas --desde 2025-01
```

- Cada mes es un tramo y cada tramo, una corrida `historico` de VENTAS con su rango: del día 1 al último día del mes. El mes en que empieza la ventana nocturna llega solo hasta el día antes (el 24/11/2026 la ventana empieza el 25/10, así que octubre va del 01/10 al 24/10 y noviembre no se toca). Lo demás lo trae la nocturna.
- `--hasta AAAA-MM`: último mes. Por defecto, el mes en que empieza la ventana. `--empresa SGX` o `--empresa SDC`: solo esa empresa; por defecto, las dos.
- La consulta es la misma de la nocturna (`queries\ventas\ventas.sql`, que no cambia): el robot solo cambia el filtro de `DocDate` por el rango del tramo. La ventana la da HANA cuando la VPN ya está arriba.
- Primero extrae todos los tramos con la VPN arriba (consulta y `COUNT(*)` de cada tramo, en la misma conexión), baja la VPN y luego envía tramo por tramo: empresa por empresa, del mes más viejo al más nuevo.
- Cada tramo con ventas queda en `VENTAS\<empresa>\historico\<desde>_<hasta>.csv` (por ejemplo `2025-01-01_2025-01-31.csv`). La retención de 90 días no los borra.

Cuándo correrlo: con la API del histórico ya desplegada, fuera de las franjas y con tiempo, por ejemplo un día entre semana en la tarde. Respeta las franjas de los otros robots y espera el candado, como la nocturna. Además, antes de subir la VPN estima cuánto la va a tener arriba: unos 5 minutos fijos más 2 por cada mes de cada empresa (`MINUTOS_FIJOS` y `MINUTOS_POR_TRAMO` en `etl\historico.py`). Desde enero de 2025 son unos 22 meses por empresa, cerca de hora y media. Si eso no alcanza a terminar antes de la siguiente franja, espera a que la franja pase y vuelve a mirar; si ningún hueco del día alcanza, falla sin subir la VPN y te pide correrlo por partes con `--hasta`. Es una estimación: si en la práctica tarda más, sube esas dos cifras. Como puede pasar de las 3 horas de vigencia del candado, lo renueva en cada tramo.

Todos los tramos quedan en memoria hasta que baja la VPN. Si el PC se queda corto, córrelo por partes, por ejemplo un año a la vez con `--hasta`.

Al final, el log trae un resumen por empresa:

- `cargado del … al …`: la primera y la última `fecha_contabilizacion` de los tramos que la app cerró bien.
- `vacíos`: meses sin ventas en SAP. No se envían: la app nunca recibe una corrida vacía.
- `ya cargados`: meses en los que la app ya tenía ventas de esa empresa. La app responde 409 y no abre nada, así que repetir un mes ya cargado no hace daño: puedes volver a correr todo el comando sin miedo.
- `fallidos`: meses que no se cargaron, con el motivo. Un tramo que falla no frena a los demás; la corrida que alcanzó a abrirse queda fallida y el mes sigue vacío en la app. Vuelve a correr el comando: los meses cargados responden «ya cargado» y solo se cargan los que faltan.

Sale con `1` si algún tramo falló (y avisa por correo, como la nocturna) y con `0` si no. `robot\state\ultima_ejecucion.json` lista cada tramo con su estado, sin datos de SAP.

## Complemento de ventas

Llena `kilos`, `codigo_envio`, `ciudad_envio`, `familia_gsp`, `entrega` y `unidad_medida` de VENTAS en los meses que la app ya tiene y los traen vacíos porque llegaron antes de que el robot los enviara (corrida `complemento`, contrato §10.5). Las cuatro últimas se agregaron con la orden `20261209-bases-sap-044`: salen con las mismas expresiones de la corrida completa (ver «Ventas»), así que la familia GSP va vacía en Derivados. La corre **a mano** el coordinador o el usuario, no una tarea programada:

```powershell
.venv\Scripts\python.exe etl\run_robot.py --complemento-ventas --desde 2025-01
```

Las seis columnas salen de `queries\ventas\ventas.sql`, la misma consulta de la nocturna, las solicitudes y el histórico, que también las envían. `ciudad_envio`, `familia_gsp`, `entrega` y `unidad_medida` se explican en «Ventas»; `kilos` y `codigo_envio`, aquí:

- **`kilos`** es la columna «Tot KG» de la consulta guardada «AnálisisVentas-1» de Derivados: en las facturas, `INV1.Quantity * OITM.NumInSale`, y en las notas crédito lo mismo por `-1`. En la consulta es la columna `"Kilos"`, marcada con `-- @kilos`: `X."Quantity" * T4."NumInSale" * X."Signo"`, con el mismo signo de `cantidad` y `OITM` unida por el artículo sin perder líneas. Una línea sin artículo o sin `NumInSale` sale con `kilos` vacío.
- **Los kilos solo son de verdad en Derivados.** En Segurex no está confirmado que `NumInSale` sean kilos, así que el robot cambia la expresión marcada por un `NULL` y Segurex envía `kilos` vacío. La lista de empresas con kilos está en `EMPRESAS_CON_KILOS` (`etl\consultas.py`).
- **`codigo_envio`** es el código de la dirección de envío del documento (`ShipToCode` de la factura o la nota crédito; en Derivados, el CEDI), en la columna `"Código envío"`. Es de verdad en las dos empresas; va vacío si el documento no tiene dirección de envío.
- **Los kilos pueden no cuadrar con el informe de SAP.** «AnálisisVentas-1» solo toma las facturas de las series 4, 118 y 120; `ventas.sql` no filtra por serie (trae todas las facturas y notas crédito). Los totales de kilos de un mes pueden ser mayores que los del informe.
- Si alguien quita la columna de kilos de la consulta, el modo no corre: el robot sale con `2` (configuración) antes de esperar el candado o subir la VPN, guarda el motivo en el estado y no envía nada. Nunca manda kilos inventados.

Cómo corre el modo:

- Va como el histórico: un tramo por mes, de `--desde` a `--hasta`, hasta el día antes de la ventana nocturna. `--desde` va desde `2025-01` (contrato §10.5); uno anterior no corre. `--hasta AAAA-MM` y `--empresa SGX` o `--empresa SDC` funcionan igual; sin `--empresa` corre las dos. La ventana la da HANA cuando la VPN ya está arriba.
- Con la VPN arriba trae de cada tramo solo la llave de la venta (`tipo_objeto`, `doc_entry`, `linea`), `fecha_contabilizacion` y las seis columnas que llena, con el `COUNT(*)` en la misma conexión. Luego baja la VPN y envía cada tramo como una corrida `complemento`: empresa por empresa, del mes más viejo al más nuevo.
- No escribe CSV: el respaldo de esas ventas ya es el del histórico.
- Un tramo sin ventas en SAP no se envía. Una línea sin peso o sin dirección de envío en SAP va con ese valor vacío y la app lo guarda vacío. Un tramo que falla no frena a los demás; si la corrida alcanzó a abrirse, queda fallida.
- La app solo cambia esas seis columnas de las líneas que ya tiene, también cuando llegan vacías. Si las del tramo no cuadran con las suyas, el cierre falla y el motivo dice cuántas `sobran` (llegaron y la app no las tiene) y cuántas `faltan` (la app las tiene y no llegaron). Suele querer decir que ese mes cambió en SAP después del histórico.
- Repetir un mes no hace daño: vuelve a escribir los mismos valores. Si algo falló, vuelve a correr el comando.

Cuándo correrlo: con la API de la corrida `complemento` desplegada, fuera de las franjas. Respeta las franjas de los otros robots y espera el candado, como el histórico. Antes de subir la VPN estima cuánto la va a tener arriba: 2 minutos fijos más 10 segundos por cada mes de cada empresa (`SEGUNDOS_FIJOS` y `SEGUNDOS_POR_TRAMO` en `etl\complemento.py`). Sale del histórico real del 24/11/2026, que tuvo la VPN arriba 78 segundos para 22 meses de las dos empresas, con mucha holgura: desde enero de 2025, con las dos empresas, son unos 9 minutos. Si no cabe antes de la siguiente franja, espera a que pase.

Al final, el log trae un resumen por empresa: cuántos tramos quedaron `llenos`, `vacíos` (sin ventas en SAP) y `fallidos`, y cuáles, con el motivo de los fallidos y sin valores de SAP. Sale con `1` si algún tramo falló (y avisa por correo) y con `0` si no. `robot\state\ultima_ejecucion.json` lista cada tramo con su estado.

## Comparación con SAP

Comprueba, sin cambiar nada, que lo que tiene la app cuadra con SAP (contrato §13). Por empresa, calcula en SAP los mismos totales que la app da en `/totales`, se los pide, compara y guarda el resultado en la app (`/comparaciones`, una por conjunto y empresa) para el coordinador y el panel:

```powershell
.venv\Scripts\python.exe etl\run_robot.py --comparar
.venv\Scripts\python.exe etl\run_robot.py --comparar --empresa SDC --conjunto VENTAS
```

Corre en tres momentos:

| Cuándo | Qué compara |
|---|---|
| A mano, `--comparar` | MAESTROS, CARTERA, VENTAS y, salvo que esté apagado, CUENTAS_POR_PAGAR; o solo los de `--conjunto` (se puede repetir) |
| Al final de cada `--tras-despliegue` (después de un despliegue o de un complemento) | Solo VENTAS, de las dos empresas |
| Una vez al día, al final de una `--completa` que salió bien | Los mismos de `--comparar` sin `--conjunto`, de las dos empresas (la comparación diaria, abajo) |

- **Solo lee.** En SAP solo corre `SELECT` (las mismas consultas de `robot\queries` que la nocturna y el histórico); nunca escribe en SAP, no abre ninguna corrida en la app y no escribe CSV. Lo único que guarda la app es el resultado de la comparación, que nunca se aplica a los datos.
- **Qué compara**, con los valores tal como el robot los envía (el mismo signo de las notas crédito, los mismos redondeos por línea y el texto vacío como vacío):
  - MAESTROS: por cada una de las quince partes (también los catálogos de Compras), las filas activas que envía la nocturna (en direcciones, todas), sin sumas ni nulos. Si la empresa no tiene lista de precios pública, `precios` va en 0, como la nocturna, que no la envía.
  - CARTERA: la cartera actual, filas y suma de `saldo`.
  - VENTAS: de enero de 2025 a **ayer** (fecha de Bogotá), mes por mes: líneas, suma de `total` y de `cantidad`, y cuántas líneas tienen `kilos` y `codigo_envio` vacíos. Hasta ayer, y no hasta hoy, porque la app tiene lo que cargó la corrida de las 02:00: las ventas que SAP contabiliza durante el día saldrían como diferencias falsas. El mismo rango va a la consulta de SAP, a `/totales` y a `/comparaciones`.
  - CUENTAS_POR_PAGAR (contrato §14.5): un grupo por parte y cuenta, `cxp-<cuenta>` y `sf-<cuenta>` (por ejemplo `cxp-22050505`), con filas, suma de `saldo` y cuántas filas tienen `fecha_vencimiento` vacía. Va salvo que `BASES_SAP_CUENTAS_POR_PAGAR=false`, y siempre con `--conjunto CUENTAS_POR_PAGAR`.
  - PEDIDOS, PRODUCCION y COMPRAS no se comparan (no tienen totales, contrato §13.2).
- Las sumas se hacen exactas y se comparan como texto con 2 decimales (`total`, `saldo`) o 6 (`cantidad`). Un mes, una parte o la cartera que está en un lado y no en el otro también es una diferencia.
- **Dos fases**, como siempre: con la VPN arriba solo consulta SAP; con la VPN abajo pide los totales a la app y guarda las comparaciones.
- Respeta las franjas de los otros robots y espera el candado hasta 20 minutos, como la nocturna (`--forzar` no espera la franja). Antes de subir la VPN estima cuánto la va a tener arriba: lo del complemento de ventas (2 minutos fijos más 10 segundos por mes de cada empresa) por VENTAS, más 30 segundos por empresa para MAESTROS, otros 30 para CARTERA y otros 30 para CUENTAS_POR_PAGAR si va (`SEGUNDOS_POR_CONJUNTO` en `etl\comparar.py`). Desde enero de 2025, MAESTROS, CARTERA y VENTAS de las dos empresas son unos 11 minutos (con CUENTAS_POR_PAGAR, uno más) y solo VENTAS unos 9; todavía no está medido con SAP. Si no cabe antes de la siguiente franja, espera a que pase.
- Si un conjunto falla en SAP o al pedir sus totales a la app, no se guarda su comparación: queda en el log y en el correo, y los demás siguen.
- El log trae una línea por conjunto y empresa: `cuadra`, `no cuadra en N grupos` con el mes o la parte y el campo que no cuadran (por ejemplo `2026-10 (filas, sumas.total)`), o `error` con el motivo. Nunca trae valores de SAP. `robot\state\ultima_ejecucion.json` lista cada comparación con su resultado.
- Sale con `0` si todo cuadra y quedó guardado, y con `1` si algo no cuadra o falló (y avisa por correo, como la nocturna).
- **Diferencias esperables:** la cartera y las cuentas por pagar cambian con cada pago del día, así que comparada a mano durante el día puede no cuadrar; en la comparación diaria va justo después de la carga. Una diferencia en un mes viejo de VENTAS suele querer decir que ese mes cambió en SAP después del histórico.

### Comparación diaria

Al final de una `--completa` que salió bien (la misma condición en que sale con `0`), en el mismo proceso y con el candado todavía tomado, el robot compara los conjuntos de `--comparar` sin `--conjunto` (MAESTROS, CARTERA, VENTAS y, salvo que esté apagado, CUENTAS_POR_PAGAR) de las dos empresas, con su propia sesión de VPN después de la de la carga:

- Una vez por día (fecha de Bogotá). El día queda en `robot\state\comparacion_diaria.json` (`fecha`), cuadre o no, junto con el resultado de la última (`ultima`: la hora, `cuadra`, `no_cuadra` o `error`, y cada conjunto con su resultado, sin datos de SAP). Una segunda completa buena el mismo día (por ejemplo, una reparación) no vuelve a comparar.
- Si la comparación no pudo correr entera (falló SAP, la VPN o la app en algún conjunto), no anota el día: la siguiente completa buena de ese día la reintenta. Si el archivo se daña o lo borras, la siguiente completa buena compara otra vez (no hace daño).
- Solo después de una completa de las dos empresas: `--completa --empresa SGX` no compara. Una completa que falló tampoco.
- Antes de subir la VPN revisa que la comparación (unos 11 minutos) quepa ya antes de la siguiente franja de los otros robots; si no cabe (por ejemplo, una nocturna que terminó a las 04:52 porque el PC prendió tarde), no espera ni compara, lo deja en el log sin avisar por correo y no anota el día, así que otra completa buena de ese día puede compararlo.
- **No cambia la completa:** su código de salida y `ultima_ejecucion.json` siguen diciendo cómo fue la carga. Si algo no cuadra o la comparación falla, queda en el log y en `comparacion_diaria.json`, y avisa por correo aparte.
- La completa no estima la duración de su fase con VPN (solo espera a que pase la franja en la que arranca), así que la comparación diaria tampoco agrega una estimación: corre a continuación, dentro del hueco de la nocturna.

## Pedidos

Cada corrida de PEDIDOS (la nocturna o una solicitud) trae todas las líneas abiertas de los pedidos de clientes de la empresa, y la app reemplaza todos sus pedidos por los recibidos: lo que ya se facturó o se cerró desaparece (contrato §11).

- Entra una línea si el pedido está abierto y no anulado, y la línea está abierta con cantidad pendiente (`OpenCreQty > 0`). No se filtra por bodega, lista de precios ni dirección.
- Las cantidades van en unidades de venta. `total_pendiente` y `ganancia_bruta_pendiente` son la parte abierta de la línea, en pesos; el margen es `SUM(ganancia_bruta_pendiente) / SUM(total_pendiente)`.
- `linea_articulo` es el grupo de artículos (`OITB`); `familia` es `U_GSP_FAMILIA`, solo en Segurex. En VENTAS, en cambio, `familia` es el grupo de artículos.
- Nunca se envía vacía: si una empresa llega con 0 pedidos abiertos, la corrida falla y los pedidos anteriores se quedan.
- La nocturna manda `conteo_sap.pedidos`, el `COUNT(*)` de la misma consulta en la misma conexión.

## Compras

Datos para la app de Compras y Proveedores (contrato §16), de las dos empresas:

- **Catálogos de MAESTROS** (§16.1), siempre en modo `todo`, en la nocturna y en la solicitud `MAESTROS` | `catalogos` (que trae también `grupos_clientes`, `condiciones_pago` y `municipios`). Como los demás catálogos, nunca se borran filas: las que no llegan quedan inactivas.

  | Parte | Origen | Columnas | `activo` |
  |---|---|---|---|
  | `cuentas_contables` | `OACT` (`queries\maestros\cuentas_contables.sql`) | `codigo` (`AcctCode`, texto), `nombre`, `codigo_formato` (`FormatCode`), `imputable` (`Postable = 'Y'`), `nivel` (`Levels`), `cuenta_padre` (`FatherNum`), `activo` | `Frozen = 'N'` |
  | `centros_costo` | `OPRC` (`queries\maestros\centros_costo.sql`) | `codigo` (`PrcCode`, texto), `nombre`, `dimension` (`DimCode`), `valido_desde`, `valido_hasta`, `activo` | `Active = 'Y'` |
  | `unidades_medida` | `OUOM` (`queries\maestros\unidades_medida.sql`) | `codigo` (`UomCode`, texto), `nombre`, `numero_interno` (`UomEntry`), `activo` | `Locked = 'N'` |

  Nunca saldos ni movimientos de `OACT`. Siguen también en las fotos de cada domingo (`CONTABILIDAD` e `INVENTARIO`). En `--comparar` cuentan como las demás partes de MAESTROS: las filas activas, sin sumas ni nulos. Las tres consultas marcan sus columnas como `VALIDAR CON EL CATÁLOGO`: antes de la primera nocturna con ellas, el coordinador las confirma con `--catalogo`.
- **Proveedores** (§16.2): `proveedores` lleva al final, después de `tipo_documento`, `bloqueado` (`frozenFor = 'Y'`; `activo` no cambia) y `correo_contacto`, el `E_MailL` del contacto por defecto (`OCPR` con el mismo `CardCode` y `Name` igual a `CntctPrsn`; si hay varios contactos con ese nombre, el menor correo no vacío), tal como llega de SAP: sin partir ni validar. `clientes` no las lleva. Ni el robot ni la app escriben correos en el log.
- **COMPRAS** (§16.3): un conjunto nuevo, de las dos empresas, con una sola parte, `ordenes_compra`: una fila por orden de compra (`OPOR`, solo el encabezado; `queries\compras\ordenes_compra.sql`).

  | Columna | Origen |
  |---|---|
  | `doc_entry` (llave) | `DocEntry` |
  | `numero_documento` | `DocNum` |
  | `fecha` | `DocDate` |
  | `codigo_proveedor` | `CardCode` |
  | `estado` | `abierto` (`DocStatus = 'O'`) o `cerrado` (`'C'`) |
  | `cancelada` | `CANCELED <> 'N'` |
  | `referencia_app` | Por ahora siempre vacía: el campo de SAP todavía no existe y la consulta trae `CAST(NULL AS NVARCHAR(50))` en la línea marcada `-- @referencia_app` |
  | `actualizado_en_sap` | `UpdateDate` y `UpdateTS`, como en MAESTROS |

  - **Ventana.** Trae las órdenes con `DocDate` **o** `UpdateDate` desde `ventana_desde`, el mismo primer día de VENTAS, calculado en HANA antes y después de la consulta (si cambió, repite una vez). Así, una orden vieja que se cierra o se cancela vuelve a llegar con su estado nuevo; por eso una fila con `fecha` anterior a `ventana_desde` no es un error.
  - Va en la nocturna de las dos empresas y en las solicitudes `COMPRAS` | `null`, siempre en modo `todo`. La app actualiza por `doc_entry` y nunca borra.
  - **Puede llegar vacía:** una ventana sin órdenes nuevas ni cambiadas se envía con 0 filas y no cambia nada.
  - La nocturna manda `conteo_sap.ordenes_compra`, el `COUNT(*)` de la misma consulta en la misma conexión. No tiene totales ni comparación.
  - Como en las demás partes, el log de la extracción solo dice cuántas filas trajo, sin números de documento ni códigos de proveedor.
  - La consulta marca como `VALIDAR CON EL CATÁLOGO` que `OPOR.UpdateTS` exista en las dos empresas: el coordinador lo confirma con `--catalogo` antes de la carga inicial.

### Carga inicial de compras

Una vez, a mano, con la API de COMPRAS ya desplegada y `OPOR.UpdateTS` confirmado con `--catalogo` (contrato §16.3 y §16.5). Desde `robot`:

```powershell
.venv\Scripts\python.exe etl\run_robot.py --carga-compras
```

Corre la completa de COMPRAS de las dos empresas con `ventana_desde` = `2026-11-01` en vez de la que da HANA: la consulta trae las órdenes con `DocDate` o `UpdateDate` desde ese día. `--empresa SGX` (o `SDC`) la corre para una sola; `--desde AAAA-MM-DD` cambia el día, del 1 de enero de 2026 a hoy. Respeta las franjas de los otros robots (salvo con `--forzar`) y espera el candado, como la nocturna. Si se corta, se puede volver a correr: la app actualiza por llave y no repite nada.

## Producción

PRODUCCION (contrato §12) trae los datos del tablero «Producción mes a mes» de Segurex, en seis partes. Es **solo de Segurex**: las tablas BEAS de las órdenes de producción no existen en Derivados, así que la nocturna, las solicitudes y el diagnóstico no la piden para SDC.

- Las consultas están en `queries\produccion`, copiadas de las del tablero con los cambios del §12: la ventana de VENTAS en vez del rango fijo, una fila por línea de entrada en el producto terminado, sin el nombre de quien reportó, los nombres del contrato y los montos con 2 decimales.
- Movimiento (`produccion_terminado`, `produccion_carga_planta`, `produccion_costos`): traen las filas con `fecha` desde el primer día de la ventana, el mismo de VENTAS. El robot pide `ventana_desde` a HANA antes y después de extraer y, si alguna fila trae una `fecha` anterior, la corrida falla antes de enviar nada. La app reemplaza solo la ventana.
- Maestros (`produccion_despiece`, `produccion_rutas`, `produccion_costeo_teorico`): todas las filas cada vez; la app las reemplaza todas.
- `produccion_costos` envía también las filas de `Material intermedio` (lo que la planta fabricó y vuelve a entrar como insumo). El panel las excluye al sumar el costo.
- Nunca se envía una parte vacía: si una llega con 0 filas, falla la corrida de PRODUCCION y no cambia nada.

### Carga inicial

Una vez, a mano y con la API de PRODUCCION ya desplegada, para que el panel tenga desde el primer día los meses que ya usa el tablero:

```powershell
.venv\Scripts\python.exe etl\run_robot.py --carga-produccion --desde 2026-08-01
```

Corre la completa de PRODUCCION de Segurex con `ventana_desde` = la fecha de `--desde` en vez de la que da HANA: las tres consultas de movimiento traen desde ese día. `--desde` va del 1 de enero de 2026 a hoy. Respeta las franjas de los otros robots (salvo con `--forzar`) y espera el candado, como la nocturna. Son unas 50 mil filas; la consulta de costos es la que más tarda.

## Cuentas por pagar

CUENTAS_POR_PAGAR (contrato §14) trae lo que cada empresa le debe a sus proveedores, de **las dos empresas**, para reemplazar a CxPWeb-ETL. Es una foto de los saldos abiertos, como la cartera del lado de los proveedores, en dos partes con las mismas 37 columnas:

- `cuentas_por_pagar`: saldo abierto negativo, lo que se debe (`saldo` y las edades en negativo, `por_pagar` en positivo). Nunca se envía vacía: con 0 filas falla la corrida y no cambia nada.
- `saldos_favor`: saldo abierto positivo (anticipos, pagos y notas crédito sin cruzar; `por_pagar` en negativo). Sí puede ir vacía.

Además:

- Las consultas están en `queries\cuentas_por_pagar`: son las de CxPWeb (`etl\queries\cxp.sql` y `saldos_favor.sql`) con dos cambios. Las cuentas y los asientos excluidos no van dentro: el robot los pone afuera por empresa (ver «Configuración»). Y traen `trans_id` (`JDT1.TransId`) al final, que con `no_plazo` es la llave. `robot\tests\test_queries.py` revisa que, quitando esos dos cambios, queden iguales a las de CxPWeb. El filtro de prefijos del código del socio sí va dentro, como en CxPWeb (`PN` y `PI`): el robot lo cambia al correr por los de `HANA_<EMP>_CXP_PREFIJOS` (en Segurex queda igual; en Derivados agrega `PE`), y si no lo encuentra una sola vez en la consulta, no corre.
- Sin datos bancarios ni de transferencias.
- Modo `todo` siempre, en la nocturna y en las solicitudes (`CUENTAS_POR_PAGAR` sin parte trae las dos). Lleva `fecha_corte` como CARTERA: ayer en la nocturna (la app guarda la foto diaria de `cuentas_por_pagar`) y hoy en una solicitud. La nocturna manda `conteo_sap` de las dos partes.
- **Interruptor.** `BASES_SAP_CUENTAS_POR_PAGAR` decide si la nocturna y la comparación por defecto lo llevan. Va encendido por defecto: sin la variable, o vacía, el robot lo lleva, así que no hay que tocar `robot\.env` (el servidor ya recibe el conjunto). Para apagarlo, la variable en `false` (o `0`, `no`); cualquier valor que no sea `true` (`1`, `si`, `yes`) también lo apaga. Con él apagado, la revisión de cada minuto igual atiende una solicitud de CUENTAS_POR_PAGAR (si la app la creó, el servidor ya lo admite); si la toma la nocturna, que no lleva el conjunto, la envía fallida con el motivo («va apagado en la nocturna», etapa `CONFIGURACION`, con correo) para que se vuelva a pedir. También con él apagado, `--comparar --conjunto CUENTAS_POR_PAGAR` lo compara y `--diagnostico` lo extrae, que solo lee y sirve para revisarlo con SAP antes de volver a encenderlo.

## Tareas programadas

Desde `robot\`, en PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\instalar_tarea.ps1
powershell -ExecutionPolicy Bypass -File scripts\instalar_tarea.ps1 -Desinstalar
```

Registra cuatro tareas con `pythonw.exe` (sin ventana), como el usuario actual y con la sesión iniciada:

| Tarea | Cuándo | Qué corre |
|---|---|---|
| `BasesSAP-Solicitudes` | Cada minuto | `revisar_solicitudes.py` |
| `BasesSAP-Nocturna` | Cada día a las 02:00 | `run_robot.py --completa` |
| `BasesSAP-Domingo` | Domingo a las 03:00 | `run_robot.py --archivo fotos` |
| `BasesSAP-Vigilante` | Cada día a las 03:45 y a las 07:00 | `run_robot.py --vigilar` |

- Las horas quedan fuera de las franjas bloqueadas. La revisión de cada minuto se salta sola las franjas y, si otra ejecución tiene el candado, ese minuto no hace nada.
- La nocturna, la del domingo y el vigilante esperan hasta 20 minutos a que termine otra ejecución.
- Si el PC estaba apagado a la hora, la tarea corre en cuanto prende.

Para lanzar una ahora: `Start-ScheduledTask -TaskName BasesSAP-Nocturna`.

## Actualización automática

El robot se actualiza solo al commit que la app dice que está desplegado, para que después de cada despliegue el PC de TI corra el mismo código.

**La primera vez** la copia del PC de TI no tiene este código: hay que traerlo a mano una sola vez, desde la raíz del repo, con `git pull --ff-only`. Desde ahí se actualiza sola.

Cuándo pasa: en la revisión de cada minuto, solo fuera de las franjas bloqueadas y con el candado tomado (ninguna otra ejecución del robot corriendo). Pregunta a la app qué commit está desplegado (`POST /version`, firmado como las demás rutas, contrato §13.1) y:

1. Si la app no dice ningún commit, o es el mismo de la copia, no hace nada.
2. Si ese mismo commit ya falló hace menos de una hora, no hace nada: ni `git fetch` ni correo (ver abajo).
3. La copia debe estar en la rama `main`.
4. Trae `origin/main` (`git fetch`), y el commit debe estar ahí.
5. Si la copia ya va adelante de ese commit, no hace nada (no es un error).
6. Solo avanza si es un avance rápido: si la copia se desvió de `origin/main`, no la toca.
7. Si cambió `requirements.txt`, **no se actualiza**: el robot nunca instala paquetes solo. Avisa que el coordinador debe actualizarlo a mano, desde `robot\` con `.venv\Scripts\python.exe -m pip install -r requirements.txt` y luego `git pull --ff-only` desde la raíz del repo. `requirements-dev.txt` no cuenta: es solo para las pruebas.
8. `git merge --ff-only` al commit y comprueba que quedó ahí.

Los archivos sin seguimiento de la copia (los que Git no conoce) no la frenan y nunca se nombran. Solo la frena lo que Git mismo rechaza: cambios locales en archivos del repo que el commit nuevo toca, o un archivo sin seguimiento que el commit nuevo traería con el mismo nombre. Antes del merge mira los archivos con seguimiento cambiados (`git status --porcelain --untracked-files=no`, solo las rutas, nunca el contenido):

- Si Git rechaza el merge, el aviso y el log los nombran, hasta 10: «La copia tiene cambios locales en archivos con seguimiento: .claude/settings.json».
- Si el merge sale bien igual (el cambio no choca con el despliegue), queda una advertencia en el log con esos archivos, para revisarlos.

Nunca toca el `.env`, nunca usa `--forzar`, nunca corre `pip` y nunca hace `git pull` ni `git reset`. Necesita `git` en el `PATH` del usuario de las tareas y las credenciales de Git que ya tenga el PC; nunca pide una contraseña (si Git la pidiera, falla).

Si se actualizó, la revisión suelta el candado, lanza `run_robot.py --tras-despliegue` en un proceso nuevo, sin ventana, que ya corre con el código nuevo, y ese minuto no toma solicitudes. Si la pregunta a la app falla (por ejemplo, la ruta todavía no existe), solo queda en el log en DEBUG y la revisión sigue como siempre.

Si la actualización falla (no está en `main`, el commit no está en `origin/main`, no es avance rápido, cambió `requirements.txt`, Git rechaza el merge o HEAD no quedó en el commit), lo deja en el log, avisa por correo y sigue con el código de hoy: las solicitudes se siguen atendiendo. Ese fallo queda en `robot\state\actualizacion.json` (fuera de Git: el commit, la hora y el motivo corto) y, mientras la app siga diciendo el mismo commit, no se vuelve a intentar ni a avisar hasta pasada una hora. Si se despliega otro commit, lo intenta enseguida. Una actualización buena, o una copia que ya está en el commit (por ejemplo, porque el coordinador la actualizó a mano), borra el fallo. Si ese archivo se daña, se toma como si no hubiera fallo (queda una advertencia en el log) y el intento siguiente lo reescribe. Un fallo de Git mismo (sin red en el `git fetch`, por ejemplo) no se recuerda: se reintenta el minuto siguiente y avisa una vez por hora.

### Complementos pendientes

`robot\complementos.toml` (está en Git) lista los complementos que el robot corre solo después de un despliegue. Hoy viene sin entradas, solo con un ejemplo en comentario. Para pedir uno, agrega una entrada y despliégala:

```toml
[[complemento]]
id = "complemento-ventas-2025-01"
modo = "complemento-ventas"
argumentos = ["--desde", "2025-01"]
```

- `id`: único y nunca reutilizado. `modo`: el modo de `run_robot.py` sin los guiones; hoy solo `complemento-ventas`. `argumentos`: sus opciones, como textos; solo `--desde`, `--hasta` y `--empresa`.
- Una entrada inválida (id repetido o vacío, otro modo, `--forzar`, `--sin-vpn`, otro modo como opción, argumentos que `run_robot.py` no acepta) queda en el log, avisa por correo una vez por hora y se salta; nunca se marca como hecha. Si el archivo no se puede leer, no corre ningún complemento.
- Lo que ya corrió queda en `robot\state\complementos.json` (fuera de Git): cada id como hecho, o como fallido en un commit con un motivo corto y sin valores de SAP. Si ese archivo se daña, no corre ningún complemento hasta que lo arregles; si lo borras, los complementos vuelven a correr (repetir un complemento de ventas no hace daño).
- Una entrada hecha no vuelve a correr. Una fallida se reintenta solo después del siguiente despliegue (otro commit), nunca cada minuto. Para correr algo otra vez, agrega una entrada con otro id.

La revisión de cada minuto lanza `--tras-despliegue` después de actualizarse y también, sin despliegue, cuando hay un complemento pendiente (la primera instalación o un reintento tras un despliegue) y su fase con VPN cabe antes de la siguiente franja. Si no cabe, no lanza nada ese minuto y lo intenta el siguiente.

### El modo `--tras-despliegue`

Es un modo programado: respeta las franjas como los otros (nunca con `--forzar`, que además no acepta, como tampoco `--empresa`, `--desde` ni `--hasta`), espera el candado hasta 20 minutos y lo renueva mientras corre. Antes de subir la VPN espera a que la suma de lo que estima cada complemento pendiente más la comparación de VENTAS quepa antes de la siguiente franja, como el complemento de ventas.

Con el candado tomado vuelve a mirar qué está pendiente (otro proceso pudo haberlo corrido) y corre cada complemento en orden, por el mismo camino del modo a mano (`--complemento-ventas` con sus argumentos, con su propia sesión de VPN). Marca cada uno como hecho o fallido en `complementos.json`; uno que falla no frena a los siguientes. El log trae una línea por complemento (`Complemento <id>: hecho` o `fallido`) y `ultima_ejecucion.json` los lista con sus tramos. Al final, siempre, corre la comparación de VENTAS con SAP de las dos empresas (ver «Comparación con SAP»; MAESTROS y CARTERA van en la comparación diaria), con su propia sesión de VPN: también si no había nada pendiente o si un complemento falló. `ultima_ejecucion.json` trae también el resultado de cada comparación. Si algún complemento falló o algo no cuadra, avisa por correo y sale con `1`.

## Vigilante

`run_robot.py --vigilar` revisa que Bases SAP tenga la completa de hoy y la repara si falta; si lo configuras, también baja una VPN pegada y relanza a los otros robots (ver más abajo). Lo corre la tarea `BasesSAP-Vigilante` a las 03:45 (después de la nocturna) y a las 07:00 (por si a las 03:45 no se pudo). Va en este orden:

1. **Red.** Prueba que la app (`BASES_SAP_API_URL`) responda por HTTPS: resuelve el nombre y pide la raíz del servidor, en el puerto de la dirección (443 si no trae). Cualquier respuesta, aunque sea un error HTTP, cuenta como salida a internet. Lo intenta hasta 3 veces, con un minuto entre intentos. Si no hay salida, no corre nada más y avisa con la etapa `RED`. Si pones el panel (`VIGILANTE_PANEL_URL`), lo prueba una vez después de la app: si no responde, solo deja un aviso en el log, porque la que decide es la app.
2. **Completa de hoy.** Si `robot\state\ultima_completa.json` dice que hoy (Bogotá) ya hubo una completa buena de las dos empresas, no hace nada. Si falta, es de otro día, terminó con fallos o fue de una sola empresa, corre la completa una vez, dentro del mismo candado. Así nunca hay dos completas buenas el mismo día: la del vigilante de las 07:00 no se repite si la de las 03:45 ya quedó bien. Antes revisa que su fase con VPN quepa antes de la siguiente franja bloqueada, contando hasta 15 minutos (la nocturna la tiene arriba de 2 a 3 minutos; `ESTIMADO_COMPLETA` en `etl\vigilante.py`). Si no cabe (por ejemplo, el vigilante de las 03:45 arrancó tarde, a las 04:40), no la corre y avisa con la etapa `COMPLETA`: la repara el vigilante siguiente, o la corres tú a mano.
3. **Aviso.** Si la completa de reparación falla, manda un solo aviso con la etapa `COMPLETA` y los nombres de las etapas que fallaron; el detalle queda en `robot\logs\robot.log`. La completa de reparación no avisa por su cuenta.

Como la nocturna, espera a que pase una franja bloqueada si arranca dentro de una (salvo con `--forzar`) y espera hasta 20 minutos el candado; si no lo consigue, avisa con la etapa `CANDADO`. Sus avisos usan el mismo correo de fallos de siempre. `--forzar` solo salta esa espera al arrancar: la completa de reparación y las tareas de la cadena revisan las franjas igual. Con `--forzar` dentro de una franja, la completa de reparación no corre y avisa con la etapa `COMPLETA` que está dentro de la franja.

La tarea la crea `scripts\instalar_tarea.ps1`, junto con las otras (ver «Tareas programadas»). Si ya las tenías instaladas, vuelve a correr el script para que agregue el vigilante, pero solo con esta versión del robot o una posterior: antes, la completa de reparación no revisaba si cabía antes de la franja de las 05:00.

En el PC de TI las variables del vigilante van solo en `robot\.env`. No edites `robot\.env.example` allí: es un archivo del repo, y con un cambio local la autoactualización no puede traer el código nuevo (su `git merge --ff-only` se niega) y el robot se queda con el código viejo. Las líneas de ejemplo llegan a `robot\.env.example` por un PR del repo.

El panel es opcional. Si quieres que el vigilante también lo pruebe, agrega esta línea a `robot\.env` (con la base del panel, siempre `https://`):

```
VIGILANTE_PANEL_URL=https://<subdominio-del-panel>
```

Sin la variable, el vigilante solo prueba la app. Con una dirección que no empiece por `https://`, el vigilante sale con error de configuración (código 2).

### VPN pegada

El perfil de Sophos es de túnel completo: si una desconexión sucia deja la VPN conectada, el PC se queda sin salida a internet. Con `VIGILANTE_REINICIAR_VPN=true`, cuando la prueba de red falla el vigilante pregunta a `sccli` si la VPN sigue conectada y, si lo está:

- Dentro de una franja bloqueada no la toca (puede ser de otro robot): avisa con la etapa `RED` diciendo que la dejó arriba.
- Fuera de las franjas, la baja con `sccli disable` aunque no la haya subido el robot, espera 30 segundos y vuelve a probar la red (otros 3 intentos). Si la red volvió, sigue con la completa de hoy; si no, avisa con la etapa `RED` diciendo que bajó la VPN y la red no volvió.

Si la VPN no está conectada, o con `--sin-vpn`, no toca nada y avisa con `RED` como siempre. Todo esto pasa con el candado del robot tomado, así que el propio robot no está usando la VPN.

Queda apagado por defecto, y así debe quedar hasta medir cuánto tardan «SAP HANA - todo» y el publicador del panel: fuera de una franja, una VPN conectada puede ser de otro robot que se pasó de su franja, y el vigilante se la bajaría. Agrega esta línea a `robot\.env` y cámbiala a `true` solo después de esa medición:

```
VIGILANTE_REINICIAR_VPN=false
```

### Cadena de los otros robots

Con Bases SAP al día (la completa de hoy ya estaba bien o la de reparación terminó bien), el vigilante puede relanzar las tareas programadas de los otros robots que también dependen de la VPN y de los datos frescos. Va en este orden, una tarea a la vez:

1. **Bases SAP.** Es la completa del vigilante, que corre dentro del mismo proceso (no se lanza su tarea por nombre: el robot tiene su propio candado tomado).
2. **«SAP HANA - todo».** Si el archivo `ia_*` más nuevo de `VIGILANTE_IA_CARPETA` está viejo, lanza la tarea `VIGILANTE_IA_TAREA` y espera a que termine. Si termina bien pero sus `ia_*` siguen sin ser de hoy, avisa.
3. **Publicador del panel.** Si el archivo `VIGILANTE_PUBLICADOR_ARCHIVO` está viejo, o si se acaba de relanzar «SAP HANA - todo», lanza la tarea `VIGILANTE_PUBLICADOR_TAREA` y espera a que termine. Ese archivo lo eliges tú: el log o el archivo de estado que el publicador escribe en cada corrida. Si termina bien pero el archivo sigue sin ser de hoy, avisa.

Cuándo está viejo un archivo: el de hoy (Bogotá) nunca. El de ayer, solo desde la hora de su robot (`VIGILANTE_IA_HORA`, `VIGILANTE_PUBLICADOR_HORA`, `HH:MM`): la hora en que ya debería estar el de hoy. Antes, su corrida de hoy todavía no toca, así que el vigilante de las 03:45 no relanza a los robots que corren después (a las 05:00, 06:00, 12:00 o 12:30). Pon la hora en que normalmente ya terminaron, no la de arranque. Uno de antier o más viejo, o ninguno, siempre está viejo.

Reglas de la cadena:

- Nunca hay dos robots de VPN a la vez: cada tarea se lanza cuando la anterior terminó, y el candado del robot sigue tomado todo el tiempo, así que Bases SAP tampoco usa la VPN mientras tanto.
- Solo lanza una tarea si su límite (`VIGILANTE_LIMITE_TAREA_MIN`) cabe antes de la siguiente franja bloqueada; si no, espera el primer hueco donde quepa, como el histórico y la comparación. Si ningún hueco del día es tan largo, avisa y no la lanza.
- Si ese hueco llega después de la hora de la tarea (`VIGILANTE_IA_HORA` o `VIGILANTE_PUBLICADOR_HORA`), no la lanza ni espera: su propia corrida ya la habrá puesto al día, y si falla la repara el vigilante siguiente. Por ejemplo, a las 03:45 no espera hasta las 06:16 para relanzar «SAP HANA - todo» si sus archivos de hoy van desde las 05:30. Lo dice en el log.
- Después de esperar un hueco vuelve a mirar el archivo de la tarea: si su robot corrió mientras tanto y ya está al día, no la lanza. El publicador que se relanza por unos `ia_*` nuevos cuenta como al día si su archivo cambió después de que terminó «SAP HANA - todo».
- Espera cada tarea hasta `VIGILANTE_LIMITE_TAREA_MIN` minutos (60 por defecto). Solo cuenta su resultado si la vio arrancar (o si su última corrida ya es la que lanzó): mientras la tarea no arranca, su resultado todavía es el de ayer. Lee el estado, la última corrida y el resultado de una sola vez, y el resultado 267009 (corriendo) cuenta como que sigue corriendo. Si termina con un código distinto de 0, o no arranca dentro del límite, avisa y no lanza la siguiente; antes de dar por no arrancada la revisa una vez más, por si arrancó tarde.
- Si se acaba el límite y la tarea sigue corriendo (o arrancó tarde, o ya lanzada no se pudo revisar), el vigilante no suelta el candado mientras corra (hasta 6 horas más, `ESPERA_MAXIMA_TRAS_LIMITE`), para que ni la revisión de cada minuto ni la nocturna suban la VPN debajo de ella; lo dice en el log. Si termina bien en esa espera, la cadena sigue; si no, avisa y no lanza la siguiente.
- En todas esas esperas renueva el candado (cada 30 segundos mientras corre una tarea, cada 10 minutos mientras espera un hueco): una cadena larga no lo deja vencer a las 3 horas.
- Si la completa de reparación falló o no hay salida a internet, no corre la cadena.
- Los avisos de la cadena salen con la etapa `CADENA`.
- No cambia nada de los otros robots: solo lanza sus tareas con `Start-ScheduledTask` y lee su estado con `Get-ScheduledTask` y `Get-ScheduledTaskInfo`. El nombre de cada tarea debe ser único en el Programador de tareas: si está en dos carpetas, no lanza ninguna y avisa.
- Si no puede renovar el candado en una espera, lo deja en el log una vez.

Está apagada hasta que la configures. Un robot de la cadena cuenta solo con su ruta y el nombre de su tarea, y entonces también necesita su hora; si pones la ruta sin la tarea (o al revés), o falta la hora o no es `HH:MM`, el vigilante sale con error de configuración (código 2). Puedes configurar solo uno de los dos. Agrega estas líneas a `robot\.env` y llénalas con las rutas y los nombres exactos de las tareas, tal como salen en el Programador de tareas:

```
VIGILANTE_IA_CARPETA=
VIGILANTE_IA_TAREA=
VIGILANTE_IA_HORA=
VIGILANTE_PUBLICADOR_ARCHIVO=
VIGILANTE_PUBLICADOR_TAREA=
VIGILANTE_PUBLICADOR_HORA=
VIGILANTE_LIMITE_TAREA_MIN=60
```

## Carpeta de CSV

Todo queda en `BASES_SAP_CSV_DIR` (UTF-8 con BOM, separador `;`):

| Ruta | Qué es | Se guarda |
|---|---|---|
| `MAESTROS\<empresa>\<parte>\aaaa-mm-dd_hhmm.csv` | Una por corrida | 90 días |
| `CARTERA\<empresa>\cartera\aaaa-mm-dd_hhmm.csv` | Una por corrida | 90 días |
| `VENTAS\<empresa>\aaaa-mm-dd_hhmm.csv` | Una por corrida | 90 días |
| `VENTAS\<empresa>\historico\aaaa-mm-dd_aaaa-mm-dd.csv` | Un tramo del histórico de ventas (ver «Histórico de ventas») | Siempre |
| `PEDIDOS\<empresa>\aaaa-mm-dd_hhmm.csv` | Una por corrida | 90 días |
| `PRODUCCION\SGX\<parte>\aaaa-mm-dd_hhmm.csv` | Una por parte y corrida | 90 días |
| `CUENTAS_POR_PAGAR\<empresa>\aaaa-mm-dd_hhmm_<parte>.csv` | Una por parte y corrida | 90 días |
| `COMPRAS\<empresa>\ordenes_compra\aaaa-mm-dd_hhmm.csv` | Una por corrida | 90 días |
| `CARTERA\<empresa>\historico\aaaa-mm-dd.csv` | Foto diaria de cartera, con fecha de corte de ayer y los días de mora contados a esa fecha | Siempre |
| `<categoría>\<empresa>\<tabla>\aaaa-mm-dd.csv` | Foto del archivo (domingo) | 52 semanas |
| `<categoría>\<empresa>\<tabla>\aaaa-mm.csv` | Registros del archivo, por mes | Siempre |
| `_CATALOGO\<empresa>\<consulta>\aaaa-mm-dd.csv` | Catálogo | 52 semanas |
| `_DIAGNOSTICO\<empresa>\<parte>\…` y `_DIAGNOSTICO\resumen\…` | Diagnóstico | 90 días |
| `.<archivo>.<letras>.tmp`, en cualquier carpeta | Temporal de una escritura que se cortó (el robot se cerró a la mitad); trae datos de SAP | 1 día: lo borra la siguiente nocturna o revisión de solicitudes |

Cada CSV se escribe primero en un temporal que luego se renombra, así que nunca queda un archivo a medias. Un temporal con menos de un día no se toca, porque otra ejecución podría estar escribiéndolo. El log solo dice cuántos temporales se borraron.

Las categorías del archivo (`AUDITORIA`, `CONTABILIDAD`, `USUARIOS_Y_PERMISOS`, `CONFIGURACION`, …) solo van a esta carpeta: nunca se envían a la app. La única excepción son `OACT`, `OPRC` y `OUOM`, que además van a MAESTROS con sus propias consultas (ver «Compras»).

Las tablas `@HBT_*` de `CONFIGURACION` se leen columna por columna y el robot salta las que parecen guardar credenciales, es decir, las que tienen `PASS`, `PWD`, `CLAVE`, `CONTRASE`, `TOKEN` o `SECRET` en el nombre, y las que tienen `KEY`, `APIKEY` o `PIN` como una parte entera del nombre (`U_PIN`, `U_API_KEY`, no `U_SHIPPING` ni `U_KEYWORD`). Cada columna saltada queda en el log.

## Registro y estado

- `robot\logs\robot.log`: el detalle de cada ejecución (rota a los 5 MB). Las contraseñas y el secreto de la API nunca se escriben: se marcan para ocultarlas apenas carga el `.env`. De un rechazo de la API solo queda el estado y los campos (`rows.12.codigo`), no su texto, que podría repetir un valor de SAP. Una revisión de solicitudes sin trabajo no escribe nada.
- Un cliente o proveedor que llega de SAP sin nombre no frena la corrida: se envía con su código como nombre y queda un aviso (`WARNING ... llegó sin nombre`) en el log, para que TI le ponga el nombre en SAP.
- `robot\state\ultima_ejecucion.json`: cómo terminó la última ejecución. Nunca lleva datos de SAP.
- `robot\state\ultima_completa.json`: cómo terminó la última `--completa` (día de Bogotá, `OK` o `ERROR`, empresas y nombres de las etapas que fallaron). La revisión de cada minuto no lo toca. Nunca lleva datos de SAP.
- `robot\state\robot.lock`: el candado, mientras el robot corre.
- `robot\state\complementos.json`: qué complementos pendientes ya corrieron (ver «Actualización automática»).
- `robot\state\actualizacion.json`: la última actualización automática que falló, para no reintentarla cada minuto (ver «Actualización automática»).

## Correos de fallo

Si llenas `ALERTA_SMTP_*` y `ALERTA_DESTINATARIOS`, el robot manda un correo con todos los fallos de cada ejecución. La app sigue con los últimos datos buenos de lo que falló.

La conexión al servidor de correo va cifrada (puerto 465, o 587 con STARTTLS) y comprueba su certificado: si el certificado no es válido para `ALERTA_SMTP_HOST`, el correo no sale y el error queda en el log.

Para no llenar el buzón, los avisos de la revisión de cada minuto tienen límite: la configuración incompleta avisa una vez al día y un error al tomar las solicitudes, uno inesperado, un fallo de Git al actualizarse o un complemento inválido, una vez por hora. Una actualización automática que falla avisa una vez por commit desplegado y, si sigue fallando, otra vez cada hora. El diagnóstico no avisa: lo corres tú y ves el resumen.

## Pruebas

Las pruebas usan simulaciones: no se conectan a SAP, a la VPN, a la app ni al correo, y nunca registran tareas.

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest
```
