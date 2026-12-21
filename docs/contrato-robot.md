# Contrato del robot

Versión 1.2 (2026-12-21: para Compras se agregan tres catálogos de MAESTROS, dos columnas al final de `proveedores` y el conjunto COMPRAS, §16; cambio menor y compatible, nada de lo anterior cambia). Versión 1.1 (2026-12-11): conjunto TESORERIA, §15. Lo implementan dos sesiones en paralelo: «Datos y API» (el servidor, `app/Modules/Sap`) y «Robot» (el cliente, `robot/`). Después de fusionarlo **no se cambia sin la revisión del coordinador**: cualquier cambio se propone, el coordinador lo aprueba y le avisa al usuario en una línea (decisión del usuario, 2026-11-30), y las dos sesiones lo aplican en el mismo PR o en PR encadenados. Manda `docs/plan-bases-sap.md`; si este documento choca con el plan, se corrige este.

## 1. Términos

| Término | Qué es | Valores |
|---|---|---|
| Empresa | Empresa de SAP | `SGX` (esquema `SEGUREX`), `SDC` (esquema `HBT_SDERIVADOS`) |
| Conjunto | Grupo de datos con su propia base MySQL | `MAESTROS` (`maestros_sap`), `CARTERA` (`cartera_sap`), `VENTAS` (`ventas_sap`), `PEDIDOS` (también en `ventas_sap`, §11), `PRODUCCION` (también en `ventas_sap`, solo `SGX`, §12), `CUENTAS_POR_PAGAR` (también en `cartera_sap`, §14), `TESORERIA` (`tesoreria_sap`, §15), `COMPRAS` (también en `maestros_sap`, §16) |
| Parte | Tabla lógica dentro de un conjunto (§5, §6, §10, §11, §12, §14, §15 y §16) | `clientes`, `proveedores`, `direcciones`, `contactos`, `articulos`, `grupos_articulos`, `marcas`, `precios`, `vendedores`, `grupos_clientes`, `condiciones_pago`, `municipios`, `cuentas_contables`, `centros_costo`, `unidades_medida`, `cartera`, `ventas`, `pedidos`, `produccion_terminado`, `produccion_carga_planta`, `produccion_costos`, `produccion_despiece`, `produccion_rutas`, `produccion_costeo_teorico`, `cuentas_por_pagar`, `saldos_favor`, `beneficiarios`, `cuentas_bancarias`, `ordenes_compra` |
| Corrida | Un envío completo del robot: iniciar, lotes y cerrar (§4) | Tipo `completa`, `solicitud`, `historico` (solo `VENTAS`, §10.4) o `complemento` (solo `VENTAS`, §10.5) |
| Lote | Hasta 1.000 filas de una sola parte | Numerados desde 1 en cada corrida |
| Solicitud | Pedido de actualización de una app o del panel (§7) | Estados en §7.2 |
| Versión | El commit que corre el servidor, al que el robot se actualiza (§13.1, `POST /api/robot/v1/version`) | 40 caracteres hexadecimales en minúscula, o `null` |
| Totales | Filas, sumas exactas y nulos de MySQL por grupo, para comparar con SAP (§13.2, `POST /api/robot/v1/totales`) | Solo `MAESTROS`, `CARTERA`, `VENTAS`, `CUENTAS_POR_PAGAR` y `TESORERIA` (`COMPRAS` no tiene, §16.3) |
| Comparación | Lo que el robot informa al comparar sus totales de SAP con los de MySQL; se guarda y nunca se aplica (§13.3, `POST /api/robot/v1/comparaciones`) | `cuadra` `true` o `false`, con sus `diferencias` |

Solo existen los conjuntos y partes de esta tabla. Las tablas que van solo a la carpeta (plan §5) **nunca** se envían: la API responde 422 a cualquier conjunto o parte desconocidos.

Nombres: las rutas y los valores de negocio van en español, como el plan; las llaves del sobre JSON (`run_id`, `rows`…) van en inglés, como el código; las columnas de datos van en español y en `snake_case`, como las columnas de MySQL del plan §4 y como el gestor de cartera, para que el gestor pueda leer de aquí sin traducir nombres.

## 2. Transporte

- Base: `https://<subdominio>/api/robot/v1`. Solo HTTPS. Todas las rutas del robot son `POST`, sin query string.
- Las rutas de este documento (`/api/robot/v1/*` y `/api/v1/*` de §7.4) son exactas. El módulo `Sap` las sirve con `apiPrefix()` vacío, no bajo el `/api/sap` por defecto (`docs/arquitectura.md`).
- Cuerpo JSON en UTF-8 (`Content-Type: application/json`). Puede ir comprimido con `Content-Encoding: gzip`; el robot comprime por defecto.
- Límite: 10 MB por petición tal como viaja y 40 MB descomprimida. La API responde 413 antes de revisar la firma si se pasa.
- Límite de ritmo: 120 peticiones por minuto por IP. Pasado eso, 429 con `Retry-After`.
- Horas: ISO 8601 con zona (`2026-10-23T10:42:05-05:00`). Fechas: `AAAA-MM-DD`. Zona de referencia: `America/Bogota`.

## 3. Firma HMAC-SHA256

Cada petición del robot lleva:

| Encabezado | Valor |
|---|---|
| `X-Robot-Key` | Id de la llave, p. ej. `r2026a` (`A-Z a-z 0-9 _ -`, hasta 32) |
| `X-Robot-Timestamp` | Segundos Unix (UTC), entero |
| `X-Robot-Nonce` | 32 caracteres hexadecimales en minúscula (16 bytes al azar), uno nuevo por petición |
| `X-Robot-Signature` | `sha256=` + HMAC-SHA256 en hexadecimal minúscula |

Cadena canónica en UTF-8, campos unidos por `\n`, sin salto final:

```text
{timestamp}
{nonce}
POST
{ruta}
{sha256 en hexadecimal del cuerpo tal como viaja (los bytes gzip si va comprimido)}
```

`{ruta}` es la ruta desde la raíz de la app, con `/` inicial y sin dominio ni query string: `/api/robot/v1/corridas/42/lotes`. En Laravel es `'/'.$request->path()`, que ya descuenta un subdirectorio.

La API rechaza, antes de descomprimir o leer el JSON:

1. Encabezados faltantes o mal formados, o una llave desconocida.
2. Un `timestamp` a más de **300 segundos** (5 minutos) de la hora del servidor, hacia atrás o hacia adelante.
3. Una firma que no coincide (comparación en tiempo constante).
4. Un `nonce` ya usado con la misma llave en los últimos 10 minutos (repetición). El nonce se guarda solo después de validar la firma, para que un tercero no pueda gastar nonces ajenos.

Todas las fallas responden 401 `{"message": "Firma inválida."}`, el mismo texto, y quedan en el log con el motivo, el id de la llave y la IP; nunca con el secreto. Si el robot recibe 401 no reintenta la misma petición: firma una nueva con otro nonce y otra hora.

Una petición con query string responde 400 antes de revisar la firma (§2) y no gasta el nonce.

Llaves: `ROBOT_HMAC_KEYS="id:secreto,id2:secreto2"` en el `.env` del servidor y la del robot en el suyo. Secretos de al menos 32 bytes al azar. Para rotar: se agrega la nueva junto a la vieja, el robot pasa a la nueva y luego se quita la vieja.

Vector de prueba (las dos sesiones lo usan en sus pruebas): secreto `robot-secreto-de-prueba`, timestamp `1792152000`, nonce `9f86d081884c7d659a2feaa0c55ad015`, ruta `/api/robot/v1/corridas` y cuerpo `{"conjunto":"CARTERA"}` (sin espacios, sin gzip). El SHA-256 del cuerpo es `c04ff2072e7cfb7c308adf681b5c060ec271b48124895c3310a9a49e912091b9` y la firma `sha256=29d3895ed1dec41dc0c471b2a3e0b148e975b479698a86a13833814b661e0dd2`.

## 4. Corridas

Una corrida lleva un conjunto de una empresa. Los datos de una corrida no se ven en MySQL hasta que se cierra bien: al cerrar, la API aplica todo en una sola transacción por conjunto. Si la corrida falla o vence, no cambia nada.

### 4.1 Iniciar: `POST /api/robot/v1/corridas`

```json
{
  "conjunto": "MAESTROS",
  "empresa": "SGX",
  "tipo": "solicitud",
  "partes": {"clientes": "cambios", "direcciones": "cambios", "contactos": "cambios"},
  "solicitudes": [118, 121],
  "fecha_corte": null,
  "extraida_en": "2026-10-23T10:41:30-05:00"
}
```

- `tipo`: `completa` (la nocturna de las 02:00), `solicitud` (atiende solicitudes), `historico` (carga manual de un mes de `VENTAS` anterior a la ventana nocturna, §10.4) o `complemento` (llena solo `kilos`, `codigo_envio` y, si el encabezado las trae, `ciudad_envio`, `familia_gsp`, `entrega` y `unidad_medida` de las líneas de `VENTAS` ya cargadas de un mes anterior a la ventana nocturna, §10.5). `historico` y `complemento` solo existen en `VENTAS`: en los demás conjuntos, 422. Traen todas las partes en modo `todo`, como la `completa`, y no atienden solicitudes.
- `partes`: cada parte que traerá la corrida y su modo:
  - `todo`: llegan todas las filas que hay en SAP. Al cerrar, las filas de esa parte y empresa que no llegaron quedan inactivas (`activo = false`). Nunca se borran.
  - `cambios`: llegan solo las filas que cambiaron (§5.1). Al cerrar, no se inactiva nada por ausencia.
- En una corrida `completa` todas las partes del conjunto van, y van en modo `todo`. Única excepción: `SDC` (Derivados) todavía no tiene una lista de precios pública, así que su corrida `completa` de `MAESTROS` puede omitir `precios`; al cerrar no se inactiva nada por esa ausencia. `SGX` siempre la envía. **Excepción de transición** (§16): la `completa` de `MAESTROS` de las dos empresas puede omitir `cuentas_contables`, `centros_costo` y `unidades_medida`, y al cerrar no se inactiva nada por esa ausencia; existe porque el robot se actualiza después del servidor.
- `empresa`: `SGX` o `SDC`. `PRODUCCION` es solo de `SGX`: una corrida de `SDC` da 422 (§12).
- `solicitudes`: ids de las solicitudes que atiende (§7). Vacío en una corrida `completa` sin solicitudes. Cada id debe estar `tomada`, ser de la misma empresa y conjunto, y pedir partes incluidas en `partes`; si no, 422.
- `fecha_corte`: solo en `CARTERA` y `CUENTAS_POR_PAGAR` (§14.3); en los demás conjuntos, 422 (también en `PEDIDOS` y `PRODUCCION`, §11 y §12). En la `completa` nocturna, el día anterior; en una `solicitud`, hoy.
- `ventana_desde`: solo en `VENTAS`, `PRODUCCION` y `COMPRAS`, donde es obligatoria; en los demás conjuntos, 422 (también en `PEDIDOS`, §11). El primer día de la ventana que trajo la consulta, calculado en HANA (§10.1). En `VENTAS` va entre hoy menos 40 días y mañana (§10.1), salvo en una corrida `historico` o `complemento`, donde es el primer día de un mes (§10.4 y §10.5); en `PRODUCCION` y `COMPRAS`, entre `2026-01-01` y mañana (§12.3 y §16.3).
- `ventana_hasta`: el último día que trae una corrida `historico` o `complemento` (§10.4 y §10.5), obligatorio en ellas. En cualquier otro tipo, 422.
- `extraida_en`: cuándo terminó la consulta a SAP.

Respuesta 201: `{"run_id": 42, "estado": "abierta", "abierta_hasta": "2026-10-23T11:11:30-05:00"}`.

Una corrida abierta que pasa **30 minutos sin recibir lotes** queda `vencida`, se descartan sus lotes y sus solicitudes pasan a `vencida`. No puede haber dos corridas abiertas del mismo conjunto y empresa: la segunda recibe 409 con el `run_id` de la abierta.

### 4.2 Lotes: `POST /api/robot/v1/corridas/{run_id}/lotes`

```json
{
  "batch": 3,
  "parte": "clientes",
  "columns": ["codigo", "nombre", "nit", "activo", "actualizado_en_sap"],
  "rows": [
    ["C800123456", "Ferretería La Llave SAS", "800123456-1", true, "2026-10-23T09:15:02-05:00"]
  ]
}
```

- `batch`: entero desde 1, consecutivo en la corrida (no por parte). Hasta **1.000 filas** por lote y una sola parte.
- `columns`: exactamente las columnas de la parte (§5, §6, §10, §11, §12, §14, §15 o §16), en cualquier orden y sin repetir; en una corrida `complemento`, solo las de §10.5. Cada fila de `rows` es una lista con un valor por columna, en ese orden. **Excepciones de transición:** un lote de `VENTAS` puede omitir `ganancia_bruta`, `kilos`, `codigo_envio`, `familia_gsp`, `entrega` y `unidad_medida` (§10); uno de `clientes` o `proveedores`, `contacto_principal` y `tipo_documento`; uno de `proveedores`, además, `bloqueado` y `correo_contacto` (§16.2), y uno de `contactos`, `telefono_2` (§5.2). La API acepta ambos encabezados, con y sin esa columna, y guarda `null` cuando falta. Cualquier otra columna que falte o sobre sigue dando 422. Existen porque el robot del PC de TI se actualiza después del servidor y la corrida de las 02:00 no debe fallar entre los dos.
- Valores: enteros como número JSON; montos como texto decimal con punto, hasta 2 decimales y sin separador de miles (`"1234567.89"`), con `-` si son negativos; cantidades y tasas (solo en `VENTAS`, `PEDIDOS` y `PRODUCCION`, §10, §11 y §12) igual que los montos pero con hasta 6 decimales (`"2.500000"`); booleanos como `true`/`false`; fechas `"AAAA-MM-DD"`; horas ISO 8601 con zona; texto hasta 4.000 caracteres, recortado; `null` si falta. Las columnas obligatorias no pueden llegar nulas ni vacías.
- Una llave (§5, §6, §10, §11, §12, §14, §15 y §16) no puede repetirse en la corrida, ni dentro del lote ni entre lotes.

Respuestas:

| Estado | Cuándo | Cuerpo |
|---|---|---|
| 201 | Lote nuevo aceptado | `{"batch": 3, "rows": 1000}` |
| 200 | Mismo `batch` reenviado con el mismo cuerpo (mismo SHA-256) | `{"batch": 3, "rows": 1000, "duplicate": true}` |
| 409 | Mismo `batch` con otro cuerpo, o corrida que ya no está abierta | `{"message": ..., "estado": "cerrada"}` |
| 422 | Parte que no está en `partes`, columnas o valores inválidos, llave repetida, fila anterior a `ventana_desde` (§10.1 y §12.3; no aplica a `COMPRAS`, §16.3) o posterior a `ventana_hasta` (§10.4 y §10.5) | `{"message": ..., "errors": {"rows.12.codigo": [...]}}`, máximo 50 llaves |

Un 422 no cierra la corrida: el robot corrige o la marca fallida (§4.4). Ante un error de red o un 5xx, el robot reenvía el mismo lote tal cual (mismo cuerpo, firma nueva) hasta 3 veces con espera creciente.

### 4.3 Cerrar: `POST /api/robot/v1/corridas/{run_id}/cerrar`

```json
{
  "batches": 7,
  "filas": {"clientes": 6120, "direcciones": 9034, "contactos": 4410},
  "conteo_sap": {"clientes": 6120, "direcciones": 9034, "contactos": 4410}
}
```

- `batches` y `filas`: lo que el robot envió. Si la API no tiene todos los lotes del 1 al `batches` o las filas no cuadran, responde 409 con `{"faltan": [4, 5]}` y la corrida sigue abierta para que el robot los reenvíe.
- `conteo_sap`: **obligatorio en una corrida `completa`, `historico` o `complemento`** y prohibido en las de `solicitud`. Por cada parte, el `COUNT(*)` en SAP con los mismos filtros de la extracción, hecho en la misma conexión justo después de extraer. La API lo guarda y, solo en la `completa`, arma con él el conteo diario del plan §6. Por cada parte calcula cuatro números: `sap` (el `conteo_sap` que envió el robot), `recibidas` (todas las filas que llegaron en los lotes), `activas_recibidas` (las recibidas con `activo = true`; en una parte sin columna `activo`, como `direcciones`, `cartera`, `ventas`, `pedidos`, las de `PRODUCCION` u `ordenes_compra`, todas las recibidas cuentan como activas) y `activas_mysql` (las filas de la empresa en MySQL después de aplicar: las de `activo = true` en MAESTROS, todas las líneas en CARTERA, en VENTAS las de la ventana (§10.2) o, en una `historico` o `complemento`, las del rango (§10.4 y §10.5), todas las líneas en PEDIDOS (§11.3) y, en PRODUCCION, las de la ventana en las partes de movimiento y todas en los maestros (§12.3) y, en COMPRAS, las de la empresa escritas por este cierre (§16.3)). SAP envía también las filas inactivas, que quedan en MySQL con `activo = false`: por eso `activas_mysql` se compara con `activas_recibidas` y no con `recibidas`.
- `cuadra` es verdadero cuando `sap == recibidas` **y** `activas_mysql == activas_recibidas`. En CARTERA, VENTAS, PEDIDOS y PRODUCCION `activas_recibidas == recibidas`, así que la regla no cambia.
- Al cerrar, la API aplica en una transacción: inserta o actualiza por llave, pone `sincronizado_en` y, en las partes `todo`, inactiva lo que no llegó. En `CARTERA` reemplaza la cartera actual de la empresa y, en la corrida `completa`, guarda además la foto del día con `fecha_corte` (§6). En `VENTAS` reemplaza solo la ventana de la empresa (§10.2). En `PEDIDOS` reemplaza todos los pedidos de la empresa (§11.3). En `PRODUCCION` reemplaza la ventana en las partes de movimiento y todas las filas en los maestros (§12.3). En `COMPRAS` inserta o actualiza por llave y nunca borra (§16.3).
- Una parte `todo` con 0 filas no se aplica y la corrida falla (422): una lectura vacía de SAP nunca vacía una tabla. Excepciones: `saldos_favor` (§14.3) y `ordenes_compra` (§16.3), que pueden llegar vacías.

Respuesta 200:

```json
{
  "run_id": 42,
  "estado": "cerrada",
  "aplicada_en": "2026-10-23T10:43:10-05:00",
  "conteo": {"clientes": {"sap": 6120, "recibidas": 6120, "activas_recibidas": 6098, "activas_mysql": 6098, "cuadra": true}}
}
```

`conteo` solo viene en una corrida `completa`, `historico` o `complemento`. En la `completa`, que no cuadre no hace fallar la corrida: queda registrado para el panel y cuenta contra los 14 días de estabilidad. En la `historico` y la `complemento`, que `sap` no sea igual a `recibidas` sí la hace fallar sin aplicar nada (§10.4 y §10.5), y no entran en el conteo diario ni en la estabilidad.

### 4.4 Fallar: `POST /api/robot/v1/corridas/{run_id}/fallar`

`{"error": "VPN no conectó en 3 intentos"}` (hasta 1.000 caracteres, sin secretos ni datos de SAP). La corrida queda `fallida`, se descartan sus lotes y sus solicitudes pasan a `fallida` con ese mensaje. Respuesta 200 `{"run_id": 42, "estado": "fallida"}`.

### 4.5 Estados de una corrida

`abierta` → `cerrada` | `fallida` | `vencida`. Solo `abierta` recibe lotes, cierre o falla; lo demás responde 409.

## 5. MAESTROS

Cada fila en MySQL lleva además `empresa` (de la corrida) y `sincronizado_en` (lo pone la API). La llave única en MySQL es empresa + la llave de la tabla.

### 5.1 Qué trae cada parte

| Parte | Origen en SAP | Llave | Modo en una `solicitud` |
|---|---|---|---|
| `clientes` | `OCRD` con `CardType = 'C'` | `codigo` | `cambios` |
| `proveedores` | `OCRD` con `CardType = 'S'` | `codigo` | `cambios` |
| `direcciones` | `CRD1` de los socios enviados en la misma corrida | `codigo_socio`, `tipo`, `nombre` | igual que su socio |
| `contactos` | `OCPR` de los socios enviados en la misma corrida | `contacto_id` | igual que su socio |
| `articulos` | `OITM` | `codigo` | `cambios` |
| `grupos_articulos` | `OITB` | `codigo` | `todo` |
| `marcas` | `OMRC` | `codigo` | `todo` |
| `precios` | `ITM1` de la lista PÚBLICA (`OPLN`) | `articulo_codigo` | `todo` |
| `vendedores` | `OSLP` | `codigo` | `todo` |
| `grupos_clientes` | `OCRG` con `GroupType = 'C'` (canal) | `codigo` | `todo` |
| `condiciones_pago` | `OCTG` | `codigo` | `todo` |
| `municipios` | `@HBT_MUNICIPIO` | `codigo` | `todo` |
| `cuentas_contables` | `OACT` (§16.1) | `codigo` | `todo` |
| `centros_costo` | `OPRC` (§16.1) | `codigo` | `todo` |
| `unidades_medida` | `OUOM` (§16.1) | `codigo` | `todo` |

- **Cambios.** En modo `cambios` el robot trae las filas con `actualizado_en_sap >= desde`, donde `desde` lo da la API al tomar la solicitud (§7.3). Si `desde` es `null`, trae todo. Que se repita una fila ya enviada no hace daño: se actualiza por llave.
- **`actualizado_en_sap`** une `UpdateDate` y `UpdateTS` (entero `HHMMSS`) en una hora con zona `-05:00`. Si `UpdateTS` es nulo, se toma `00:00:00`; si `UpdateDate` es nulo, se usa `CreateDate`.
- **Direcciones y contactos.** Por cada socio enviado en la corrida llegan **todas** sus direcciones y contactos; los que tenía en MySQL y no llegaron quedan inactivos, aunque la parte vaya en modo `cambios`. No se envían direcciones ni contactos de un socio que no vino en la corrida.
- **`activo`.** Socios y artículos: `false` si `validFor = 'N'` o `frozenFor = 'Y'`. Contactos: `Active = 'Y'`. Vendedores: `Active = 'Y'`. Cuentas contables: `Frozen = 'N'`. Centros de costo: `Active = 'Y'`. Unidades de medida: `Locked = 'N'`. Catálogos sin bandera: `true`.

### 5.2 Columnas

Obligatorias en **negrita**. Montos, texto decimal; banderas, booleano.

| Parte | Columnas (origen) |
|---|---|
| `clientes` y `proveedores` | **`codigo`** (`CardCode`), **`nombre`** (`CardName`), `nombre_extranjero` (`CardFName`), `nit` (`LicTradNum`), `grupo_codigo` (`GroupCode`), `vendedor_codigo` (`SlpCode`, `-1` si no tiene), `condicion_pago_codigo` (`GroupNum`), `lista_precios_codigo` (`ListNum`), `telefono` (`Phone1`), `telefono_2` (`Phone2`), `celular` (`Cellular`), `correo` (`E_Mail`), `ciudad` (`City`), `limite_credito` (`CreditLine`), `socio_vinculado` (`ConnBP`), **`activo`**, **`actualizado_en_sap`**, `creado_en_sap` (`CreateDate`), `contacto_principal` (`CntctPrsn`: el **nombre** del contacto principal, no su id; cuadra con `nombre` de `contactos`), `tipo_documento` (`U_HBT_TipDoc`, campo de usuario de la localización colombiana, hasta 50 caracteres: el tipo del documento cuyo número va en `nit`) |
| `direcciones` | **`codigo_socio`** (`CardCode`), **`tipo`** (`AdresType`: `B` facturación, `S` envío), **`nombre`** (`Address`), `calle` (`Street`), `barrio` (`Block`), `ciudad` (`City`), `municipio_codigo` (`County`), `departamento` (`State`), `pais` (`Country`), `codigo_postal` (`ZipCode`) |
| `contactos` | **`contacto_id`** (`CntctCode`), **`codigo_socio`** (`CardCode`), **`nombre`** (`Name`), `nombres` (`FirstName`), `apellidos` (`LastName`), `cargo` (`Position`), `telefono` (`Tel1`), `celular` (`Cellolar`), `correo` (`E_MailL`), **`activo`**, `telefono_2` (`Tel2`) |
| `articulos` | **`codigo`** (`ItemCode`), **`nombre`** (`ItemName`), `nombre_extranjero` (`FrgnName`), `grupo_codigo` (`ItmsGrpCod`), `marca_codigo` (`FirmCode`), `unidad_venta` (`SalUnitMsr`), `codigo_barras` (`CodeBars`), `inventariable` (`InvntItem`), `de_venta` (`SellItem`), `de_compra` (`PrchseItem`), **`activo`**, **`actualizado_en_sap`**, `creado_en_sap` (`CreateDate`) |
| `grupos_articulos` | **`codigo`** (`ItmsGrpCod`), **`nombre`** (`ItmsGrpNam`), **`activo`** |
| `marcas` | **`codigo`** (`FirmCode`), **`nombre`** (`FirmName`), **`activo`** |
| `precios` | **`articulo_codigo`** (`ItemCode`), **`lista_codigo`** (`PriceList`), **`lista_nombre`** (`OPLN.ListName`), `precio` (`Price`), `moneda` (`Currency`), **`activo`** |
| `vendedores` | **`codigo`** (`SlpCode`, mayor o igual a 0), **`nombre`** (`SlpName`), `correo` (`Email`), `celular` (`Mobil`), **`activo`** |
| `grupos_clientes` | **`codigo`** (`GroupCode`), **`nombre`** (`GroupName`), **`activo`** |
| `condiciones_pago` | **`codigo`** (`GroupNum`), **`nombre`** (`PymntGroup`), `dias_extra` (`ExtraDays`), `meses_extra` (`ExtraMonth`), **`activo`** |
| `municipios` | **`codigo`** (`Code`), **`nombre`** (`Name`), **`activo`** |
| `cuentas_contables` | **`codigo`** (`AcctCode`, texto), **`nombre`** (`AcctName`), `codigo_formato` (`FormatCode`, texto), **`imputable`** (`Postable = 'Y'`: cuenta de detalle, no de título), `nivel` (`Levels`, entero), `cuenta_padre` (`FatherNum`, texto, el `AcctCode` del padre; `null` en el nivel 1), **`activo`** |
| `centros_costo` | **`codigo`** (`PrcCode`, texto), **`nombre`** (`PrcName`), `dimension` (`DimCode`, entero), `valido_desde` (`ValidFrom`, fecha), `valido_hasta` (`ValidTo`, fecha), **`activo`** |
| `unidades_medida` | **`codigo`** (`UomCode`, texto), **`nombre`** (`UomName`), **`numero_interno`** (`UomEntry`, entero: el que usan `OITM` y las líneas de los documentos), **`activo`** |

`proveedores` lleva además, al final y después de `tipo_documento`, `bloqueado` y `correo_contacto` (§16.2). `clientes` no las lleva.

`tipo_documento` (2026-12-03) es un cambio menor y compatible: va al final, después de `contacto_principal`, y es una excepción de transición de §4.2. Se despliega primero el servidor y después el robot: un robot que todavía no lo envía sigue funcionando y la columna queda `null` hasta su primera corrida con él. `tipo_documento` y `nit` son datos personales de las personas naturales (por ejemplo, los empleados, proveedores con `CardCode` que empieza por `EM`): ni el robot ni la API escriben sus valores en el log.

Por validar con datos reales (plan §4), antes de la primera carga: que `UpdateTS` exista en `OITM`; el nombre exacto de la lista PÚBLICA en `OPLN` de cada empresa; que `@HBT_MUNICIPIO` exista en Derivados y qué columnas trae además de `Code` y `Name`; que `CRD1.County` guarde el código de municipio, y que cambiar una dirección o un contacto mueva `UpdateDate` del socio. Si algo no cuadra, se propone el cambio de este documento al usuario (encabezado del documento).

## 6. CARTERA

Una sola parte, `cartera`, siempre en modo `todo`. Origen: la consulta `etl/queries/cartera.sql` del gestor de cartera, copiada tal cual. Las columnas son las de su `etl/esquema.py` (lote `cartera`), con los mismos nombres:

**`codigo_sn`**, `slp_code`, `email_asesor`, `nombre_sn`, `nit`, `grupo`, `municipio`, `cuenta_visible`, `tipo_doc`, **`documento`**, `documento_base`, `referencia_1`, `no_referencia`, `asesor`, `total_plazos`, `no_plazo`, `condicion_pago`, `fecha_contabilizacion`, **`fecha_vencimiento`**, `fecha_documento`, **`dias`**, `limite_credito`, `importe_original`, `base_gravable`, `saldo_base`, `saldo_vencido`, `valor_abonado`, `sin_vencer`, `valor_cheques`, `d_0_30`, `d_31_60`, `d_61_90`, `d_91_120`, `d_121_150`, `d_151_180`, `d_mas_180`, **`saldo`**, `rango`.

Tipos: `slp_code`, `total_plazos`, `no_plazo` y `dias`, enteros; las `fecha_*`, fechas; `limite_credito` a `saldo` y las edades `d_*`, montos; lo demás, texto.

- **Llave.** La consulta no trae un id único de línea, así que la cartera no tiene llave natural: la llave es la corrida. Cada cierre bueno reemplaza **toda** la cartera de esa empresa en una transacción. No se valida llave repetida.
- **Nunca vacía.** Un cierre con 0 filas falla (§4.3) y la cartera anterior se queda.
- **`fecha_corte` de la cartera actual.** `v_cartera` trae al final `fecha_corte`: el día contra el que la consulta cuenta los `dias`, que es la fecha en Bogotá de `extraida_en` (§4.1). Es hoy tanto en la `completa` como en una `solicitud`; **no** es la `fecha_corte` de la corrida, que en la `completa` es el día anterior y solo la lleva la foto. Así, en las dos vistas, `dias` = `fecha_corte` − `fecha_vencimiento`. Las líneas guardadas antes de esta columna la tienen `null` hasta el siguiente cierre.
- **Foto diaria.** En la corrida `completa` de las 02:00 la API guarda además una copia con `fecha_corte` (el día anterior). Hay una foto por empresa y día; si llega otra del mismo día, reemplaza a la anterior. Las fotos no se borran.
- Las demás corridas de cartera (por solicitud) solo reemplazan la cartera actual.

## 7. Solicitudes

### 7.1 Qué se puede pedir

| Conjunto | `parte` | Partes que trae la corrida |
|---|---|---|
| `CARTERA` | `null` | `cartera` |
| `VENTAS` | `null` | `ventas` |
| `PEDIDOS` | `null` | `pedidos` |
| `PRODUCCION` | `null` | `produccion_terminado`, `produccion_carga_planta`, `produccion_costos`, `produccion_despiece`, `produccion_rutas`, `produccion_costeo_teorico` |
| `CUENTAS_POR_PAGAR` | `null` | `cuentas_por_pagar`, `saldos_favor` |
| `TESORERIA` | `null` | `beneficiarios`, `cuentas_bancarias` (§15.1) |
| `MAESTROS` | `null` | Todas, cada una en su modo de §5.1 |
| `MAESTROS` | `clientes` | `clientes`, `direcciones`, `contactos` |
| `MAESTROS` | `proveedores` | `proveedores`, `direcciones`, `contactos` |
| `MAESTROS` | `articulos` | `articulos`, `grupos_articulos`, `marcas` |
| `MAESTROS` | `precios` | `precios` |
| `MAESTROS` | `vendedores` | `vendedores` |
| `MAESTROS` | `catalogos` | `grupos_clientes`, `condiciones_pago`, `municipios`, `cuentas_contables`, `centros_costo`, `unidades_medida` |
| `COMPRAS` | `null` | `ordenes_compra` (§16.3) |

Cada solicitud es de una empresa (`SGX` o `SDC`). `PRODUCCION` solo se pide para `SGX`: una solicitud de `SDC` da 422 (§12). Una solicitud de `MAESTROS` completo de `SDC` se atiende sin `precios` en la corrida (§4.1); una solicitud de solo `precios` sí los necesita en `partes`, y el robot la falla si la empresa no tiene lista.

### 7.2 Estados

| Estado | Significa |
|---|---|
| `pendiente` | Lista para que el robot la tome |
| `en_cola` | Espera su hora (`correr_desde`): por los 3 minutos, por una franja bloqueada o porque una igual está tomada |
| `tomada` | El robot la tomó y está trabajando (`tomada_en`) |
| `terminada` | Su corrida cerró bien (`terminada_en`) |
| `fallida` | Su corrida falló (`error`) |
| `vencida` | Lleva más de 30 minutos `tomada` sin terminar. Si su corrida cierra bien después, los datos se aplican igual, pero la solicitud se queda `vencida`: es la señal de que tardó demasiado (plan §6) |

Al llegar una solicitud, la API decide así. «Una igual» es de la misma empresa, conjunto y parte; «una hermana», de la misma empresa y conjunto, con cualquier parte (la espera es **por conjunto y empresa**):

1. Si hay una igual `pendiente` o `en_cola`, la nueva **se une** a esa: no se crea otra, se agrega quién pidió y se responde la existente.
2. Si hay una hermana `tomada`, la nueva queda `en_cola` y su hora se fija cuando esa termine: 3 minutos después si termina bien, de inmediato si falla o vence.
3. Si la última hermana `terminada` terminó hace menos de **3 minutos**, la nueva queda `en_cola` con `correr_desde` = esa hora + 3 minutos.
4. Si no, queda `pendiente` con `correr_desde` = ahora.
5. Franjas bloqueadas: si `correr_desde` cae a 15 minutos o menos (antes o después) de una hora de `BASES_SAP_FRANJAS_BLOQUEADAS` (`00:00,05:00,06:00,12:00,12:30` en Bogotá, mientras existan los otros robots), se corre al final de la franja: por ejemplo, 11:50 pasa a 12:45. La solicitud queda `en_cola` y la app muestra esa hora.

Una solicitud nunca se rechaza por estas reglas. `fallida` y `vencida` no se reintentan solas: quien la necesite vuelve a pedirla.

### 7.3 El robot toma solicitudes: `POST /api/robot/v1/solicitudes/tomar`

El robot pregunta cada minuto, sin VPN. Cuerpo: `{"max": 20}`. La API pasa a `tomada`, en una transacción, las solicitudes con `correr_desde` cumplido (las `en_cola` cuya hora ya pasó cuentan como `pendiente`), las más viejas primero, y las devuelve:

```json
{
  "solicitudes": [
    {"id": 118, "empresa": "SGX", "conjunto": "MAESTROS", "parte": "clientes",
     "desde": {"clientes": "2026-10-23T09:58:00-05:00"},
     "solicitada_en": "2026-10-23T10:40:12-05:00"}
  ]
}
```

- Si no hay, `{"solicitudes": []}` y el robot termina sin subir la VPN.
- `desde`: por cada parte en modo `cambios`, el mayor `actualizado_en_sap` que hay en MySQL para esa empresa (`null` si no hay filas: el robot trae todo).
- El robot agrupa las solicitudes tomadas por empresa y conjunto en una corrida (§4.1) y la empieza dentro de los 30 minutos siguientes; si no, vencen.
- La corrida `completa` de las 02:00 no necesita solicitudes. Si al iniciarla hay solicitudes tomadas de ese conjunto y empresa, el robot las incluye en `solicitudes`.

### 7.4 API para las apps

El botón del panel crea solicitudes por dentro (contratos de `Sap`), con las mismas reglas de §7.2 y sin llave. Las apps no usan HMAC: cada app tiene su llave, que se crea en el panel, se muestra una sola vez y se puede revocar. Va en `Authorization: Bearer <llave>`. Una llave revocada o desconocida recibe 401. Base: `https://<subdominio>/api/v1`.

- `POST /api/v1/solicitudes` con `{"empresa": "SGX", "conjunto": "MAESTROS", "parte": "clientes", "solicitado_por": {"correo": "ana@example.com", "nombre": "Ana Ruiz"}}`. Responde 201 si creó una solicitud o 200 si se unió a una existente, con la solicitud: `id`, `estado`, `correr_desde`, `empresa`, `conjunto`, `parte`. La app es la que pidió (por su llave); `solicitado_por` es la persona y queda registrado.
- `GET /api/v1/solicitudes/{id}`: la solicitud con `estado`, `correr_desde`, `tomada_en`, `terminada_en` y `error`. Una app solo ve las solicitudes a las que se unió.
- `GET /api/v1/estado?empresa=SGX&conjunto=CARTERA`: por cada parte, la última hora en que se aplicó una corrida (`actualizado_en`), para mostrar «Datos actualizados a las 10:42».

## 8. Quién hace qué

| Tema | Datos y API (sesión 2) | Robot (sesión 3) |
|---|---|---|
| Firma | Verifica (§3), guarda nonces | Firma cada petición |
| Corridas | Guarda lotes, aplica al cerrar, inactiva, compara el conteo | Extrae, arma lotes de hasta 1.000 filas, cierra o falla |
| Solicitudes | Recibe de las apps, une, encola, aplica franjas, vence | Pregunta cada minuto y las atiende |
| Horarios | Vence corridas y solicitudes (scheduler) | Nocturna a las 02:00, preguntas cada minuto, fotos de la carpeta |
| Versión | Responde el commit desplegado (§13.1) | Se actualiza solo a ese commit |
| Totales y comparaciones | Responde los totales de MySQL (§13.2) y guarda las comparaciones (§13.3) | Saca los mismos totales de SAP, compara con la regla de §13.2 e informa el resultado |

## 9. Variables de entorno

| Dónde | Variable | Para qué |
|---|---|---|
| Servidor | `ROBOT_HMAC_KEYS` | Llaves del robot, `id:secreto` separadas por comas |
| Servidor | `BASES_SAP_FRANJAS_BLOQUEADAS` | Horas bloqueadas, por defecto `00:00,05:00,06:00,12:00,12:30` |
| Servidor | `DB_TESORERIA_DATABASE`, `DB_TESORERIA_USERNAME`, `DB_TESORERIA_PASSWORD` | Base de TESORERIA (por defecto `tesoreria_sap`) y su usuario de escritura propio; sin usuario, usa el de `DB_USERNAME`, pero en el VPS la API no aplica una corrida de TESORERIA sin él (§15.1) |
| Robot | `BASES_SAP_API_URL` | Base de la app, p. ej. `https://<subdominio>` |
| Robot | `BASES_SAP_ROBOT_KEY_ID`, `BASES_SAP_ROBOT_SECRET` | Su llave |
| Robot | `BASES_SAP_CSV_DIR` | Carpeta de CSV, fuera del repo |
| Robot | `BASES_SAP_CUENTAS_POR_PAGAR` | Decide si la nocturna y la comparación diaria incluyen CUENTAS_POR_PAGAR (§14). Encendido por defecto (sin la variable o vacía); `false` lo apaga |
| Robot | `HANA_<EMP>_CUENTAS_CXP` | Cuentas de proveedores de CUENTAS_POR_PAGAR, separadas por comas (§14.1). Opcional: sin ella, las de §14.1 |
| Robot | `HANA_<EMP>_CXP_EXCLUIR_ASIENTOS` | `TransId` que CUENTAS_POR_PAGAR no trae, separados por comas (§14.1). Opcional: sin ella, los de §14.1 |
| Robot | `HANA_<EMP>_CXP_PREFIJOS` | Prefijos del código del socio que entran a CUENTAS_POR_PAGAR, separados por comas, solo mayúsculas y dígitos (§14.1). Opcional: sin ella, los de §14.1 |
| Robot | `BASES_SAP_TESORERIA` | Decide si el robot extrae, envía y compara TESORERIA (§15). **Apagado por defecto** (sin la variable, vacía o `false`), al revés de CUENTAS_POR_PAGAR; lo enciende un valor verdadero (`true`, `1`, `si`…) |
| Robot | `BASES_SAP_TESORERIA_LLAVE_FIRMA` | Ruta del archivo, fuera del repo, con la semilla Ed25519 con que el robot firma cada cuenta (§15.4): 32 bytes en una línea de base64. Privada |
| Robot | `BASES_SAP_TESORERIA_LLAVE_HUELLA` | Ruta del archivo, fuera del repo, con la llave HMAC de `huella` (§15.4): al menos 32 bytes al azar en una línea de base64. Privada, como la de firma |
| Robot | `BASES_SAP_TESORERIA_LLAVE_PUBLICA` | Ruta del archivo con la llave pública X25519 de Tesorería (§15.4): 32 bytes en una línea de base64. El robot no sella si su SHA-256 no es el fijado en su código |

## 10. VENTAS

Una sola parte, `ventas`, siempre en modo `todo`. Una fila por línea de factura de clientes (`OINV`/`INV1`, incluidas las notas débito) o de nota crédito de clientes (`ORIN`/`RIN1`). Origen: la consulta `etl/queries/ventas.sql` del gestor de cartera (main `9e2f877`), copiada tal cual, salvo `ganancia_bruta`, que no sale de esa consulta y el robot debe añadir (`GrssProfit` de `INV1` y `RIN1`). Las columnas son las de su `etl/esquema.py` (lote `ventas`) más `ganancia_bruta`, con los mismos nombres y en este orden:

**`tipo_objeto`**, **`doc_entry`**, **`numero_documento`**, **`linea`**, **`clase_documento`**, **`estado_documento`**, **`fecha_documento`**, **`fecha_contabilizacion`**, **`slp_code`**, `vendedor`, `canal`, **`codigo_cliente`**, `cliente`, `nit`, `ciudad`, `pedido`, `id_pedido_app`, `oc_cliente`, `ciudad_envio`, `direccion_envio`, `marca`, `familia`, `codigo_articulo`, `descripcion`, **`cantidad`**, `costo_unitario`, `costo_total`, `precio_lista`, `precio_unitario`, **`total`**, `iva`, `ganancia_bruta`, `moneda`, `trm`, `comentarios`, `kilos`, `codigo_envio`, `familia_gsp`, `entrega`, `unidad_medida`.

| Tipo | Columnas |
|---|---|
| Entero | `tipo_objeto` (13 factura, 14 nota crédito), `doc_entry`, `numero_documento`, `linea`, `slp_code` (`-1` si no tiene) |
| Fecha | `fecha_documento` (`TaxDate`, solo referencia), `fecha_contabilizacion` (`DocDate`, la fecha de la factura y la que define el mes de la venta) |
| Cantidad o tasa, hasta 6 decimales | `cantidad`, `trm`, `kilos` |
| Monto | `costo_unitario`, `costo_total`, `precio_lista`, `precio_unitario`, `total`, `iva`, `ganancia_bruta` |
| Texto | Las demás; `codigo_envio` y `entrega`, hasta 50 caracteres, y `unidad_medida`, hasta 100. `clase_documento`: `factura`, `nota_debito` o `nota_credito`. `estado_documento`: `anulado`, `anulacion`, `cerrado` o `abierto` |

- **Signo.** Las notas crédito llegan con `cantidad`, `costo_total`, `total`, `iva`, `ganancia_bruta` y `kilos` negativos: la suma de `total` es la venta neta. Los precios y costos unitarios van sin signo.
- **`ganancia_bruta`** (`GrssProfit` de `INV1`/`RIN1`) es opcional en el encabezado del lote (§4.2): hasta que el robot la envíe, la API la guarda `null`. El margen es `SUM(ganancia_bruta) / SUM(total)`; `costo_total` no sirve para márgenes (plan §4).
- **`kilos`**: el peso de la línea en kilos, con hasta 6 decimales y el signo de `cantidad`. La expresión de SAP la pone el robot: es la columna «Tot KG» de la consulta guardada «AnálisisVentas-1». Es opcional en el encabezado del lote (§4.2): hasta que el robot la envíe, la API la guarda `null`. Las líneas cargadas antes, de 2025 en adelante, se llenan con la corrida `complemento` (§10.5).
- **`codigo_envio`** (`ShipToCode` de `OINV`/`ORIN`): el código de la dirección de envío del documento, texto de hasta 50 caracteres; en `SDC` es el CEDI. La expresión de SAP la pone el robot. Es opcional en el encabezado del lote (§4.2): hasta que el robot la envíe, la API la guarda `null`. Las líneas cargadas antes, de 2025 en adelante, se llenan con la corrida `complemento` (§10.5).
- **`familia_gsp`** (`OITM.U_GSP_FAMILIA` del artículo de la línea, 2026-12-09): la familia de producto, la columna «Familia» del informe gerencial de ventas. Texto de hasta 255 caracteres. Solo existe en `SGX`: en `SDC` el robot la envía `null`, nunca `''`. No es `familia`, que aquí es el grupo del artículo. Es un cambio menor y compatible: va al final y es opcional en el encabezado del lote (§4.2). Se despliega primero el servidor y después el robot; hasta que el robot la envíe, la API la guarda `null`. La nocturna solo vuelve a traer su ventana y la `historico` solo llena meses vacíos, así que las líneas cargadas antes de que el robot la envíe la conservan `null` hasta que el coordinador lance, después de desplegar el cambio del robot, una corrida `complemento` (§10.5) de cada mes.
- **`entrega`** (2026-12-09): `INV1.BaseRef` cuando `INV1.BaseType = 15`, es decir, el número de la entrega de la que sale la línea de factura. Es `null` si la línea no sale de una entrega y en todas las líneas de nota crédito. Texto de hasta 50 caracteres.
- **`unidad_medida`** (2026-12-09): `unitMsr` de `INV1`/`RIN1`, la unidad de venta de la línea tal como la muestra SAP. Texto de hasta 100 caracteres.
- `entrega` y `unidad_medida` son un cambio menor y compatible: van al final, después de `familia_gsp`, y son opcionales en el encabezado del lote (§4.2). Se despliega primero el servidor y después el robot; hasta que el robot las envíe, la API las guarda `null`. Los meses ya cargados se llenan igual que `familia_gsp`, con la corrida `complemento` (§10.5).
- **`ciudad_envio`** llega llena en las corridas del robot de `c790afd` en adelante; antes llegaba `null`. Los meses cargados antes se llenan igual, con la corrida `complemento` (§10.5).
- **Llave.** `tipo_objeto` + `doc_entry` + `linea`, única por empresa. No puede repetirse en la corrida (§4.2).
- **`id_pedido_app`** (`OINV.U_SGX_IdPedidoApp`) solo existe en `SGX`. Para `SDC` el robot cambia la expresión marcada `-- @id_pedido_app` por `CAST(NULL AS NVARCHAR(254))`, así que en Derivados siempre llega `null`. Las notas crédito también lo traen `null`.
- Las apps leen la vista `v_ventas`, en `ventas_sap`.

### 10.1 Ventana

- La consulta trae los documentos con `DocDate` (la columna `fecha_contabilizacion`) desde `ADD_DAYS(CURRENT_DATE, -6 - DAYOFMONTH(CURRENT_DATE))` hasta hoy: el mes en curso más los últimos 7 días del mes anterior. Por ejemplo, el 16/10 y el 01/10 la ventana empieza el 24/09. `CURRENT_DATE` es la fecha del servidor HANA.
- El robot calcula ese día con la misma expresión, en HANA y en la misma conexión de la extracción (`SELECT ADD_DAYS(CURRENT_DATE, -6 - DAYOFMONTH(CURRENT_DATE)) FROM DUMMY`), nunca con el reloj del PC, y lo envía al iniciar como `ventana_desde` (§4.1). Lo pide antes y después de la consulta: si cambió porque la extracción cruzó la medianoche, repite la extracción una vez y, si vuelve a cambiar, falla.
- La ventana va siempre por `fecha_contabilizacion`, que es la que filtra la consulta. `fecha_documento` (`TaxDate`) puede caer antes o después de `DocDate`: si la app borrara por ella, en el borde de la ventana quedarían filas repetidas o se perderían.
- La API responde 422 si `ventana_desde` falta, no es una fecha, es posterior a mañana o anterior a hoy menos 40 días (la fórmula llega como máximo a 37), y en un lote si una fila trae `fecha_contabilizacion` anterior a `ventana_desde`. Así un error del robot nunca alcanza meses ya cerrados.

### 10.2 Cierre

- Al cerrar, en una transacción, la API borra las filas de `VENTAS` de esa empresa con `fecha_contabilizacion` desde `ventana_desde` y escribe las recibidas, con `sincronizado_en`. **Esta corrida nunca toca nada anterior a `ventana_desde`**: es el histórico congelado que usa Comisiones (plan §4). La única corrida que cambia ese histórico es la `complemento` (§10.5), y solo en `kilos`, `codigo_envio`, `ciudad_envio`, `familia_gsp`, `entrega` y `unidad_medida`: puede reescribirlas en meses ya cargados aunque ya tuvieran valor. Las demás columnas del histórico quedan siempre como estaban.
- **Nunca vacía.** Un cierre con 0 filas falla (§4.3) y la ventana anterior se queda.
- No hay columna `activo`: dentro de la ventana, una línea que ya no está en SAP desaparece con el reemplazo; fuera de ella, nada cambia. Un documento de un mes anterior que se anule o corrija en SAP fuera de la ventana no se actualiza.
- No hay foto diaria ni `fecha_corte`: la corrida `completa` de las 02:00 y las de solicitud hacen lo mismo.
- **Conteo nocturno.** En la corrida `completa`, `conteo_sap.ventas` es el `COUNT(*)` de la misma consulta, en la misma conexión, justo después de extraer: las filas de la ventana. En la respuesta (§4.3), `activas_mysql` son las filas de la empresa en MySQL con `fecha_contabilizacion` desde `ventana_desde`, después de aplicar.

### 10.3 Carpeta

`VENTAS\<empresa>\aaaa-mm-dd_hhmm.csv` dentro de `BASES_SAP_CSV_DIR`, uno por corrida, con las columnas de este contrato. Se borran a los 90 días, como los de MAESTROS y CARTERA.

### 10.4 Corrida `historico`

Carga una vez, a mano, los meses anteriores a la ventana nocturna que `v_ventas` todavía no tiene. Las columnas, las reglas de notas crédito y anulaciones y la consulta son las de §10, cambiando solo el filtro de `DocDate` por el rango. La corrida `completa` y las de `solicitud` no cambian.

- **Rango.** `ventana_desde` es el día 1 de un mes, desde `2025-01-01`, el inicio acordado de la carga. `ventana_hasta` es un día de ese mismo mes, desde `ventana_desde` hasta su último día. Si no, 422.
- **Antes de la ventana nocturna.** `ventana_hasta` es anterior al día en que empieza hoy la ventana nocturna, con la fórmula de §10.1 calculada en el servidor con hoy en Bogotá. Si no, 422. Así la carga nunca se cruza con la de las 02:00: el mes en curso, o el anterior si la ventana ya entra en él, solo se carga hasta el día antes de la ventana.
  - El servidor calcula ese límite con hoy en Bogotá y el robot con `CURRENT_DATE` de HANA. En el borde de fin de mes pueden diferir en un día. Si el último tramo recibe 422 por `ventana_hasta`, se repite con el límite que trae el mensaje (el día anterior al inicio de la ventana que dice).
- **Solo un rango vacío.** Si la empresa ya tiene alguna fila de `VENTAS` con `fecha_contabilizacion` entre `ventana_desde` y `ventana_hasta`, la apertura responde 409 y no abre nada. Así nunca se toca el histórico congelado de Comisiones (§10.2), y repetir un mes ya cargado no hace daño.
- **Lotes.** Una fila con `fecha_contabilizacion` fuera del rango da 422.
- **Cierre.** En una transacción, la API inserta las filas recibidas, con `sincronizado_en`, sin borrar nada. El mes queda completo o vacío, nunca a medias. Mientras la corrida está abierta, ninguna otra corrida de `VENTAS` de la empresa puede abrir (§4.1), así que el rango sigue vacío hasta el cierre.
- **Nunca vacía.** Un cierre con 0 filas falla (§4.3) y el rango queda vacío.
- **Conteo.** `conteo_sap.ventas` es el `COUNT(*)` del rango, en la misma conexión, justo después de extraer. **Si no es igual a las filas recibidas, el cierre falla (422 en `conteo_sap.ventas`), la corrida queda `fallida` y no se aplica nada:** un mes cargado a medias no se podría volver a cargar. Si cuadra, la respuesta trae `conteo` con `cuadra`, como en la `completa`; `activas_mysql` son las filas de la empresa en el rango. No entra en el conteo diario ni en la estabilidad.

### 10.5 Corrida `complemento`

Llena, a mano y mes por mes, las columnas de las líneas de `VENTAS` que ya están cargadas y las traen `null` porque llegaron antes de que el robot las enviara (§10): siempre `kilos` y `codigo_envio`, y también `ciudad_envio`, `familia_gsp`, `entrega` y `unidad_medida` cuando el encabezado del lote las trae. La consulta es la de §10, con el filtro de `DocDate` del rango y solo las columnas de abajo. La corrida `completa`, las de `solicitud` y la `historico` no cambian.

- **Rango.** Las mismas reglas de la `historico` (§10.4): `ventana_desde` es el día 1 de un mes, desde `2025-01-01`; `ventana_hasta` es un día de ese mismo mes, desde `ventana_desde`, y anterior al día en que empieza hoy la ventana nocturna (§10.1), calculado en el servidor con hoy en Bogotá. Si no, 422. Lleva `partes: {"ventas": "todo"}` y no atiende solicitudes.
- **Rango ya cargado.** A diferencia de la `historico`, la apertura no mira si el rango tiene filas: no hay 409. Repetir un mes no hace daño: vuelve a escribir los mismos valores.
- **Lotes.** `columns` trae `tipo_objeto`, `doc_entry`, `linea`, `fecha_contabilizacion`, `kilos` y `codigo_envio`, y además, si el robot quiere, cualquiera de `ciudad_envio`, `familia_gsp`, `entrega` y `unidad_medida`, en cualquier orden. Cualquier otra columna, el encabezado completo de §10 incluido, o la falta de una de las seis primeras da 422. El encabezado de solo seis columnas sigue sirviendo. Cada lote puede traer un encabezado distinto. Aquí `kilos` y `codigo_envio` no se pueden omitir del encabezado, pero su valor puede llegar `null`, como en la `completa`, si SAP no tiene peso o código de envío para la línea: la API guarda `null`. Los textos se recortan y se cortan a su largo, como en la `completa` (`codigo_envio` y `entrega` a 50, `unidad_medida` a 100). Una fila con `fecha_contabilizacion` fuera del rango da 422, y la llave no puede repetirse en la corrida (§4.2).
- **Cierre.** En una transacción, la API cambia **solo `kilos`, `codigo_envio` y las columnas opcionales que trajo el encabezado de cada lote** en las líneas de la empresa con esa llave y `fecha_contabilizacion` dentro del rango, también cuando el valor recibido es `null`. Una columna opcional que el encabezado de un lote no trae no se toca en las líneas de ese lote. El valor recibido reemplaza al guardado aunque este no fuera `null`: en un mes ya cargado, la corrida puede cambiar esas columnas en líneas que ya tenían valor. No inserta, no borra y no toca ninguna otra columna, ni siquiera `sincronizado_en` ni `corrida_id`: el resto del histórico congelado de Comisiones (§10.2) queda igual.
- **Conteo.** `conteo_sap.ventas` es el `COUNT(*)` del rango, como en la `historico`. Si no es igual a las filas recibidas, el cierre falla (422 en `conteo_sap.ventas`), la corrida queda `fallida` y no cambia ninguna línea.
- **Las líneas cuadran con MySQL.** Si alguna llave recibida no existe en MySQL para la empresa dentro del rango (`sobran`) o alguna línea de la empresa en el rango no llegó (`faltan`), el cierre falla (422 en `filas.ventas`, con `sobran` y `faltan` en el cuerpo), la corrida queda `fallida` y no cambia ninguna línea. El mensaje da solo esos dos conteos, nunca valores de SAP. Si cuadra, la respuesta trae `conteo` con `cuadra`, como en la `historico`.
- **Panel.** No entra en el conteo diario ni en la estabilidad, y no cuenta como última actualización ni como última corrida del conjunto.

## 11. PEDIDOS

Una sola parte, `pedidos`, siempre en modo `todo`. Una fila por línea abierta de pedido de clientes (`ORDR`/`RDR1`) de cada empresa. Es una foto del estado abierto en el momento de la extracción, no un acumulado de un período. Se guarda en `ventas_sap` (conexión `ventas`, sin base nueva) y las apps leen la vista `v_pedidos`. Primera app que la lee: Panel Consolidado.

### 11.1 Filtro de SAP

Una línea entra si cumple todo:

- `ORDR."DocStatus" = 'O'`
- `ORDR."CANCELED" = 'N'`
- `RDR1."LineStatus" = 'O'`
- `RDR1."OpenCreQty" > 0`

Sin filtro por bodega, lista de precios ni dirección. Solo LEFT JOIN a `OCRD`, `OSLP`, `OCRG`, `OITM`, `OITB` y `OMRC`. Prohibido unir `CRD1`, `OITW`, `ITM1`, `OPLN` o `RDR12` (multiplican o pierden líneas).

`OpenCreQty` y `OpenQty` van en unidades de venta (las del precio). `OpenInvQty` va en unidades de inventario y nunca se usa para valorar: en el pedido 3859 de SDC daba 10.000 contra 400 (`NumInSale` 25).

### 11.2 Columnas

Cada fila en MySQL lleva además `empresa` y `sincronizado_en`. Obligatorias en **negrita**. En este orden:

| # | Columna | Tipo | Origen o regla |
|---|---|---|---|
| 1 | **`doc_entry`** | entero | `ORDR.DocEntry` |
| 2 | **`numero_pedido`** | entero | `ORDR.DocNum` |
| 3 | **`linea`** | entero | `RDR1.LineNum` |
| 4 | **`fecha_pedido`** | fecha | `ORDR.DocDate` |
| 5 | **`fecha_compromiso`** | fecha | `ORDR.DocDueDate` |
| 6 | `fecha_entrega_linea` | fecha | `RDR1.ShipDate` |
| 7 | **`dias`** | entero | `DAYS_BETWEEN(DocDate, CURRENT_DATE)` |
| 8 | **`rango`** | texto | Por `dias`: `Hasta 30 dias` (≤ 30), `De 31 a 60 dias`, `De 61 a 90 dias`, `Mas de 90 dias` (> 90). Textos ASCII exactos |
| 9 | **`dias_atraso`** | entero | `DAYS_BETWEEN(DocDueDate, CURRENT_DATE)`: negativo si aún no vence |
| 10 | **`slp_code`** | entero | `ORDR.SlpCode`, `-1` si no tiene |
| 11 | `vendedor` | texto | `OSLP.SlpName` |
| 12 | `canal` | texto | `OCRG.GroupName` del cliente (la «unidad de negocio» del panel) |
| 13 | **`codigo_cliente`** | texto | `ORDR.CardCode` |
| 14 | `cliente` | texto | `ORDR.CardName` |
| 15 | `nit` | texto | `OCRD.LicTradNum` |
| 16 | `ciudad` | texto | `OCRD.City` |
| 17 | `id_pedido_app` | texto | `ORDR.U_SGX_IdPedidoApp`, marca `-- @id_pedido_app`; en SDC el robot pone `CAST(NULL AS NVARCHAR(254))` |
| 18 | `oc_cliente` | texto | `ORDR.NumAtCard` |
| 19 | `direccion_envio` | texto | `ORDR.Address2` |
| 20 | `comentarios` | texto | `ORDR.Comments` |
| 21 | **`codigo_articulo`** | texto | `RDR1.ItemCode` |
| 22 | `descripcion` | texto | `RDR1.Dscription` |
| 23 | `linea_articulo` | texto | `OITB.ItmsGrpNam` (la «Línea» del panel) |
| 24 | `familia` | texto | `OITM.U_GSP_FAMILIA`, marca `-- @familia`; en SDC el robot pone `CAST(NULL AS NVARCHAR(100))` |
| 25 | `marca` | texto | `OMRC.FirmName` |
| 26 | `bodega` | texto | `RDR1.WhsCode` |
| 27 | `unidad` | texto | `RDR1.unitMsr` |
| 28 | **`cantidad_pedida`** | cantidad | `RDR1.Quantity` |
| 29 | **`cantidad_pendiente`** | cantidad | `RDR1.OpenCreQty` |
| 30 | `precio_lista` | monto | `RDR1.PriceBefDi`, en la moneda de la línea |
| 31 | `precio_unitario` | monto | `RDR1.Price`, en la moneda de la línea |
| 32 | `descuento_documento` | tasa | `ORDR.DiscPrcnt` |
| 33 | **`total_pendiente`** | monto | En pesos: `ROUND(LineTotal * OpenCreQty / Quantity * (1 - IFNULL(DiscPrcnt,0)/100), 2)`; 0 si `TaxOnly = 'Y'` o `Quantity = 0` |
| 34 | `ganancia_bruta_pendiente` | monto | En pesos: `ROUND(GrssProfit * OpenCreQty / Quantity, 2)`; 0 si `TaxOnly = 'Y'` o `Quantity = 0` |
| 35 | `moneda` | texto | `ORDR.DocCur` |
| 36 | `trm` | tasa | `ORDR.DocRate` |

Formatos del §4.2: montos con hasta 2 decimales; cantidades y tasas con hasta 6.

- **Margen.** `SUM(ganancia_bruta_pendiente) / SUM(total_pendiente)`, igual que VENTAS. No hay columnas de costo.
- **Llave.** `doc_entry` + `linea`, única por empresa. No puede repetirse en la corrida (§4.2).
- **Nombres.** En VENTAS la columna `familia` es `OITB.ItmsGrpNam`; en PEDIDOS ese dato es `linea_articulo` y `familia` es `U_GSP_FAMILIA`. VENTAS no se cambia (lo usa Comisiones); la guía de apps lo aclara.

### 11.3 Corridas y cierre

- `fecha_corte` y `ventana_desde` no aplican: si llegan, 422.
- Al cerrar, en una transacción, la API **reemplaza todas** las filas de PEDIDOS de esa empresa por las recibidas, con `sincronizado_en`. Lo que ya se facturó o se cerró desaparece con el reemplazo.
- **Nunca vacía.** Un cierre con 0 filas falla (§4.3) y los pedidos anteriores se quedan. Riesgo aceptado: si una empresa queda de verdad sin pedidos abiertos, la corrida falla y avisa.
- Sin columna `activo`, sin ventana y sin foto diaria. La corrida `completa` de las 02:00 y las de solicitud hacen lo mismo.
- **Conteo nocturno.** `conteo_sap.pedidos` es el `COUNT(*)` de la misma consulta, en la misma conexión, justo después de extraer. `activas_recibidas` = `recibidas`; `activas_mysql` = las filas de la empresa en MySQL después de aplicar.
- **Solicitudes (§7.1).** `PEDIDOS` | `null` | `pedidos`.
- Sin variables de entorno nuevas.

### 11.4 Carpeta

`PEDIDOS\<empresa>\aaaa-mm-dd_hhmm.csv` dentro de `BASES_SAP_CSV_DIR`, uno por corrida. Se borran a los 90 días.

### 11.5 Validación con SAP (antes de dar el conjunto por bueno)

- **Contra SAP, no contra archivos viejos.** El usuario saca el informe estándar de pedidos de cliente pendientes de SAP (líneas con cantidad abierta) a la misma hora de una corrida del robot y se comparan, por empresa, líneas, pedidos y valor pendiente. Los pedidos en otra moneda se revisan aparte.
- El `conteo_sap` nocturno solo prueba que no se pierden filas, no que la lógica esté bien.
- Los archivos `ia_Pendientes por facturar` que hoy lee el panel solo sirven para explicar las diferencias en la transición: bodegas distintas de PT, descuento, monedas y líneas repetidas.
- **Por validar con datos reales:** que `U_SGX_IdPedidoApp` exista en `ORDR` de SGX; que `U_GSP_FAMILIA` exista en `OITM` de SGX; que `LineTotal` y `GrssProfit` de `RDR1` vengan en pesos en un pedido en otra moneda; que `unitMsr` venga lleno en las dos empresas.

## 12. PRODUCCION

Los datos del tablero «Producción mes a mes» de Segurex: órdenes de producción de BEAS, costos y maestros de fabricación. Es **solo de `SGX`**: las tablas BEAS son de Segurex, así que la API responde 422 a una corrida o solicitud de `SDC`. Se guarda en `ventas_sap` (conexión `ventas`, sin base nueva ni variables de entorno nuevas). Cada parte tiene su tabla y su vista `v_<parte>`, con `empresa`, sus columnas y `sincronizado_en`. Primera app que las lee: Panel Consolidado.

Origen: las seis consultas del tablero (`automatizacion-hana\tablero-produccion-sgx\consultas\`), copiadas con los cambios de esta sección y nada más.

### 12.1 Partes

Seis partes, todas siempre en modo `todo`:

| Parte | Consulta de origen | Tipo | Cómo se carga (§12.3) |
|---|---|---|---|
| `produccion_terminado` | `PT_FAMILIA_SGX` | Movimiento | Ventana |
| `produccion_carga_planta` | `CARGA_PLANTA_SGX` | Movimiento | Ventana |
| `produccion_costos` | `COSTOS_PRODUCCION_SGX_MATERIAL` | Movimiento | Ventana |
| `produccion_despiece` | `DESPIECE_MAESTRO_SGX` | Maestro | Reemplazo total |
| `produccion_rutas` | `RUTAS_MAESTRAS_SGX` | Maestro | Reemplazo total |
| `produccion_costeo_teorico` | `COSTEO_TEORICO_SGX` | Maestro | Reemplazo total |

### 12.2 Columnas

Obligatorias en **negrita**. En este orden. Formatos del §4.2: montos con hasta 2 decimales; cantidades y tasas con hasta 6. Los textos vacíos (`''`) de las consultas originales llegan `null`.

**`produccion_terminado`.** Producto terminado que entra a bodega desde una OT (`OIGN`/`IGN1`). Filtro: `IGN1.U_beas_belnrid > 0` y grupo del artículo que empieza por `PRODUCTO TERMINADO`. **Cambio frente al original:** una fila por línea de la entrada, sin `GROUP BY`; la suma por día y artículo da lo mismo que la consulta original.

| Columna | Tipo | Origen |
|---|---|---|
| **`doc_entry`** | entero | `OIGN.DocEntry` |
| **`numero_documento`** | entero | `OIGN.DocNum` |
| **`linea`** | entero | `IGN1.LineNum` |
| **`fecha`** | fecha | `OIGN.DocDate` |
| **`grupo`** | texto | `OITB.ItmsGrpNam`, `Sin grupo` si viene vacío |
| **`familia`** | texto | `OITM.U_GSP_FAMILIA`, `Sin familia` si viene vacío |
| **`codigo_articulo`** | texto | `IGN1.ItemCode` |
| `articulo` | texto | `IGN1.Dscription` |
| `nro_ot` | entero | `IGN1.U_beas_belnrid` |
| `posicion` | entero | `IGN1.U_beas_belposid` |
| **`cantidad`** | cantidad | `IGN1.Quantity` |
| **`valor`** | monto | `ROUND(IGN1.LineTotal, 2)` |

Llave: `doc_entry` + `linea`, única por empresa. No puede repetirse en la corrida (§4.2).

**`produccion_carga_planta`.** Una fila por reporte de producción de BEAS (`BEAS_ARBZEIT`) con su puesto (`BEAS_APLATZ`) y su posición de OT (`BEAS_FTPOS`). Filtro: `BEAS_ARBZEIT.CANCEL = 0`.

| Columna | Tipo | Origen |
|---|---|---|
| **`fecha`** | fecha | `CAST(BEAS_ARBZEIT.DocDate AS DATE)` |
| **`area`** | texto | `BEAS_APLATZ.GRUPPE` |
| **`linea_producto`** | texto | La regla de dos pasos de la consulta original («Linea»), copiada tal cual |
| **`linea_negocio`** | texto | `OITB.ItmsGrpNam`, `Sin grupo` si viene vacío |
| **`etapa`** | texto | `BEAS_FTPOS.GRUPPE`, `Sin etapa` si viene vacío |
| `puesto_trabajo` | texto | `BEAS_APLATZ.BEZ` |
| **`nro_ot`** | entero | `BEAS_ARBZEIT.BELNR_ID` |
| **`posicion`** | entero | `BEAS_ARBZEIT.BELPOS_ID` |
| **`operacion`** | entero | `BEAS_ARBZEIT.POS_ID` |
| **`codigo_articulo`** | texto | `BEAS_FTPOS.ItemCode` |
| `nombre_articulo` | texto | `BEAS_FTPOS.ItemName` |
| `unidad` | texto | `BEAS_FTPOS.ME_VERBRAUCH` |
| **`unidades`** | cantidad | `BEAS_ARBZEIT.MENGE_GUT` |
| `unidades_no_conformes` | cantidad | `BEAS_ARBZEIT.MENGE_SCHLECHT` |
| `horas` | cantidad | `BEAS_ARBZEIT.ZEIT / 60` (`ZEIT` viene en minutos) |
| `almacen` | texto | `BEAS_FTPOS.WhsCode` |
| `estado_ot` | texto | `BEAS_FTPOS.ABGKZ` (`J`/`N`) |

- Sin llave: dos reportes iguales del mismo día son legítimos. No se valida llave repetida.
- No lleva la columna «Reporto» de la consulta original (`DisplayName`, el nombre de quien reportó): el tablero no la usa y es un dato de una persona.

**`produccion_costos`.** Una fila por hecho de costo, con los conceptos de la consulta original: tres de transformación desde `BEAS_ARBZEIT` (con `CANCEL = 0`) y el material desde `OIGE`/`IGE1` ligado a una OT. Se descartan las filas de costo cero.

| Columna | Tipo | Origen |
|---|---|---|
| **`fecha`** | fecha | `BEAS_ARBZEIT.DocDate` o `OIGE.DocDate` |
| **`concepto`** | texto | `Mano de obra directa`, `Costo variable`, `Costo fijo`, `Material comprado` o `Material intermedio`. Textos exactos: cualquier otro da 422 |
| **`area`** | texto | `BEAS_APLATZ.GRUPPE`; en el material, `Material comprado (sin area)` o `Material intermedio (sin area)` |
| **`linea_producto`** | texto | La misma regla de `produccion_carga_planta` |
| **`linea_negocio`** | texto | Como en `produccion_carga_planta` |
| **`etapa`** | texto | Como en `produccion_carga_planta` |
| `material_consumido` | texto | `IGE1.Dscription`; en transformación, `Transformacion (no es material)` |
| `grupo_material` | texto | `OITB.ItmsGrpNam` del material consumido; `null` en transformación |
| `codigo_material` | texto | `IGE1.ItemCode`; `null` en transformación |
| **`nro_ot`** | entero | `BEAS_ARBZEIT.BELNR_ID` o `IGE1.U_beas_belnrid` |
| **`posicion`** | entero | `BEAS_ARBZEIT.BELPOS_ID` o `IGE1.U_beas_belposid` |
| **`codigo_articulo`** | texto | El artículo que se fabrica (`BEAS_FTPOS.ItemCode`) |
| `nombre_articulo` | texto | `BEAS_FTPOS.ItemName` |
| `puesto_trabajo` | texto | `BEAS_APLATZ.BEZ`; `null` en material |
| **`costo`** | monto | `ROUND(…, 2)` del costo de la consulta original |

- Sin llave (la consulta saca tres filas por reporte). No se valida llave repetida.
- **Recirculación interna.** Las filas `Material intermedio` **sí se envían**: son el material que la propia planta fabricó y vuelve a entrar como insumo. El panel las excluye al sumar el costo; con ellas puede mostrar el material que fluyó por producción y cuadrar contra SAP.

**`produccion_despiece`.** Todas las líneas de `BEAS_STL`.

| Columna | Tipo | Origen |
|---|---|---|
| **`padre`** | texto | `BEAS_STL.ItemCode` |
| **`hijo`** | texto | `BEAS_STL.ART1_ID` |
| **`cantidad`** | cantidad | `BEAS_STL.MENGE_VERBRAUCH` |
| `merma` | cantidad | `BEAS_STL.AUSSCHUSS` |

Sin llave hasta confirmar con SAP que `padre` + `hijo` no se repite (§12.5).

**`produccion_rutas`.** Todas las operaciones de `BEAS_APL`, con su puesto en `BEAS_APLATZ`.

| Columna | Tipo | Origen |
|---|---|---|
| **`codigo_articulo`** | texto | `BEAS_APL.ItemCode` |
| **`operacion`** | entero | `BEAS_APL.POS_ID` |
| `area` | texto | `BEAS_APLATZ.GRUPPE` |
| `puesto` | texto | `BEAS_APLATZ.BEZ` |
| `tiempo` | cantidad | `BEAS_APL.TEAPLATZ`, el tiempo de la operación para `cantidad_base` |
| `cantidad_base` | cantidad | `BEAS_APL.MENGE_JE`. El tiempo unitario es `tiempo / cantidad_base` |
| `factor_merma` | cantidad | `BEAS_APL.AUSSCHUSSFAKTOR` |

Sin llave hasta confirmar con SAP que `codigo_articulo` + `operacion` no se repite (§12.5).

**`produccion_costeo_teorico`.** Costo estándar (SOLL) por artículo de producto terminado, sumado sobre todas las posiciones de OT (`BEAS_FTPOS`) con `MENGE > 0` y grupo `PRODUCTO TERMINADO SEGUREX` o `PRODUCTO TERMINADO INAFER`. Sin filtro de fecha: es propiedad del artículo.

| Columna | Tipo | Origen |
|---|---|---|
| **`codigo_articulo`** | texto | `BEAS_FTPOS.ItemCode` |
| `articulo` | texto | `MAX(ItemName)` |
| **`familia`** | texto | `U_GSP_FAMILIA`, `Sin familia` si viene vacío |
| **`posiciones`** | entero | `COUNT(*)` |
| **`cantidad`** | cantidad | `SUM(MENGE)` |
| `material_soll` | monto | `SUM(MATERIAL_GK_SOLL)` |
| `fabricacion_soll` | monto | `SUM(FERTIGUNG_GK_SOLL)` |
| `total_soll` | monto | `SUM(SELBSTKOSTEN_GK_SOLL)` |
| `total_ist` | monto | `SUM(SELBSTKOSTEN_GK_IST)` |

Llave: `codigo_articulo`, única por empresa. No puede repetirse en la corrida (§4.2). Los montos van con `ROUND(…, 2)`.

**Nombres.**

- En VENTAS y PEDIDOS `linea` es el número de línea del documento. Aquí también (`produccion_terminado`); por eso la «Linea» del tablero, la línea de producto, se llama `linea_producto`.
- `familia` es `U_GSP_FAMILIA`, como en PEDIDOS. La guía de apps lo aclara.
- La lista de líneas de producto de `linea_producto` está escrita en la consulta. Una línea nueva en la planta cae en `Componente comun` hasta que se cambie la consulta.

### 12.3 Corridas y cierre

- **Ventana de movimiento.** Las tres partes de movimiento traen las filas con `fecha` desde el mismo día que VENTAS: `ADD_DAYS(CURRENT_DATE, -6 - DAYOFMONTH(CURRENT_DATE))` hasta hoy. Reemplaza el `BETWEEN` fijo de las consultas originales. El robot calcula ese día en HANA, en la misma conexión, antes y después de extraer, como en §10.1, y lo envía como `ventana_desde`.
- **Carga inicial.** Una vez, a mano, el robot corre `PRODUCCION` con `ventana_desde` = `2026-08-01`, para que el panel tenga desde el primer día los tres meses que usa hoy. Por eso en `PRODUCCION` la API acepta `ventana_desde` entre `2026-01-01` y mañana (no el límite de 40 días de VENTAS): aquí no hay histórico congelado que proteger, porque todo sale otra vez de SAP.
- `ventana_desde` es obligatoria; si falta, no es una fecha o queda fuera de ese rango, 422. `fecha_corte` no aplica: si llega, 422. En un lote de una parte de movimiento, una fila con `fecha` anterior a `ventana_desde` da 422.
- **Cierre**, en una transacción:
  - Partes de movimiento: borra las filas de esa parte y empresa con `fecha` desde `ventana_desde` y escribe las recibidas. Lo anterior a `ventana_desde` no se toca.
  - Maestros: reemplaza todas las filas de la parte y empresa.
  - Todas llevan `sincronizado_en`. Sin columna `activo` ni foto diaria.
- **Nunca vacía.** Una parte con 0 filas hace fallar la corrida (§4.3) y no cambia nada. Riesgo aceptado: si la planta para del todo durante toda la ventana (por ejemplo, vacaciones colectivas de fin de año), la corrida falla y avisa hasta que haya movimiento.
- **Corrida nocturna.** Va en la `completa` de las 02:00, solo para `SGX`, con las seis partes.
- **Conteo nocturno.** `conteo_sap.<parte>` es el `COUNT(*)` de la misma consulta, en la misma conexión, justo después de extraer. `activas_recibidas` = `recibidas`. `activas_mysql` son las filas de la parte y empresa en MySQL después de aplicar: en movimiento, las que tienen `fecha` desde `ventana_desde`; en maestros, todas.
- **Solicitudes (§7.1).** `PRODUCCION` | `null` | las seis partes. Solo de `SGX`.
- **Solicitudes programadas.** Además de la nocturna, el servidor pide cada día `PRODUCCION` completo de `SGX` a las 10:00 y a las 18:00 de Bogotá (`BASES_SAP_PRODUCCION_PROGRAMADA` en el servidor; vacía, no pide). Son solicitudes normales de §7: el robot las atiende en su revisión de cada minuto, con la misma forma de corrida. El día en curso puede llegar incompleto mientras se siga digitando, y cada corrida reescribe `sincronizado_en` en las filas de su ventana.
- **Volumen esperado.** Por ventana, hasta unas 14 mil filas de costos, 2.500 de carga de planta y pocas centenas de producto terminado; 5 mil filas de maestros. La carga inicial, unas 50 mil filas en total.

### 12.4 Carpeta

`PRODUCCION\SGX\<parte>\aaaa-mm-dd_hhmm.csv` dentro de `BASES_SAP_CSV_DIR`, uno por parte y corrida. Se borran a los 90 días.

### 12.5 Validación con SAP (antes de dar el conjunto por bueno)

- Después de la carga inicial, el usuario corre las tres consultas originales de movimiento con `BETWEEN '2026-08-01' AND '2026-10-31'`, como hoy, y se comparan por mes:
  - `produccion_terminado`: suma de `cantidad` y `valor` (las filas no se comparan, porque aquí van sin agrupar).
  - `produccion_carga_planta`: filas, `unidades` y `horas`.
  - `produccion_costos`: filas y `costo` por `concepto`. Octubre sin `Material intermedio` debe dar el total del tablero, 1.525.367.102,33, con diferencias de centavos por el redondeo por fila.
- Maestros: filas contra las consultas originales del mismo día (al hacer el tablero eran 3.486, 1.264 y 153).
- El `conteo_sap` nocturno solo prueba que no se pierden filas, no que la lógica esté bien.
- **Por validar con datos reales:**
  - que `BELNR_ID`, `BELPOS_ID` y `POS_ID` sean enteros;
  - que `padre` + `hijo` en `BEAS_STL` y `codigo_articulo` + `operacion` en `BEAS_APL` no se repitan; si no se repiten, pasan a ser llave;
  - si una entrada de producto terminado (`OIGN`) anulada deja dos filas que se anulan entre sí o una sola: la consulta original no filtra `CANCELED`;
  - cuánto tarda la consulta de costos en la ventana y en la carga inicial, por las franjas bloqueadas de la noche.

## 13. Versión, totales y comparaciones

Aprobado por el usuario el 2026-11-27 (piloto de despliegue automático, ticket `20261125-centro-001`).

Tres rutas para que el robot se actualice solo y compruebe, sin cambiar datos, que MySQL cuadra con SAP. Van firmadas como todas (§3), sin query string (§2), y responden 401, 400, 413 y 429 como las demás. **Ninguna cambia datos**: la única escritura es guardar una comparación (§13.3), que nunca se aplica a las tablas de los conjuntos.

### 13.1 Versión: `POST /api/robot/v1/version`

Cuerpo: `{}`. Respuesta 200:

```json
{"commit": "0123456789abcdef0123456789abcdef01234567"}
```

- `commit`: el commit que corre el servidor **y que ya pasó las pruebas de después del despliegue**, 40 caracteres hexadecimales en minúscula. Lo lee del archivo `storage/app/deploy/commit`, una línea con el sha. Ese archivo se escribe solo con una versión confirmada:
  - la orden `confirmar` del despachador, que el workflow de despliegue corre cuando pasaron la prueba de humo y la revisión de errores;
  - la orden `revertir`, que lo deja en la versión a la que volvió;
  - un `deploy/deploy.sh` corrido a mano.

  Mientras una versión se despliega y se prueba, `commit` sigue en la anterior. Así el robot no se adelanta a una versión que después se revierte (`docs/arquitectura.md` §12). La API nunca corre `git` ni ningún otro proceso.
- Cambio aprobado por el usuario el 2026-11-30: antes, `deploy.sh` escribía el archivo apenas terminaba el despliegue, sin esperar las pruebas.
- `{"commit": null}` si el archivo no existe, está vacío o no trae exactamente un sha de 40 caracteres hexadecimales (sin contar espacios ni saltos de línea alrededor). Un sha en mayúscula se acepta y se responde en minúscula.
- **Servidor primero.** El robot solo se actualiza al commit que ya corre el servidor: si `commit` es `null` o el robot no lo tiene, no se actualiza. Así el robot nunca va adelante del servidor (§4.2, excepciones de transición).

### 13.2 Totales: `POST /api/robot/v1/totales`

Solo lee. Cuerpo:

```json
{"conjunto": "VENTAS", "empresa": "SGX", "desde": "2025-01-01", "hasta": "2026-11-26"}
```

- `conjunto`: `MAESTROS`, `CARTERA`, `VENTAS`, `CUENTAS_POR_PAGAR` (sus grupos, en §14.5) o `TESORERIA` (sus grupos, en §15.8). `PEDIDOS`, `PRODUCCION`, `COMPRAS` o cualquier otro, 422 (por ahora no tienen totales).
- `empresa`: `SGX` o `SDC`.
- `desde` y `hasta`: fechas `AAAA-MM-DD`, cada una opcional, **solo en `VENTAS`**. Filtran `fecha_contabilizacion`, las dos incluidas. `null` es lo mismo que no enviarla.

Respuesta 200 en `VENTAS`: un grupo por mes de `fecha_contabilizacion` con líneas, de menor a mayor; los meses sin líneas no salen.

```json
{
  "conjunto": "VENTAS",
  "empresa": "SGX",
  "grupos": [
    {"clave": "2026-09", "filas": 1204, "sumas": {"total": "1234567.89", "cantidad": "3456.500000"}, "nulos": {"kilos": 0, "codigo_envio": 12}},
    {"clave": "2026-10", "filas": 980, "sumas": {"total": "-12.50", "cantidad": "-1.000000"}, "nulos": {"kilos": 3, "codigo_envio": 0}}
  ]
}
```

- `clave`: el mes, `AAAA-MM`. `filas`: el `COUNT(*)` de las líneas de la empresa en ese mes (dentro de `desde` y `hasta`). `sumas.total`: la suma de `total`, con 2 decimales; `sumas.cantidad`: la suma de `cantidad`, con 6. Las notas crédito suman con su signo (§10), así que `total` es la venta neta. `nulos.kilos` y `nulos.codigo_envio`: las líneas con esa columna en `null`.
- Sin líneas en el rango: `"grupos": []`.

En `CARTERA`: un solo grupo, `actual`, con la cartera actual de la empresa (no las fotos). La columna del saldo es **`saldo`** (§6):

```json
{"conjunto": "CARTERA", "empresa": "SGX", "grupos": [{"clave": "actual", "filas": 3120, "sumas": {"saldo": "987654321.09"}, "nulos": {}}]}
```

Una empresa sin cartera responde `"filas": 0` y `"saldo": "0.00"`.

En `MAESTROS`: un grupo por parte (§5), todas y en el orden de §1, también las que tienen 0 filas. `filas` son las filas de la empresa con `activo = true`; `sumas` y `nulos` van vacíos, `{}`:

```json
{"conjunto": "MAESTROS", "empresa": "SDC", "grupos": [{"clave": "clientes", "filas": 6098, "sumas": {}, "nulos": {}}, {"clave": "proveedores", "filas": 0, "sumas": {}, "nulos": {}}]}
```

(El ejemplo corta la lista: llegan las quince partes, también `cuentas_contables`, `centros_costo` y `unidades_medida`, con las filas de `activo = true` y sin sumas ni nulos (§16.1).)

- **Sumas.** Texto con el formato de los montos y cantidades de §4.2: punto decimal, sin separador de miles, `-` si son negativas, y siempre con exactamente 2 decimales (`total`, `saldo`) o 6 (`cantidad`), aunque sean ceros (`"0.00"`). La API suma exacto, en decimal y nunca en coma flotante; como cada valor guardado ya tiene esos decimales, la suma no se redondea. El robot suma lo de SAP también exacto (en HANA o con `Decimal`) y redondea al final a 2 o 6 decimales, la mitad lejos del cero.
- **Regla para cuadrar.** Por cada `clave`, `filas` y cada número de `nulos` deben ser iguales, y cada valor de `sumas` debe ser igual como texto después de ese redondeo. Una `clave` que está en un lado y no en el otro es una diferencia (en VENTAS, un mes con líneas solo en SAP o solo en MySQL).
- 422 (`{"message": "La consulta no cumple el contrato.", "errors": {...}}`, como en §4.2):
  - `conjunto` que falta, desconocido o sin totales (`PEDIDOS`, `PRODUCCION`, `COMPRAS`);
  - `empresa` que falta o desconocida;
  - `desde` o `hasta` en `MAESTROS`, `CARTERA`, `CUENTAS_POR_PAGAR` o `TESORERIA`;
  - `desde` o `hasta` que no es una fecha `AAAA-MM-DD` real (un número, una hora o `2026-02-30`);
  - `desde` posterior a `hasta` (el error va en `hasta`).

### 13.3 Comparaciones: `POST /api/robot/v1/comparaciones`

El robot informa el resultado de comparar sus totales de SAP con los de §13.2. La API lo guarda (`robot_comparisons`) para el coordinador y el panel; **nunca lo aplica a los datos** ni cambia nada más. Cuerpo:

```json
{
  "conjunto": "VENTAS",
  "empresa": "SGX",
  "comparada_en": "2026-11-27T03:05:00-05:00",
  "desde": "2025-01-01",
  "hasta": "2026-11-26",
  "cuadra": false,
  "diferencias": [
    {"clave": "2026-10", "campo": "filas", "sap": "1204", "mysql": "1203"},
    {"clave": "2026-10", "campo": "sumas.total", "sap": "1234567.89", "mysql": "1234500.00"},
    {"clave": "2026-11", "campo": "filas", "sap": "15", "mysql": null}
  ]
}
```

- `conjunto`, `empresa`, `desde` y `hasta`: las mismas reglas de §13.2 (`desde` y `hasta` solo en `VENTAS`, opcionales, `null` es no enviarlas). Son los de la consulta de totales que comparó.
- `comparada_en`: cuándo comparó el robot, hora ISO 8601 con zona (§2). La API la guarda en hora de Bogotá. No puede pasar de la hora del servidor más **5 minutos**, para que un reloj adelantado no deje esa comparación como la última para siempre.
- `cuadra`: `true` o `false` (booleano JSON). Con `true`, `diferencias` va vacía; con `false`, trae al menos una.
- `diferencias`: lista, hasta **500**. Cada una es un objeto con exactamente estas cuatro llaves:
  - `clave`: la `clave` del grupo (§13.2), texto de 1 a 20 caracteres;
  - `campo`: qué no cuadra, texto de 1 a 40: `filas`, `sumas.<nombre>`, `nulos.<nombre>` o, solo en TESORERIA, `huellas.<nombre>` (p. ej. `sumas.total`, `nulos.kilos`, `huellas.cuentas`, §15.8);
  - `sap` y `mysql`: cada valor como texto, hasta 40 caracteres (los números también: `"1204"`, `"1234567.89"`), o `null` si el grupo no existe en ese lado.
  Si hay más de 500, el robot envía las primeras 500.

Respuesta 201: `{"id": 17}`.

**Reintento.** Una comparación se identifica por la llave del robot que la firma, `conjunto`, `empresa` y `comparada_en`. Si el robot la reenvía porque perdió la respuesta, la API no guarda otra fila: responde 201 con el `id` de la primera, aunque el resto del cuerpo cambie. Para una comparación nueva, el robot usa la hora nueva en que comparó.

422 (`{"message": "La comparación no cumple el contrato.", "errors": {...}}`, hasta 50 llaves):

- los casos de §13.2 en `conjunto`, `empresa`, `desde` y `hasta`;
- `comparada_en` que falta, no es una hora con zona o pasa de la hora del servidor más 5 minutos;
- `cuadra` que falta o no es booleano (`"false"` o `0` no valen);
- `diferencias` que falta, no es una lista o trae más de 500;
- `cuadra: true` con diferencias, o `cuadra: false` sin ninguna (el error va en `diferencias`);
- una diferencia que no es un objeto o trae otra llave (`diferencias.N`); una llave que falta (`sap` y `mysql` deben venir aunque sean `null`), que no es texto, vacía en `clave` o `campo`, o más larga de lo permitido (`diferencias.N.clave`…).

Con un 422 no se guarda nada.

## 14. CUENTAS_POR_PAGAR

Aprobado por el usuario el 2026-11-30 («si y verificalo contra sap»).

Lo que se debe a los proveedores de cada empresa, para reemplazar a CxPWeb-ETL (plan §2). Es una foto de los saldos abiertos en el momento de la extracción, como CARTERA (§6) del lado de los proveedores. Se guarda en `cartera_sap` (conexión `cartera`, sin base nueva ni variables de servidor nuevas). Cada parte tiene su tabla y su vista `v_<parte>`, con `empresa`, sus columnas y `sincronizado_en`. Primera app que la lee: cuentas por pagar (hoy CxPWeb, que sigue con su robot hasta mudarse).

### 14.1 Filtro de SAP

Origen: `etl/queries/cxp.sql` de CxPWeb, copiada con dos cambios: las cuentas y los asientos excluidos salen de la configuración de cada empresa, y se agrega `trans_id` al final. El filtro de prefijos queda en el archivo como en CxPWeb (`PN` y `PI`) y el robot lo cambia al correr por los de la empresa. Una línea del diario (`JDT1`, unida a `OCRD`) entra si cumple todo:

- `OCRD."CardType" = 'S'` y `CardCode` empieza por uno de los prefijos de socio de la empresa. Por defecto:
  - `SGX`: `PN` (nacionales) y `PI` (internacionales), los de CxPWeb;
  - `SDC`: `PN`, `PI` y `PE` (sus proveedores del exterior; decisión del usuario, 2026-12-02).

  Se cambian con `HANA_<EMP>_CXP_PREFIJOS` (§9). Los demás prefijos (`EM` y otros) no entran.
- `JDT1."Account"` está en las cuentas de proveedores de la empresa. Por defecto:
  - `SGX`: `22050505` (proveedores nacionales) y `22100505` (proveedores del exterior);
  - `SDC`: `22050550` (proveedor nacional), `22100505` (proveedor extranjero), `13300504` y `13301505` (anticipos a proveedores; decisión del usuario, 2026-12-02).

  Se cambian con `HANA_<EMP>_CUENTAS_CXP` (§9). Las demás cuentas 22 (recibo de materiales sin factura) no entran. Las `2370xxxx` (aportes y retenciones de nómina) no entran a propósito, aunque tengan saldo abierto con un proveedor.
- `cuentas_por_pagar`: saldo abierto **negativo**, `(BalDueDeb - BalDueCred) < 0` (lo que se debe). `saldos_favor`: saldo **positivo**, `> 0` (anticipos, pagos y notas crédito sin cruzar). Los anticipos de `13300504` y `13301505` tienen saldo positivo, así que van a `saldos_favor`.
- `JDT1."TransId"` no está entre los asientos excluidos de la empresa. Por defecto `SGX` excluye `143851` (decisión de tesorería: un asiento de PN900689026 en `22100505`) y `SDC` ninguno. Se cambian con `HANA_<EMP>_CXP_EXCLUIR_ASIENTOS` (§9).

Prohibido unir `OCRB` o traer cuentas bancarias, `IBAN`, `DflAccount`, `TrsfrAcct` o `TrsfrRef`. La prohibición sigue en CUENTAS_POR_PAGAR aunque exista TESORERIA: la única consulta que lee `OCRB` es la de cuentas de TESORERIA, y solo con el número cifrado en memoria (§15.4).

### 14.2 Columnas

Las dos partes tienen las mismas columnas, con los nombres de `etl/esquema.py` de CxPWeb para que su app lea de aquí sin traducir. En este orden; obligatorias en **negrita**:

**`codigo_sn`**, `nombre_sn`, `nit`, `grupo`, `municipio`, **`cuenta`**, `tipo_doc`, `documento`, `documento_base`, `referencia_1`, `no_referencia`, `comprador`, `total_plazos`, **`no_plazo`**, `condicion_pago`, **`fecha_contabilizacion`**, `fecha_vencimiento`, `fecha_documento`, `dias`, `limite_credito`, `importe_original`, `saldo_vencido`, `valor_abonado`, `sin_vencer`, `valor_cheques`, `d_0_30`, `d_31_60`, `d_61_90`, `d_91_120`, `d_121_150`, `d_151_180`, `d_mas_180`, **`saldo`**, `rango`, **`por_pagar`**, `documento_original`, **`trans_id`**.

Tipos: `total_plazos`, `no_plazo`, `dias` y `trans_id`, enteros; las `fecha_*`, fechas; `limite_credito` a `d_mas_180`, `saldo` y `por_pagar`, montos; lo demás, texto.

- **Signo.** Como en SAP: en `cuentas_por_pagar`, `saldo` y las edades `d_*` son **negativos** y `por_pagar` es el mismo saldo en positivo, lo que muestra la app. En `saldos_favor` es al revés: `saldo` positivo y `por_pagar` negativo.
- `no_plazo` es `JDT1.Line_ID` y `trans_id` es `JDT1.TransId`. `dias` = `DAYS_BETWEEN(fecha_vencimiento, CURRENT_DATE)`: positivo si ya venció. Las edades y `rango` salen de `dias` como en `cxp.sql`: `sin_vencer` si es negativo, `d_0_30` de 0 a 30 (incluidos) y así hasta `d_mas_180`.
- **Llave.** `trans_id` + `no_plazo`, única por empresa y parte. No puede repetirse en la corrida (§4.2).

### 14.3 Corridas y cierre

- Siempre en modo `todo`. `ventana_desde` no aplica: si llega, 422.
- Al cerrar, en una transacción, la API **reemplaza todas** las filas de esa parte y empresa por las recibidas. Lo que se pagó o se cruzó desaparece con el reemplazo.
- **`cuentas_por_pagar` nunca vacía.** Un cierre con 0 filas en `cuentas_por_pagar` falla (§4.3) y los datos anteriores se quedan. `saldos_favor` sí puede llegar vacía.
- **`fecha_corte` y foto diaria**, como CARTERA (§6): `v_cuentas_por_pagar` trae al final `fecha_corte`, la fecha en Bogotá de `extraida_en`; en la corrida `completa` de las 02:00 la API guarda además una foto de `cuentas_por_pagar` con la `fecha_corte` de la corrida (el día anterior), una por empresa y día, que no se borra. `saldos_favor` no tiene foto.
- **Conteo nocturno.** `conteo_sap.<parte>` es el `COUNT(*)` de la misma consulta, en la misma conexión, justo después de extraer.
- **Solicitudes (§7.1).** `CUENTAS_POR_PAGAR` | `null` | `cuentas_por_pagar`, `saldos_favor`. Tesorería pide la actualización del mediodía con una solicitud.

### 14.4 Carpeta

`CUENTAS_POR_PAGAR\<empresa>\aaaa-mm-dd_hhmm_<parte>.csv` dentro de `BASES_SAP_CSV_DIR`, uno por parte y corrida. Se borran a los 90 días.

### 14.5 Totales y comparación (§13.2)

En `CUENTAS_POR_PAGAR`, sin `desde` ni `hasta`, un grupo por parte y cuenta, de menor a mayor: `clave` = `cxp-<cuenta>` o `sf-<cuenta>` (p. ej. `cxp-22050505`). `filas` son las filas de la empresa; `sumas.saldo`, la suma de `saldo` con 2 decimales; `nulos.fecha_vencimiento`, las filas con esa columna en `null`. Una cuenta sin filas no sale.

```json
{"conjunto": "CUENTAS_POR_PAGAR", "empresa": "SDC", "grupos": [{"clave": "cxp-22050550", "filas": 210, "sumas": {"saldo": "-123456789.01"}, "nulos": {"fecha_vencimiento": 0}}]}
```

El robot compara con la regla de §13.2 en `--comparar --conjunto CUENTAS_POR_PAGAR` y después de cada corrida `completa` bien cerrada, como los demás conjuntos.

### 14.6 Validación con SAP (antes de dar el conjunto por bueno)

- **`--comparar`** debe cuadrar en las dos empresas: prueba que lo que hay en MySQL es lo que trae la consulta de SAP.
- **`SGX` contra CxPWeb.** Misma consulta y mismo SAP: a la misma hora, filas y `por_pagar` por cuenta deben ser iguales.
- **`SDC` contra el informe de SAP.** Nunca pasó por CxPWeb: el usuario saca «Antigüedad de saldos de proveedores» a la hora de una corrida y se comparan, por cuenta, el total por pagar y los proveedores con saldo. Las diferencias se explican antes de darlo por bueno (prefijos distintos de los de §14.1, asientos manuales, otras cuentas). Si el informe trae las `2370xxxx` de nómina, esas líneas no entran aquí (§14.1).

## 15. TESORERIA

Aprobado por el usuario el 2026-12-04 (cuentas completas pero cifradas, base `tesoreria_sap` y conexión `tesoreria`) y el 2026-12-11 («Sí, apruebo»: se construye ya, con las cuentas, y queda apagado hasta pasar al VPS). Plan de trabajo: `odd/tasks/tesoreria-beneficiarios.md`.

Los beneficiarios de los pagos de Tesorería y las cuentas bancarias de los proveedores, de `SGX` y `SDC`, más un registro de los cambios de cuenta. Se guarda en `tesoreria_sap` (conexión `tesoreria`, §9). Cada parte tiene su tabla; Tesorería lee solo las vistas de §15.6. Cada fila en MySQL lleva además `empresa` (de la corrida) y `sincronizado_en` (lo pone la API). Única app que lo lee: Tesorería. **El panel y la API de consulta de las apps nunca leen este conjunto.**

### 15.1 Interruptor, corridas y solicitudes

- **Interruptor.** `BASES_SAP_TESORERIA` (§9), **apagado por defecto**, al revés de CUENTAS_POR_PAGAR. Apagado, el robot no extrae, no envía y no compara TESORERIA, y la nocturna queda igual que sin este conjunto.
- **Solo corridas completas del conjunto.** La `completa` de las 02:00 y las de `solicitud` traen siempre las dos partes, en modo `todo` (§4.1). `fecha_corte`, `ventana_desde` y `ventana_hasta` no aplican: si llegan, 422.
- **Solicitudes (§7.1).** `TESORERIA` | `null` | `beneficiarios`, `cuentas_bancarias`. Una app pide siempre el conjunto entero: una `parte` distinta de `null` da 422.
- **Cierre (§4.3).** En una transacción: inserta o actualiza por llave, pone `sincronizado_en`, inactiva lo que no llegó (nunca borra) y escribe el registro de cambios (§15.5). `activas_mysql` son las filas de la empresa con `activo = true`, como en MAESTROS. Una parte con 0 filas no se aplica y la corrida falla. VALIDAR CON EL CATÁLOGO: que las dos empresas tengan cuentas de proveedores en `OCRB`; si una no tiene, se propone una excepción para `cuentas_bancarias`.
- **Conteo nocturno.** `conteo_sap.<parte>` es el `COUNT(*)` de la misma consulta, en la misma conexión, justo después de extraer. Contar no lee números de cuenta.
- PENDIENTE (TB-06): cómo responde la API a una corrida de TESORERIA en un servidor que no tiene configurada la conexión `tesoreria` (GoDaddy hoy).
- PENDIENTE (TB-06): en el VPS, la API se niega a aplicar una corrida de TESORERIA si `DB_TESORERIA_USERNAME` está vacía (§9). Así el usuario compartido de `DB_USERNAME` nunca escribe en `tesoreria_sap`.

### 15.2 Sin carpeta y sin números en claro

- TESORERIA **no escribe CSV**, ni de beneficiarios ni de cuentas: las cuentas son blanco de fraude y los beneficiarios traen correos personales. No deja nada en `BASES_SAP_CSV_DIR`.
- El número de cuenta solo existe en la memoria del robot, entre la lectura de SAP y el cifrado (§15.4). Nunca va a un CSV, a un log, a un archivo de estado, a un mensaje de error ni al cuerpo de una petición.
- Los errores se registran sin valores: solo la clase del error, la parte y el número de fila. Lo mismo el `error` de `fallar` (§4.4), que la API además revisa (§15.4).
- **Barrera.** La consulta de cuentas corre detrás de una barrera: cualquier excepción se vuelve a lanzar como un error con solo la clase, la parte y el número de fila, con `from None`. Así ninguna traza encadenada lleva un valor.
- `robot/etl/registro.py` escribe trazas completas en el log (`exc_info`). Por eso la prueba del número inventado (§15.9) revisa también ese archivo.
- Riesgo menor, documentado: si el proceso de Python se cae, un volcado de memoria de Windows podría guardar el número.
- El catálogo y el diagnóstico que corre el coordinador nunca leen números de cuenta (`CLAUDE.md`).
- `documento`, `tipo_documento` y `correo` son datos personales (Ley 1581 de 2012): ni el robot ni la API escriben sus valores en el log.

### 15.3 `beneficiarios`

Una fila por socio de `OCRD` con `CardType = 'S'`, incluidos los empleados (`CardCode` empieza por `EM`). Llave: `codigo`. Obligatorias en **negrita**.

| Columna | Origen | Tipo |
|---|---|---|
| **`codigo`** | `CardCode` | Texto |
| **`nombre`** | `CardName` | Texto |
| **`tipo`** | `empleado` si `CardCode` empieza por `EM`; si no, `proveedor` | Texto |
| `documento` | `LicTradNum` | Texto |
| `tipo_documento` | `U_HBT_TipDoc`, la misma regla de `clientes` y `proveedores` en MAESTROS (§5.2): el tipo del documento cuyo número va en `documento`, hasta 50 caracteres | Texto |
| `correo` | Regla de abajo. Solo para `proveedor`; `null` para `empleado` | Texto |
| **`activo`** | La regla de socios de §5.1: `false` si `validFor = 'N'` o `frozenFor = 'Y'` | Booleano |

**`correo`.**

1. Origen: `OCRD.E_Mail`. Si no deja una dirección válida, el respaldo es `OCPR.E_MailL` del contacto por defecto del socio (`OCPR.CardCode = OCRD.CardCode` y `OCPR.Name = OCRD.CntctPrsn`).
2. Si el campo trae varias direcciones separadas por `;` o `,`, se toma la primera, sin espacios alrededor.
3. Es `null` si queda vacía o no es una dirección válida: una sola `@`, algo antes, un dominio con al menos un punto, sin espacios y hasta 254 caracteres. La API valida lo mismo (`null` o una dirección válida, si no 422). Ejemplo inventado: `proveedor@example.com`.
4. El respaldo de `OCPR.E_MailL` se mantiene: el diagnóstico de llenado de la orden 052 (TB-01, 2026-12-11) lo confirmó y Tesorería lo aceptó (ticket `20261211-tesoreria-012`). Cubre a pocos proveedores, pero no cuesta una consulta aparte.

### 15.4 `cuentas_bancarias`

Una fila por cuenta de `OCRB` de un socio de `beneficiarios` (`OCRD.CardType = 'S'`). Las cuentas de los empleados no están en SAP: viven en la nómina. Llave: `codigo_socio` + `id_cuenta`.

Una sola consulta del robot lee `OCRB`, con las columnas una por una. Lee el número y la cuenta por defecto del socio (`OCRD.BankCode` y `OCRD.DflAccount`) solo para cifrar y calcular `por_defecto` en memoria. Obligatorias en **negrita**.

| Columna | Origen | Tipo |
|---|---|---|
| **`codigo_socio`** | `OCRB.CardCode` | Texto |
| **`id_cuenta`** | Columna llave de `OCRB`, estable entre corridas. Nunca el número. VALIDAR CON EL CATÁLOGO (se espera `AbsEntry`) | Entero positivo |
| **`banco_codigo`** | `OCRB.BankCode` | Texto |
| `banco_nombre` | `ODSC.BankName` del mismo `BankCode`. VALIDAR CON EL CATÁLOGO si la unión también necesita el país | Texto |
| `tipo_cuenta` | VALIDAR CON EL CATÁLOGO (un campo de `OCRB` o de usuario de la localización colombiana) | Texto, hasta 50 |
| **`por_defecto`** | `true` si es la cuenta por defecto del socio: el robot compara en memoria `BankCode` y el número con `OCRD.BankCode` y `OCRD.DflAccount` | Booleano |
| **`ultimos4`** | Los últimos 4 caracteres del número normalizado | Texto, exactamente 4 dígitos |
| **`huella`** | Ver abajo | Texto, 64 hexadecimales en minúscula |
| **`cifrado`** | Ver abajo | Texto, base64 |
| **`firma`** | Ver abajo | Texto, base64 de 64 bytes |
| **`version_llave`** | Ver abajo | Entero positivo |
| **`firmado_en`** | Hora UTC en que el robot firmó la fila, en ISO 8601 con `Z` y segundos enteros (p. ej. `2026-12-14T07:02:15Z`) | Hora (§4.2) |
| **`activo`** | `true` en toda cuenta que está en SAP; la que deja de llegar queda `false` (§4.1). VALIDAR CON EL CATÁLOGO si `OCRB` tiene una bandera propia de cuenta activa | Booleano |

**Número normalizado.** La columna del número en `OCRB` es VALIDAR CON EL CATÁLOGO (se espera `Account`). El robot le quita espacios, guiones y puntos y lo pasa a mayúscula. De ese número salen `numero`, `ultimos4` y `huella`. PENDIENTE: qué hacer con un número que no termina en 4 dígitos. Hasta decidirlo, el robot falla la corrida con la clase del error y el número de fila, sin valores. PENDIENTE también: si el número normalizado tiene 8 caracteres o menos, `ultimos4` muestra la mitad o más; se decide una longitud mínima o menos dígitos visibles.

**Cifrado y firma**, en la memoria del robot, antes de escribir o enviar nada:

- **`huella`**: HMAC-SHA256 con la llave de huella del robot, en hexadecimal minúscula, sobre estos bytes:

  ```text
  UTF-8("TESORERIA-v1|{banco_codigo}|{tipo_cuenta}|{numero}")
  ```

  `numero` es el número normalizado y un `tipo_cuenta` nulo va como cadena vacía.
  - La misma cuenta da la misma huella en cada corrida: es lo que compara el registro de cambios (§15.5). Un cambio de banco o de tipo con el mismo número da otra huella y cuenta como cambio.
  - El mismo número, con el mismo banco y tipo, da la misma huella en dos socios o en las dos empresas. Por eso solo la ve Tesorería (§15.6).
  - La llave de huella nunca sale del robot. Cambiarla cambia todas las huellas; PENDIENTE (TB-05) su procedimiento, para que no marque todas las cuentas como `cambiada`.
- **`cifrado`**: base64 estándar, con relleno, de `crypto_box_seal` (libsodium; `SealedBox` de PyNaCl) hacia la llave pública de Tesorería. Lo que se sella es este JSON en UTF-8, sin espacios (valores inventados):

  ```json
  {"empresa":"SGX","codigo_socio":"PN000000001","id_cuenta":7,"banco_codigo":"07","tipo_cuenta":"ahorros","numero":"000012345678","firmado_en":"2026-12-14T07:02:15Z"}
  ```

  Con `crypto_box_seal` la llave del robot no puede abrir lo que selló: solo Tesorería, con su llave privada.
- **`firma`**: base64 de la firma Ed25519 separada (64 bytes) del robot sobre estos bytes:

  ```text
  UTF-8("TESORERIA-v1|{empresa}|{codigo_socio}|{id_cuenta}|{version_llave}|{banco_codigo}|{tipo_cuenta}|{por_defecto}|{activo}|{ultimos4}|{huella}|{firmado_en}|") + los bytes de cifrado (decodificado del base64)
  ```

  - `id_cuenta` y `version_llave` van en decimal, sin ceros a la izquierda. `por_defecto` y `activo` van como `true` o `false`. Un `tipo_cuenta` nulo va como cadena vacía. `firmado_en` va tal como en la fila.
  - El robot firma de nuevo en cada corrida, con un `firmado_en` nuevo.
  - La firma **nunca cubre el número en claro**: un número de cuenta es tan corto que se podría adivinar contra la firma. Cubrir `huella` no revela nada: ya se guarda en MySQL.
  - **La API también verifica la firma** con la llave pública de verificación del robot, que es pública y no es un secreto. A una fila cuya firma no verifica le responde 422, sin valores. La API nunca tiene la llave privada de Tesorería ni las llaves de firma o de huella del robot.
  - Una cuenta que la API inactiva porque no llegó conserva la firma con que llegó, hecha con `activo = true`, así que ya no verifica. Tesorería no paga ni verifica cuentas inactivas.
- **`version_llave`**: la versión del juego de llaves con que se selló y firmó (la pública de Tesorería y la de firma del robot). Sube en 1 al rotar cualquiera de las dos. Tesorería guarda una lista de versiones retiradas y las rechaza. PENDIENTE (TB-05 y T1 de Tesorería): cómo se rotan, cómo recibe Tesorería la llave pública de firma y cómo se comparte la lista de versiones retiradas.
- **Llaves.**
  - El robot las lee de archivos fuera del repo, nunca del repo ni de una variable con la llave en texto.
  - La llave de huella tiene al menos 32 bytes al azar y la misma clasificación que la llave privada de firma. Nunca va al servidor, a un `.env`, a un respaldo sin cifrar ni a una carpeta sincronizada.
  - Si la llave de huella se filtra, con `huella` y `ultimos4` se pueden probar todos los números posibles en segundos. Es un incidente de la Ley 1581 (se avisa a la SIC) y la llave se cambia.
  - La llave pública de Tesorería va fijada: su SHA-256 queda fijo en el robot (en el repo o en el código), y el robot no sella si el archivo no coincide. Tesorería fija igual la llave pública de verificación del robot.
  - PENDIENTE (TB-05): cómo se rotan las llaves.
  - PENDIENTE (TB-05 y TB-06): los nombres de las variables que se agregan a §9. En el robot, las rutas de sus llaves; en el servidor, la llave pública de verificación del robot.

**Lo que comprueba Tesorería (su tarea T1)**, antes de pagar a una cuenta:

1. Verifica la firma con la llave pública del robot, antes de abrir `cifrado`.
2. Rechaza una `version_llave` retirada.
3. Rechaza una firma con `firmado_en` anterior a la última que vio para esa cuenta, o de hace más de 48 horas.
4. Abre el sobre y comprueba que `empresa`, `codigo_socio`, `id_cuenta`, `banco_codigo`, `tipo_cuenta` y `firmado_en` coinciden con la fila, y que los últimos 4 caracteres de `numero` son `ultimos4`.
5. Detecta los cambios por su cuenta: guarda su propio hash con sal del último `numero` que verificó o pagó para cada cuenta, lo compara y, si cambió, pide su propia aprobación. No depende del registro de cambios (§15.5).

**Validación de la API.** 422 como en §4.2, con la fila y la columna en `errors` y **nunca el valor** en el mensaje, si:

- `ultimos4` no son exactamente 4 dígitos;
- `huella` no son 64 hexadecimales en minúscula;
- `cifrado` no es base64 válido o, decodificado, tiene menos de 49 bytes (48 del sobre más el contenido);
- `firma` no es base64 de exactamente 64 bytes;
- `version_llave` no es un entero positivo;
- `firmado_en` no es una hora UTC con `Z` y segundos enteros;
- `firma` no verifica con la llave pública de verificación del robot;
- `codigo_socio`, `banco_codigo` o `tipo_cuenta` traen `|`, que separa los campos de la firma y de la huella;
- **número en claro:** `cifrado`, `tipo_cuenta` o `banco_nombre` parece un número de cuenta, es decir, trae solo dígitos, espacios o guiones y tiene 6 dígitos o más.

Sobre la regla de número en claro:

- No revisa `codigo_socio`, `banco_codigo` ni `ultimos4`: un `codigo_socio` puede ser un NIT solo con dígitos y `banco_codigo` es un código.
- Aplica a `cuentas_bancarias`, no a `beneficiarios`, donde `documento` sí es un número.
- En las corridas de TESORERIA, la API la aplica también al `error` de `fallar` (§4.4), porque el panel muestra las corridas. Ahí rechaza cualquier tramo de 6 dígitos o más, aunque lleve espacios o guiones en medio: 422, y la corrida vence sola (§4.1) si el robot no manda otro texto.
- Es una red de seguridad, no la garantía. La garantía es la prueba del número inventado (§15.9).

### 15.5 Registro de cambios: `cuentas_bancarias_cambios`

Lo lleva la API, no el robot. Al aplicar cada corrida bien cerrada, compara por (`empresa`, `codigo_socio`, `id_cuenta`) la `huella` y el estado de antes con lo que llegó, y agrega una fila por cuenta que cambió:

| `tipo_cambio` | Cuándo |
|---|---|
| `nueva` | La cuenta no existía en MySQL |
| `cambiada` | Existía y llegó con otra `huella` (otro número, banco o tipo), también si estaba inactiva y vuelve con otro número, o si vuelve y su `huella` de antes ya se purgó (§15.7) |
| `reactivada` | Estaba inactiva y vuelve con la misma `huella` |
| `inactivada` | Estaba activa y no llegó en la corrida, o llegó con `activo = false` |

Columnas:

- `id`: entero creciente, único y estable, que nunca se reutiliza. Tesorería lo usa para saber qué cambios ya leyó.
- `empresa`, `sap_card_code` (el `codigo_socio`) e `id_cuenta`.
- `tipo_cambio`.
- `ultimos4_antes` (`null` en `nueva`), `ultimos4_despues` (`null` en `inactivada`) y `banco_codigo` (el de después; en `inactivada`, el último conocido).
- `detectado_en`: el `aplicada_en` de la corrida (§4.3).
- `cambiado_en_sap`: `null`. PENDIENTE: todavía no hay una fuente confiable de la hora del cambio en SAP.

Reglas:

- **Solo se inserta.** La app nunca borra filas de esta tabla ni cambia sus columnas, salvo la purga de `ultimos4_antes` y `ultimos4_despues` de §15.7.
- Una cuenta que cambia da exactamente una fila por corrida.
- Solo se compara la `huella`. Como incluye `banco_codigo` y `tipo_cuenta` (§15.4), un cambio de banco o de tipo con el mismo número también da `cambiada`.
- **Es informativo, no un control de pagos.** Un usuario con escritura en MySQL podría alterarlo. Tesorería detecta los cambios por su cuenta al abrir el sobre (§15.4, su T1).
- PENDIENTE (TB-06 y TB-07): el usuario de escritura no tiene `DELETE` sobre `cuentas_bancarias_cambios`, y su `UPDATE` se limita a las columnas `ultimos4_antes` y `ultimos4_despues` para la purga. Lo impone MySQL (permisos por columna o un trigger que rechace lo demás), no solo la app.
- **Primera carga, sin filas** (Tesorería, 2026-12-14). Si antes de aplicar la corrida la empresa no tiene ninguna fila en `cuentas_bancarias`, la corrida es la línea base y no agrega filas a este registro. Así el bloqueo de 72 horas de Tesorería sobre las cuentas `nueva` y `cambiada` no frena los pagos de los primeros días. Desde la corrida siguiente se registra todo cambio.

### 15.6 Vistas y permisos

| Vista | Qué trae |
|---|---|
| `v_beneficiarios` | `empresa`, las columnas de §15.3 y `sincronizado_en` |
| `v_cuentas_bancarias` | `empresa`, todas las columnas de §15.4, también `huella`, y `sincronizado_en` |
| `v_cuentas_bancarias_cambios` | Todas las columnas de §15.5 |

- `v_cuentas_bancarias` trae `huella` para que Tesorería pueda rearmar los bytes firmados (§15.4). Tesorería ya puede abrir todos los números, así que no gana nada nuevo.
- En el VPS, cada vista se da con `GRANT SELECT`, una por una, al usuario de solo lectura de Tesorería. Nunca permiso sobre la base entera ni sobre las tablas, y ninguna otra app ni agente recibe permiso en `tesoreria_sap`.
- Mientras la app siga en GoDaddy, donde cPanel da permisos por base y no se podrían aislar estas vistas, el conjunto queda apagado.
- Una prueba de arquitectura comprueba que el panel y la API de consulta de las apps no leen este conjunto (TB-08).

### 15.7 Retención

- 30 días después de que una cuenta o su socio quedan inactivos, la API pone `cifrado` y `firma` en `null`.
- `huella` también pasa a `null`, pero solo cuando la cuenta misma lleva 30 días inactiva. La purga nunca toca la `huella` de una cuenta activa, así el agregado de §15.8 sigue cuadrando.
- Por eso `cifrado`, `firma` y `huella` son obligatorias en el lote (§15.4), pero pueden ser `null` en MySQL y en `v_cuentas_bancarias`.
- La fila y su `ultimos4` se quedan. El registro de cambios sigue su propia regla, al final de esta sección.
- Si la cuenta vuelve a estar activa, la siguiente corrida trae `cifrado`, `firma` y `huella` de nuevo. Si su `huella` ya se había purgado, el registro de cambios marca `cambiada` (§15.5).
- **`ultimos4` del registro de cambios.** Propuesta de Tesorería (2026-12-14): 30 días después de `detectado_en`, la API pone `ultimos4_antes` y `ultimos4_despues` en `null`. La fila y el resto de sus columnas se quedan. Tesorería solo los lee dentro de su ventana de 72 horas, y 30 días cubren además la conciliación del mes. PENDIENTE (usuario): el plazo final se decide cuando el contrato del centro `bases-tesoreria` v1 pase por su aprobación.

### 15.8 Totales y comparación (§13.2)

En `TESORERIA`, sin `desde` ni `hasta`, dos grupos en este orden: `beneficiarios` y `cuentas_bancarias`.

- `filas` son las filas de la empresa con `activo = true`. `sumas` y `nulos` van vacíos, `{}`.
- Además, solo en TESORERIA, cada grupo trae `huellas`: `{}` en `beneficiarios` y `{"cuentas": "<agregado>"}` en `cuentas_bancarias`.
- **Agregado.** Las líneas `codigo_socio|id_cuenta|huella` de las cuentas activas de la empresa, ordenadas por bytes de menor a mayor y unidas por `\n`, sin salto final. Se calcula su SHA-256 en hexadecimal minúscula y se envían los primeros 32 caracteres, que caben en los 40 de §13.3. Sin cuentas activas, el agregado es `e3b0c44298fc1c149afbf4c8996fb924` (el SHA-256 de la cadena vacía).

```json
{"conjunto": "TESORERIA", "empresa": "SGX", "grupos": [{"clave": "beneficiarios", "filas": 1500, "sumas": {}, "nulos": {}, "huellas": {}}, {"clave": "cuentas_bancarias", "filas": 900, "sumas": {}, "nulos": {}, "huellas": {"cuentas": "0123456789abcdef0123456789abcdef"}}]}
```

(Cifras y agregado inventados.)

- El robot saca el mismo agregado de SAP con las huellas que acaba de calcular, con la misma consulta única de cuentas. Nunca viajan números, `ultimos4` ni huellas sueltas: solo conteos y el agregado.
- **Regla para cuadrar**: la de §13.2, y además `huellas.cuentas` igual como texto. Si no cuadra, la diferencia va con `campo` = `huellas.cuentas` (§13.3).
- El robot compara después de cada corrida `completa` bien cerrada y con `--comparar --conjunto TESORERIA`, solo si `BASES_SAP_TESORERIA` está encendido.

### 15.9 Validación con SAP (antes de encenderlo)

- **Columnas de `OCRB`, sin leer números.** El coordinador confirma con el catálogo, o con un modo de solo lectura que liste los nombres y tipos de las columnas, nunca sus valores:
  - la columna de `id_cuenta`, con un conteo por empresa: `COUNT(*)` igual a `COUNT(DISTINCT <columna>)`;
  - la columna de `tipo_cuenta`;
  - la columna del número;
  - la unión con `ODSC` para `banco_nombre`;
  - si `OCRB` tiene bandera de cuenta activa;
  - que las dos empresas tengan cuentas de proveedores.

  Ni el catálogo ni el diagnóstico seleccionan la columna del número.
- **Correo.** Resuelto: el respaldo de `OCPR.E_MailL` se mantiene (§15.3, punto 4).
- **Con fakes, antes del primer número real:**
  - un número inventado (`000012345678`) no aparece en ningún CSV, log, archivo de estado ni cuerpo de petición, tampoco en el log escrito con trazas (`exc_info`, §15.2) (TB-05);
  - la API rechaza con 422 un número en claro y una fila con firma que no verifica (TB-06);
  - una cuenta cambiada agrega exactamente una fila de cambio (TB-07).
- **`--comparar --conjunto TESORERIA`** cuadra en las dos empresas.
- Antes del primer número real, el usuario hace sus pasos U2, U3, U5, U7 y U12 de `odd/tasks/tesoreria-beneficiarios.md`.

## 16. Datos para Compras

Para la app de Compras y Proveedores (oficina `compras`, contrato del centro `bases-compras`, ticket `20261218-compras-018`). Todo se guarda en `maestros_sap` (conexión `maestros`, sin base nueva ni variables de entorno nuevas), para que Compras necesite permiso en una sola base. Las dos empresas, `SGX` y `SDC`. Solo lectura de SAP: nada se escribe en SAP, no se lee `OCRB` ni datos de empleados.

Es un cambio menor y compatible, con la excepción de transición de §4.2: se despliega primero el servidor y después el robot. Un robot que todavía no envía las partes o columnas nuevas sigue funcionando (excepciones de transición de §4.1 y §4.2): las columnas quedan `null` y las tablas nuevas sin filas hasta su primera corrida con ellas.

### 16.1 Catálogos: `cuentas_contables`, `centros_costo` y `unidades_medida`

- Partes de MAESTROS (§5.1 y §5.2), siempre en modo `todo`, en la nocturna y en la solicitud `MAESTROS` | `catalogos` (§7.1). Siguen además en las carpetas `CONTABILIDAD` (`OACT`, `OPRC`) e `INVENTARIO` (`OUOM`) de cada domingo (plan §5; decisión del usuario, 2026-12-21), y como toda parte de MAESTROS quedan también en el CSV de cada corrida (`MAESTROS\<EMP>\<parte>\`).
- Solo las columnas de §5.2. Nunca saldos ni movimientos de `OACT`.
- Como los demás catálogos: nunca se borran filas; las que dejan de llegar en una corrida con la parte quedan con `activo = false`.
- **Totales (§13.2).** Una clave por parte con `filas` = las de `activo = true`, sin sumas ni nulos. Mientras el robot no las calcule, la comparación nocturna de MAESTROS marca esas tres claves como diferencia: es esperado durante la transición y se acaba con el despliegue del robot.
- Vistas `v_cuentas_contables`, `v_centros_costo` y `v_unidades_medida`: `empresa`, las columnas de §5.2 en ese orden y `sincronizado_en`.
- Por validar con `--catalogo` antes de la primera carga: que esas columnas existan con esos nombres en las dos empresas (hoy las consultas de la carpeta dicen «VALIDAR CON DATOS REALES»).

### 16.2 Proveedores: `bloqueado` y `correo_contacto`

- **`bloqueado`** (booleano): `frozenFor = 'Y'`. `activo` no cambia: sigue en `false` si `validFor = 'N'` o `frozenFor = 'Y'` (§5.1).
- **`correo_contacto`** (texto): el `E_MailL` del contacto por defecto (`OCPR` con el mismo `CardCode` y `Name = CntctPrsn`); si hay varios contactos con ese nombre, el menor correo no vacío; `null` si no hay. Es el mismo cruce de `OCPR` de TESORERIA (§15.3), pero **como llega de SAP**: sin partir por `;` o `,` ni validar. La API tampoco valida el formato.
- Van al final de `proveedores` y de `v_proveedores`, después de `tipo_documento`, y son opcionales en el encabezado del lote (§4.2). Las filas ya guardadas las tienen `null` hasta la siguiente corrida que traiga al proveedor; la nocturna completa las llena todas.
- Ni el robot ni la API escriben correos en el log.
- **Vista `v_proveedores_compras`**: `empresa`, `codigo`, `nombre`, `nit`, `tipo_documento`, `activo`, `bloqueado`, `correo` (`correo` de `proveedores` si no está vacío; si no, `correo_contacto`; tal como llegan, así que puede traer varias direcciones separadas), `actualizado_en_sap` y `sincronizado_en`. Sin los socios cuyo `codigo` empieza por `EM` (empleados).

### 16.3 COMPRAS: `ordenes_compra`

Una fila por orden de compra (`OPOR`, solo el encabezado). Llave `doc_entry`, única por empresa.

| Columna | Origen | Tipo |
|---|---|---|
| **`doc_entry`** | `DocEntry` | Entero |
| **`numero_documento`** | `DocNum` | Entero |
| **`fecha`** | `DocDate` | Fecha |
| **`codigo_proveedor`** | `CardCode` | Texto |
| **`estado`** | `DocStatus`: `abierto` (`O`) o `cerrado` (`C`) | Texto |
| **`cancelada`** | `CANCELED <> 'N'` | Booleano |
| `referencia_app` | Campo de usuario con el número de la compra en la app de Compras | Texto, hasta 50 |
| **`actualizado_en_sap`** | `UpdateDate` y `UpdateTS`, como en §5.1 | Fecha y hora |

- **`referencia_app`.** El campo todavía no existe en SAP: lo decide Compras con el usuario. Hasta entonces el robot pone en la expresión marcada `-- @referencia_app` `CAST(NULL AS NVARCHAR(50))`, y la columna llega `null`. Cuando exista, cambiar esa expresión es un PATCH de este contrato.
- **Modo.** Siempre `todo`, pero sin columna `activo` y sin borrar: en SAP una orden de compra no se borra, se cancela o se cierra, así que basta con actualizar por llave.
- **Ventana.** El robot trae las órdenes con `DocDate` **o** `UpdateDate` desde `ventana_desde` = `ADD_DAYS(CURRENT_DATE, -6 - DAYOFMONTH(CURRENT_DATE))`, calculada en HANA antes y después de extraer como en §10.1. Así, una orden vieja que se cierra o se cancela vuelve a llegar con su estado nuevo. La API acepta `ventana_desde` entre `2026-01-01` y mañana; si falta o queda fuera, 422. Una fila con `fecha` anterior a `ventana_desde` **no** da 422 (puede venir por `UpdateDate`). `fecha_corte` no aplica.
- **Carga inicial.** Una vez, a mano, el robot corre `COMPRAS` de cada empresa con `ventana_desde` = `2026-11-01`.
- **Cierre**, en una transacción: inserta o actualiza por `doc_entry` las recibidas, con `sincronizado_en`. Nunca borra ni inactiva. Sin foto diaria.
- **Puede llegar vacía** (§4.3). Una ventana sin órdenes nuevas ni cambiadas es posible: un cierre con 0 filas vale y no cambia nada.
- **Corrida nocturna.** En la `completa` de las 02:00, para las dos empresas. `conteo_sap.ordenes_compra` es el `COUNT(*)` de la misma consulta, en la misma conexión; `activas_recibidas` = `recibidas`; `activas_mysql`, las filas de la empresa escritas por este cierre.
- **Solicitudes (§7.1).** `COMPRAS` | `null` | `ordenes_compra`, de `SGX` o `SDC`.
- **Carpeta.** `COMPRAS\<EMP>\ordenes_compra\aaaa-mm-dd_hhmm.csv` dentro de `BASES_SAP_CSV_DIR`; se borran a los 90 días.
- **Sin totales ni comparación** (§13.2).
- Vista `v_ordenes_compra`: `empresa`, las columnas de la tabla en ese orden y `sincronizado_en`.

### 16.4 Permisos

- Compras lee solo `v_proveedores_compras`, `v_cuentas_contables`, `v_centros_costo`, `v_unidades_medida` y `v_ordenes_compra`, con su propio usuario MySQL de solo lectura.
- **GoDaddy** (decisión del usuario, 2026-12-21: «hazlo de una vez en donde está alojado»): cPanel da permisos por base, así que el usuario de Compras tiene `SELECT` sobre `maestros_sap` entera y también podría leer las demás vistas y tablas de MAESTROS, con datos personales de clientes y contactos. El usuario lo aceptó. Compras se compromete por contrato a leer solo las cinco vistas.
- **VPS:** `compras_ro` con `GRANT SELECT` vista por vista, solo esas cinco. Nunca permiso sobre la base entera ni sobre las tablas.
- Ningún permiso de Compras en `bases_sap`, `cartera_sap`, `ventas_sap` ni `tesoreria_sap`.

### 16.5 Validación con SAP (antes de dar las vistas por buenas)

- Catálogos: filas por empresa contra `COUNT(*)` de `OACT`, `OPRC` y `OUOM` el mismo día.
- `ordenes_compra`: filas por mes de la carga inicial contra `COUNT(*)` de `OPOR` por `DocDate`. Antes de la primera carga, validar con `--catalogo` que `OPOR.UpdateTS` exista en las dos empresas.
- `bloqueado` y `correo_contacto`: conteos de proveedores bloqueados y con correo de contacto contra el diagnóstico `correos_proveedores`.
