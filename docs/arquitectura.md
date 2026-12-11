# Arquitectura de Bases de datos SAP

Cómo está armado el código: quién es dueño de cada carpeta, cómo se carga un módulo, qué puede usar cada módulo de los demás, en qué base vive cada tabla y cómo se prueba. Es tan obligatorio como `CLAUDE.md`. Si algo de aquí no coincide con el código, manda el código y se corrige este documento.

El alcance, las decisiones y las sesiones están en [`plan-bases-sap.md`](plan-bases-sap.md); aquí se citan por sección (§3, §9…).

## Ruta rápida según tu sesión

| Si eres… | Lee primero |
|---|---|
| Datos y API | §1, §2, §3, §4, §5 y [`contrato-robot.md`](contrato-robot.md) |
| Robot | §1, §4 (bases y vistas) y [`contrato-robot.md`](contrato-robot.md) |
| Panel | §1, §2, §3 y §5 |
| Cualquiera, antes de un PR | §6, §7 y §8 |

## 1. Mapa del repositorio y dueños

```
app/
  Models/User.php          ← identidad compartida (cimientos)
  Modules/Core/            ← ingreso, usuarios y roles, auditoría, layout (cimientos)
  Modules/Sap/             ← datos, robot, solicitudes y API (Datos y API)
  Modules/Panel/           ← panel de TI (Panel)
  Providers/               ← AppServiceProvider y ModulesServiceProvider (cimientos)
  Support/Modules/         ← cargador de módulos (cimientos)
  Support/Navigation/      ← NavItem y NavRegistry (cimientos)
bootstrap/  config/  routes/  database/   ← base (cimientos)
robot/                     ← robot en Python (Robot)
tests/
  Architecture/            ← reglas de fronteras (cimientos)
  Fixtures/Modules/Demo/   ← módulo de ejemplo de las pruebas (cimientos)
  Modules/<Modulo>/        ← pruebas de cada módulo
docs/                      ← plan, arquitectura y contrato del robot
```

Cada sesión escribe solo en su zona (§9 del plan):

| Sesión | Zona | Migraciones |
|---|---|---|
| Cimientos | Esqueleto, CI, protecciones, `CLAUDE.md`, `docs/arquitectura.md`, `docs/contrato-robot.md`, `app/Modules/Core/**`, `tests/Modules/Core/**` | `2026_11_01_*` |
| Datos y API | `app/Modules/Sap/**`, `tests/Modules/Sap/**` | `2026_11_02_*` |
| Robot | `robot/**` y sus pruebas | — |
| Panel | `app/Modules/Panel/**`, `tests/Modules/Panel/**` | `2026_11_03_*` |

Todo lo que no está en una zona es de la base: `bootstrap/`, `config/`, `routes/`, `app/Providers/`, `app/Support/`, `database/` (raíz), `tests/TestCase.php`, `tests/Pest.php`, `tests/Architecture/`, `tests/Fixtures/`, `composer.json`, `package.json` y sus lockfiles, `phpunit.xml`, `phpstan.neon`, `.github/`, `.githooks/` y `.claude/`. Si necesitas cambiar algo de ahí, detente y pídelo al usuario.

## 2. Anatomía de un módulo

### 2.1 Carpetas

```
app/Modules/<Modulo>/
  Providers/<Modulo>ServiceProvider.php   ← obligatorio: final, extiende ModuleServiceProvider
  Contracts/              ← lo único que otros módulos pueden usar (§3)
  Http/Controllers/  Http/Requests/
  routes/web.php  routes/api.php
  database/migrations/  database/seeders/  database/factories/
  resources/views/  resources/lang/es/    ← "<clave>::…"
  config/<clave>.php
  README.md
```

- El nombre de la carpeta es el nombre del módulo en PascalCase. La **clave** es ese nombre en minúsculas (`Sap` → `sap`) y nombra rutas, vistas, traducciones y configuración.
- Crea una carpeta solo cuando tenga un archivo. Hoy cada módulo tiene su proveedor y su `README.md`.

### 2.2 Qué carga la base sin que hagas nada

`App\Providers\ModulesServiceProvider` (en `bootstrap/providers.php`) descubre los módulos con `ModuleRegistry`, **Core primero** y el resto en orden alfabético, y registra el `<Modulo>ServiceProvider` de cada uno. El proveedor extiende `App\Support\Modules\ModuleServiceProvider`, que deduce el módulo de la carpeta donde vive y carga, si existen:

| Qué | Cómo queda |
|---|---|
| `config/<clave>.php` | `config('<clave>.*')`. Puede usar `env()`, como `config/`. |
| `database/migrations/` | Corre con `php artisan migrate`. |
| `resources/views/` y `resources/lang/` | `view('<clave>::vista')` y `__('<clave>::archivo.llave')`. |
| `routes/web.php` | Middleware `web`, prefijo `/<webPrefix()>`, nombres `<clave>.*`. |
| `routes/api.php` | Middleware `api`, prefijo `/api/<apiPrefix()>`, nombres `<clave>.api.*`. |

Con las rutas cacheadas (`php artisan optimize`), el proveedor no las vuelve a cargar. Los errores de `/api/*` siempre responden JSON (`bootstrap/app.php`).

### 2.3 Ganchos

`register()` y `boot()` son `final`. El módulo solo sobrescribe estos métodos:

| Gancho | Cuándo corre | Para qué |
|---|---|---|
| `registerModule()` | En `register()`, después de la configuración | Bindings, p. ej. la implementación de un contrato. |
| `bootModule()` | Al final de `boot()` | Policies, listeners, comandos de Artisan. |
| `schedule(Schedule)` | Al resolver `Schedule` | Tareas programadas. cPanel corre `schedule:run` cada minuto. |
| `navigation(NavRegistry)` | Al resolver `NavRegistry` | Entradas del menú. |
| `webPrefix()` / `apiPrefix()` | Al cargar rutas | Prefijo sin barras; por defecto la clave. |

Ejemplo (nombres de clases ilustrativos):

```php
final class SapServiceProvider extends ModuleServiceProvider
{
    protected function registerModule(): void
    {
        $this->app->singleton(MaestrosReader::class, EloquentMaestrosReader::class);
    }

    protected function bootModule(): void
    {
        $this->commands([VencerSolicitudes::class]);
    }

    protected function schedule(Schedule $schedule): void
    {
        $schedule->command('sap:vencer-solicitudes')->everyFiveMinutes()->withoutOverlapping();
    }
}
```

Nunca edites `bootstrap/providers.php`, `routes/*.php` ni `routes/console.php` para un módulo: todo entra por estos ganchos.

### 2.4 Los tres módulos

| Módulo | URL web | URL API | Migraciones | Dueña |
|---|---|---|---|---|
| Core | `/` (raíz), `core.*` | `/api/core/*`, `core.api.*` | `2026_11_01_*` | Cimientos |
| Sap | `/sap/*`, `sap.*` | `/api/sap/*`, `sap.api.*` | `2026_11_02_*` | Datos y API |
| Panel | `/panel/*`, `panel.*` | `/api/panel/*`, `panel.api.*` | `2026_11_03_*` | Panel |

Core sirve la raíz (`/`, `/login`, `/auth/microsoft`…): sus rutas no pueden empezar con `/sap` ni `/panel`. `routes/web.php` no tiene rutas propias.

## 3. Regla entre módulos

Un módulo usa otro **solo por su espacio `App\Modules\<Otro>\Contracts`**, y solo si esta tabla lo permite:

| Módulo | Puede usar |
|---|---|
| Core | Ningún otro módulo |
| Sap | `App\Modules\Core\Contracts` |
| Panel | `App\Modules\Core\Contracts` y `App\Modules\Sap\Contracts` |

- Panel lee los datos de Sap por contratos (interfaces y objetos de datos), nunca por sus modelos, tablas o controladores.
- Si te falta un contrato de otro módulo, pídelo a su dueña: tú no lo escribes.
- `App\Support` no usa módulos, salvo `App\Modules\Core\Contracts`.
- En `App` no quedan `dd`, `dump`, `ray`, `var_dump` ni `die`.

`tests/Architecture/ModulesTest.php` lo comprueba para cada módulo que encuentra. Un módulo nuevo necesita su fila en `$mayUse` de esa prueba.

## 4. Bases de datos y conexiones

Seis bases en el mismo servidor MySQL (§3 del plan), una conexión por base:

| Conexión | Base | Qué guarda |
|---|---|---|
| `app` (por defecto) | `bases_sap` | Solicitudes, corridas, lotes, usuarios del panel, apps conectadas, auditoría |
| `maestros` | `maestros_sap` | Tablas del conjunto MAESTROS |
| `cartera` | `cartera_sap` | Tablas del conjunto CARTERA |
| `ventas` | `ventas_sap` | Tablas de los conjuntos VENTAS, PEDIDOS y PRODUCCION |
| `empleados` | `empleados_sap` | Solo la vista `v_empleados` (SGX Gastos), que lee `proveedores` de `maestros_sap` |
| `tesoreria` | `tesoreria_sap` | Vistas para Tesorería (llegan en una tarea posterior) |

- Una migración de un conjunto declara su conexión; el migrador la usa en `up()` y `down()`:

  ```php
  return new class extends Migration
  {
      protected $connection = 'maestros';

      public function up(): void
      {
          Schema::create('clientes', function (Blueprint $table) { /* … */ });
      }
  };
  ```

- Los modelos de un conjunto declaran `protected $connection = 'maestros';` (o `'cartera'` o `'ventas'`).
- **Bases de una sola app** (`empleados_sap`, `tesoreria_sap`): no tienen tablas, solo vistas que leen otra base con `SQL SECURITY DEFINER`, creadas por el usuario de la app. Así el usuario de solo lectura de esa app recibe permiso solo en su base. El nombre de la base leída sale de `config('database.connections.<conexion>.database')`, nunca escrito a mano. Solo MySQL lee otra base desde una vista: en SQLite la migración no crea nada y la prueba corre en CI (MySQL 8). Si en cPanel se renombra o se borra el usuario MySQL de la app, esas vistas fallan con «definer does not exist»: en producción se recrean con una migración nueva, o revirtiendo y volviendo a correr solo su migración, nunca con `migrate:refresh`.
- **Las apps nunca leen tablas.** Leen vistas estables `v_*` (`v_clientes`, `v_articulos`, `v_cartera`…) con un usuario MySQL de solo lectura por app, con permiso solo en las bases que usa (§3 y §4 del plan).
- Nunca se borran filas de los maestros: lo que falta en una corrida completa queda inactivo.
- **Prefijos de migraciones:** cada módulo usa el suyo (`config/modules.php`) y numera con el sufijo: `2026_11_02_000001_create_…`. La base usa `0001_01_01_*`.
- **Seeders y factories:** `app/Modules/<Modulo>/database/seeders/` (`App\Modules\<Modulo>\Database\Seeders`) y `database/factories/` (`…\Database\Factories`). `composer.json` ya trae su entrada PSR-4. `DatabaseSeeder` corre `<Modulo>DatabaseSeeder` siempre y `<Modulo>DemoSeeder` solo en `local`, si existen.

## 5. Pruebas

Las pruebas de un módulo van en `tests/Modules/<Modulo>/Unit` y `tests/Modules/<Modulo>/Feature`; las de la base, en `tests/Unit`, `tests/Feature` y `tests/Architecture`. Son las suites `Unit`, `Feature`, `Modules` y `Architecture` de `phpunit.xml`, y todas extienden `Tests\TestCase`, que:

- usa `LazilyRefreshDatabase` en las tres conexiones: la primera consulta a cualquiera migra las bases de prueba y abre la transacción de la prueba en las tres;
- borra `maestros` y `cartera` antes de migrar, porque `migrate:fresh` solo borra la conexión por defecto;
- activa `Http::preventStrayRequests()`: toda llamada HTTP sin `Http::fake()` falla;
- llama `withoutVite()`: las vistas se pintan sin `public/build`.

En tu equipo las pruebas corren en SQLite en memoria (una base por conexión); CI las corre en MySQL 8 con cuatro bases. Evita SQL propio de un motor. Las pruebas nunca tocan SAP, la VPN, GoDaddy ni correo real.

## 6. Comandos

| Comando | Hace |
|---|---|
| `composer format` | Pint corrige el estilo. |
| `composer lint` | `pint --test` y Larastan nivel 6. `env()` solo vale en `config/` y `app/Modules/*/config/`. |
| `composer test` | `config:clear` y todas las suites. |
| `php artisan test tests/Modules/Sap` | Solo tu módulo, mientras trabajas. |

## 7. CI

`.github/workflows/ci.yml` corre en cada PR a `main` que cambie algo más que documentación. Un PR encadenado corre cuando lo cambias a `main` y lo sincronizas. Ningún PR se fusiona en rojo.

| Job | Qué hace |
|---|---|
| Lint | PHP 8.3, `composer lint`. |
| Tests | PHP 8.3 con MySQL 8; crea las cuatro bases de prueba y corre `composer test`. |
| Assets | Node 22, `npm ci` y `npm run build`, y falla si `public/build` no coincide con lo commiteado: después de tocar `resources/`, corre `npm run build` y commitea `public/build`. Tailwind solo lee las vistas Blade de la app (`source(none)` en `resources/css/app.css`), así que ni los docs, ni los comentarios, ni `vendor/` cambian el build. |
| Robot | Python 3.14, `pip install -r requirements-dev.txt` y `pytest` en `robot/`. Las pruebas usan fakes: nada de SAP, VPN ni red. |

## 8. Protecciones locales de `main`

GitHub no aplica reglas en este repositorio privado, así que `main` se protege en tu equipo:

| Protección | Qué hace |
|---|---|
| `.githooks/pre-push` | Rechaza cualquier push que cree, cambie o borre `main`. |
| `.claude/settings.json` (deny) | Push a `main`, push forzado, `--no-verify`, cambiar `core.hooksPath` y fusionar por `gh api`. |
| `.claude/settings.json` (ask) | `gh pr merge` pide aprobación al usuario. |

El usuario activa el hook una vez por clon: `git config core.hooksPath .githooks`. Nunca intentes saltarte estas protecciones; si una te bloquea, detente y avísale al usuario.

## 9. Contrato del robot

[`contrato-robot.md`](contrato-robot.md) define lo que el robot envía y lo que la API responde: firma HMAC, lotes, solicitudes y conteos. Lo comparten Datos y API y Robot, que trabajan en paralelo: **no cambia sin avisarle al usuario**, y un cambio va en su propio PR.

## 10. Diseño

El panel es de TI y lleva solo la marca de Segurex (§3 del plan). Las reglas salen del manual de marca v2, la skill `frontend-marca-sgx-sydc-v2`:

- **Logo como imagen**, nunca el nombre en texto: `public/img/logo-segurex-blanco.png` (el logo blanco del manual v2) con `<x-ui.logo />`, alto fijo y ancho automático, solo sobre el encabezado `bg-brand-head` (gris en claro, casi negro en oscuro). El texto sobre el encabezado va en blanco (`text-on-brand` o `text-brand-head-fg`; el secundario, `text-brand-head-muted`): el naranja ahí no da contraste.
- **Etiquetas y avisos de marca**: fondo `bg-brand-tint` y texto `text-brand-ink` (el `badge` con `tone="brand"`). Nunca texto blanco sobre el naranja `#F26522`: los botones usan `bg-brand-button`.
- **Tipografía Helvetica/Arial** en toda la interfaz. No se carga ninguna fuente externa ni CDN.
- **Colores solo por variables `--brand-*`**: ninguna vista lleva un hex. `tests/Feature/Design/AssetsTest.php` falla si una vista Blade trae un color de marca o una fuente externa.

**Tokens.** Viven en `resources/css/app.css`: las variables de marca en `:root[data-brand="segurex"]` y las neutras (`--ui-*`: fondo, superficie, texto, texto suave, bordes, foco, info, éxito, aviso y peligro), todas AA y con su contraste anotado. `@theme inline` las vuelve utilidades de Tailwind: `bg-surface`, `text-muted`, `border-line`, `bg-brand-button`, `text-brand-ink`, `bg-brand-head`, `bg-brand-tint`, `bg-danger-bg`… La paleta por defecto de Tailwind está desactivada, así que solo existen estos colores.

**Modo oscuro.** Cada token se escribe una vez con `light-dark(claro, oscuro)`. Por defecto sigue al sistema; el botón «Tema» del encabezado (`resources/js/theme.js`) alterna sistema → claro → oscuro, lo guarda en `localStorage` y lo aplica con `<html data-theme="light|dark">`. Un script en el `<head>` lo aplica antes de pintar, sin parpadeo. Sin JavaScript, el botón no aparece y manda el sistema. Si una vista necesita algo distinto en oscuro, usa la variante `dark:`, que respeta la misma regla.

**Layouts.** Componentes anónimos en `resources/views/components/layouts/`:

| Componente | Para qué |
|---|---|
| `<x-layouts.app title="…">` | Páginas con sesión: encabezado con logo, tema, usuario y «Cerrar sesión» (si existe `core.logout`); menú de `NavRegistry` por grupos, barra inferior en el celular para los ítems `mobile`; mensajes de `session('status')` y `session('error')`. |
| `<x-layouts.guest title="…">` | Ingreso y «sin acceso»: tarjeta centrada bajo la franja gris del logo. |

**Componentes** en `resources/views/components/ui/`: `button` (`primary`, `secondary`, `danger`; con `href` es un enlace), `card`, `page-header`, `alert` (`info`, `success`, `warning`, `danger`), `empty`, `badge`, `logo` y `field` (etiqueta, campo o `select` y error de validación). Ejemplo:

```blade
<x-layouts.app title="Solicitudes">
    <x-ui.page-header title="Solicitudes" description="Lo que piden las apps.">
        <x-slot:actions><x-ui.button href="{{ route('panel.solicitudes.create') }}">Nueva solicitud</x-ui.button></x-slot:actions>
    </x-ui.page-header>

    <x-ui.empty description="Aún no llega ninguna." />
</x-layouts.app>
```

Textos en español, tuteando y en tipo oración; zonas táctiles de 44 px; foco visible; sin desplazamiento horizontal a 360 px.

## 11. Cabeceras de seguridad

La Content-Security-Policy sale de la app: `App\Modules\Core\Http\Middleware\ContentSecurityPolicy`, middleware global que `CoreServiceProvider` agrega, así que también la llevan las redirecciones, los errores y la API. Usa un nonce nuevo en cada petición y no permite `'unsafe-eval'`. Todo `<script>` en línea lleva `nonce="{{ Vite::cspNonce() }}"`; `tests/Modules/Core/Feature/Security/ContentSecurityPolicyTest.php` falla si una vista trae uno sin él. Con el servidor de Vite corriendo (`npm run dev`) no hay política; con `npm run build`, la local es igual a la de producción. Lo demás está en `public/.htaccess`: la redirección a https, HSTS, `nosniff`, `X-Frame-Options`, `Referrer-Policy` y `Permissions-Policy`. `php artisan serve` ignora ese archivo, así que local sigue en http.

**Log.** Un error de base de datos queda en el log sin valores: `bootstrap/app.php` registra `database.query_failed` con la conexión, el SQLSTATE, el código del motor y el SQL con `?`, nunca el mensaje ni los datos. Por defecto el log rota cada día, guarda 14 días (`LOG_DAILY_DAYS`) y solo anota desde `warning`.

## 12. Despliegue

La app vive en cPanel de GoDaddy y se publica con `deploy/deploy.sh`, que corre **en el servidor**: `cd ~/<carpeta-app> && bash deploy/deploy.sh`. Pone el sitio en mantenimiento, hace `git pull --ff-only`, `composer install --no-dev --optimize-autoloader`, `migrate --force` y `optimize`, y un `trap` lo vuelve a subir aunque un paso falle: primero `artisan up`, después la línea del log. Si se cae la conexión SSH del cliente, el despliegue sigue hasta el final: ignora SIGPIPE y SIGHUP, y toda su salida pasa por `tee -p`, que deja de escribir al cliente pero sigue copiándola en `storage/logs/deploy.log` (cada corrida empieza con `=== deploy <fecha>, pid <pid>`; solo trae nombres de claves, nunca valores; si pasa de 5 MB, antes de escribir se queda con sus últimos 2 MB). Ahí se lee una corrida que nadie vio terminar. Cada `tee` lee una tubería con nombre (`mkfifo`) en una carpeta privada de `storage/logs` que se borra apenas stdout y stderr quedan abiertos en ellas; nunca una sustitución de proceso, que necesita `/dev/fd` y el bash del servidor no pudo abrir (corrida 47192054169). Si no hay `tee -p` o las tuberías no se pueden crear o abrir, no hay copia y el despliegue sigue como antes. En el servidor no se edita código: todo entra por Git.

- **Document Root:** en cPanel › Domains apunta a `<carpeta-app>/public`, relativo al home y nunca a la raíz del proyecto.
- **`.env`:** solo existe en el servidor, con `chmod 600`. Nunca se sube ni se copia al chat.
- **Cron:** `schedule:run` cada minuto. Corre `core:latido`, `sap:vencer`, la limpieza de nonces y la producción programada. La línea la pone el despliegue cuando su llave puede leer el crontab; en esta cuenta no puede, y la línea se agregó a mano el 2026-12-01: ver «Cron del programador» más abajo.
- **Migraciones:** un solo `migrate` llena las cuatro bases porque cada migración declara su conexión (§4). Las bases se crean antes en cPanel.
- **Usuario MySQL de las migraciones:** crea las vistas `v_*`, así que queda como su `DEFINER`. Nunca se borra: si se borra, las vistas dejan de funcionar para las apps.
- **Assets:** el servidor no tiene Node. `public/build` se compila en tu equipo y se sube al repo (§7).

### Despliegue automático (piloto)

GitHub Actions entra al servidor por SSH con una llave propia que solo puede correr `deploy/despachar.sh`. En `~/.ssh/authorized_keys` del servidor esa llave ocupa una sola línea:

```text
restrict,command="bash ~/bases-sap/deploy/despachar.sh" ssh-ed25519 AAAA… bases-sap-deploy
```

`restrict` quita la terminal y todo reenvío; `command=` hace que sshd ignore lo que pida el cliente y corra el despachador, que recibe el pedido en `$SSH_ORIGINAL_COMMAND`. Es la única entrada de esa llave y acepta solo estas órdenes:

| Orden | Hace |
|---|---|
| `ping` | Responde `ok`. |
| `pendientes` | `migrate:status --pending`. |
| `puede-desplegar` | `sap:puede-desplegar`, con su mismo código de salida. |
| `previsualizar <sha>` | Lista y cuenta las migraciones que `<sha>` agrega frente a HEAD (sin detección de renombres: una migración renombrada a otra fecha cuenta como nueva, porque Laravel la corre de nuevo). Nunca migra. Además revisa el `deploy/env-cambios` de `<sha>` con el `deploy/aplicar-env.sh` de HEAD (nunca con código de `<sha>`) y escribe en stderr qué claves cambiarían, solo los nombres; si una línea es mala, sale con 65. |
| `desplegar <sha>` | Toma un candado, verifica que `<sha>` esté en `origin/main` y avance HEAD sin fusión, consulta `puede-desplegar`, corre `deploy/deploy.sh` con `DEPLOY_REF=<sha>` y `DEPLOY_CONFIRM=later` y comprueba que HEAD quedó en `<sha>`. Al terminar, `deploy.sh` escribe `storage/app/deploy/deployed`, pero no `commit`: el robot sigue en la versión anterior hasta `confirmar`. |
| `confirmar <sha>` | Con el candado, exige que HEAD y `deployed` sean `<sha>`, escribe `storage/app/deploy/commit` (archivo temporal y `mv`) e imprime `confirmed: <sha>`. Desde ahí el robot se actualiza a esa versión (`POST /api/robot/v1/version` lee `commit`). |
| `estado [desde]` | HEAD, si está en mantenimiento y los errores del log de hoy o, con `desde` (`AAAAMMDDHHMMSS`, hora de Bogotá), los de ese momento en adelante: cuántos y, de los últimos 5, solo la hora, el nivel y la clase de la excepción (o `(sin clase)`). Nunca el mensaje, que puede traer datos de SAP y termina en el log de Actions. |
| `estado-cron` | Solo lectura. Imprime `cron: ok` o `cron: falta` (si la línea marcada de esta app está en el crontab) y `latido: <segundos>` o `latido: sin latido` (edad de `storage/app/scheduler-heartbeat`). Si `crontab -l` falla por algo distinto de «no crontab», o no hay `crontab`, agrega una tercera línea `cron-error: <motivo>` (ver «Cron del programador»). Nunca imprime el crontab. Sale con 0 si el latido tiene menos de 120 s, aunque diga `cron: falta` o traiga `cron-error:`: el latido lo escribe `schedule:run`, así que prueba que el cron corre. Sale con 66 si no hay latido o tiene 120 s o más. |
| `revertir <sha>` | Vuelve a la versión anterior. Solo si `<sha>` es el de `storage/app/deploy/previous` (lo escribe `deploy.sh` justo antes de mover HEAD), HEAD es el de `storage/app/deploy/deployed` (el despliegue terminó) y la versión actual no agrega migraciones (sin detección de renombres: una renombrada a otra fecha cuenta como agregada); si agrega, sale con 65 y «revert by hand». Una migración editada o borrada no lo impide: si ya corrió, no vuelve a correr y el esquema queda igual, así que volver al código anterior es seguro. Con el mismo candado, corre `deploy.sh` con `DEPLOY_MODE=revert` (`git reset --hard` en vez de avanzar, y borra `previous` para que un segundo `revertir` no pueda volver a la versión mala), comprueba HEAD, deja `deployed` y `commit` en `<sha>` e imprime `reverted: <sha>`. El robot, que no se había actualizado, se queda donde estaba. |

Cualquier otra cosa (vacío, argumentos de más, mayúsculas, caracteres de shell o un `desde` que no sea de 14 dígitos) sale con 64 sin correr nada; el pedido nunca se evalúa. Los demás códigos: 65 commit rechazado (también un `revertir` que no cumple sus condiciones, con el motivo, o un `env-cambios` malo), 66 `estado-cron` todavía no prueba que el programador corre (no hay latido fresco), 70 HEAD no quedó en `<sha>`, 71 el despliegue terminó pero no se pudo asegurar la línea de cron (`revertir` sigue funcionando; un crontab que esta llave no puede leer no es 71, solo un aviso), 75 intenta más tarde (candado tomado o `puede-desplegar` dijo que no). Nunca muestra el `.env`; solo `aplicar-env.sh` lo lee, para comparar, y no imprime valores. `tests/Feature/Deploy/DispatcherTest.php` prueba cada orden y cada rechazo con repos de prueba y stubs.

**El candado.** `desplegar`, `confirmar`, `revertir` y `set-secret.sh` toman el mismo: la carpeta `storage/despachar.lock`, creada con `mkdir` (atómico: solo una corrida la obtiene), con el pid de su dueño en `storage/despachar.lock/pid`. Con esta llave nadie puede borrarlo a mano, así que una corrida toma un candado abandonado: si tiene pid, cuando ese proceso ya no corre (`kill -0`) o cuando el archivo `pid` tiene más de 2 horas aunque el pid responda (ningún despliegue ni `set-secret.sh` tarda tanto, y los workers de lsphp y los cron de la cuenta pueden reusar el pid de un dueño muerto); la edad se mide en el archivo `pid`, no en la carpeta, que cambia con la marca de toma. Si no tiene pid legible (lo dejó el código anterior o una corrida que murió entre el `mkdir` y escribir su pid), solo cuando tiene más de 30 minutos. De dos corridas que encuentran el mismo candado abandonado, solo sigue la que crea `storage/despachar.lock/takeover`: comprueba que el dueño no cambió, escribe su pid y quita la marca; la otra sale con 75. Una marca de más de 5 minutos la dejó una corrida que murió a mitad: la corrida que la encuentra la borra (lo dice en stderr) y sale con 75, y la siguiente puede tomar el candado. Al terminar, cada corrida borra el candado solo si su pid sigue en él (primero el archivo, luego la carpeta). No se usa `flock`: no está comprobado que exista bajo CageFS ni en el Git Bash de las pruebas.

**Solo despliegan commits de `origin/main`.** GrupoRyR es una cuenta GitHub Free, así que la llave es un secreto del repositorio y un workflow de cualquier rama podría usarla. Por eso decide el servidor: rechaza todo `<sha>` que no esté ya en `origin/main`. `desplegar` solo avanza y `revertir` solo vuelve a la versión inmediatamente anterior. Para cualquier otra vuelta atrás, haz `git revert` en `main` y despliega ese commit nuevo. El workflow solo corre desde `main`, pero alguien con permiso de escritura podría despachar una copia editada desde otra rama: es un riesgo aceptado, y lo acota el despachador, que solo ofrece su lista cerrada de órdenes.

**Fusionar en `main` despliega.** `.github/workflows/deploy.yml` corre con cada push a `main`, salvo los que solo tocan `docs/`, `odd/` o archivos `.md`. Corre de a uno (nunca cancela un despliegue a medias) y nunca reintenta uno que falló. Lee la URL de la app de la variable `BASES_SAP_APP_URL` y falla si está vacía. En orden:

1. `composer audit --locked --no-dev`: si sale con error, no toca el servidor.
2. `puede-desplegar`: si dice que no, pregunta otra vez cada 5 minutos, hasta 45. Si no hay hueco, falla con «no hubo hueco para desplegar».
3. `previsualizar <sha>`: las migraciones van al resumen del job.
4. `desplegar <sha>`.
5. Humo contra `BASES_SAP_APP_URL`: `/up` responde 200 (hasta 6 intentos, cada 10 s), `/` responde 302 y hasta 5 assets de `public/build/manifest.json` responden 200.
6. `estado-cron`, cada 15 s y hasta 150 s, hasta que salga con 0: el latido tiene menos de 120 s. Si dice `cron: falta` y no trae `cron-error:`, manda `desplegar <sha>` una vez más, que sobre un commit ya desplegado solo asegura la línea (lo necesita el primer despliegue de este paso, que corre el despachador de la versión anterior). Con `cron-error:` no lo reenvía: si la llave no puede leer el crontab, reenviar no ayuda. Imprime en el log lo que responde ese `desplegar`, también su stderr. Si al final el latido está fresco pero dice `cron: falta` o trae `cron-error:`, pasa con un `::warning::` y el resumen dice, por ejemplo, `ok, sin línea marcada (Invalid argument)`. El resultado va a la fila «Programador (cron y latido)» del resumen, con las líneas `cron-error:` y, si el reenvío falla, la línea `cron: no se …` que explica por qué.
7. `estado <inicio>`: falla si hay errores en el log desde que empezó el despliegue.
8. `confirmar <sha>`, solo si pasaron el despliegue, el humo, `estado-cron` y `estado`: recién ahí el robot sigue la versión nueva. El robot nunca retrocede, así que nunca debe ver una versión que todavía se puede revertir. El resumen trae una fila «Confirmado».

**Cuándo revierte solo.** Si falla el humo, `estado-cron` o `estado`, o `desplegar` sale con 71 (terminó, pero no pudo asegurar la línea de cron), y `previsualizar` contó `migrations: 0`, corre `revertir <anterior>` y vuelve a probar `/up`. Con migraciones no revierte: falla con «hay migraciones: revisa a mano». Una migración renombrada a otra fecha cuenta como agregada; una editada o borrada no, y esa versión sí se revierte. Si falla `desplegar` tampoco revierte, porque `revertir` rechaza un despliegue que no terminó. En todos los casos el resumen del job dice qué paso falló y cómo volver atrás, sin secretos ni texto del log.

**Desplegar a mano.** En Actions › Deploy › Run workflow, elige `main` y, si quieres, pega un `sha` de 40 caracteres; vacío, despliega la punta de `main`. Sirve para terminar un despliegue que falló una vez arreglado, para reintentar tras «no hubo hueco» o para confirmar uno que quedó sin confirmar (`desplegar` responde «already deployed» y el job repite las pruebas). Si el coordinador despliega a mano por el despachador, corre `confirmar <sha>` después de su propia prueba de humo; sin eso, el robot no se actualiza. `bash deploy/deploy.sh` corrido a mano en el servidor escribe `deployed` y `commit` a la vez, como siempre.

La comparación con SAP no es parte del job: después de cada despliegue confirmado, el robot se actualiza a ese commit y compara VENTAS con SAP por su cuenta (`robot/LEEME.md`).

**Tus pasos únicos (fase 0):**

1. En tu PC, en Git Bash, crea la llave sin frase de paso, porque la usa GitHub y no tú: `ssh-keygen -t ed25519 -N "" -C "bases-sap-deploy" -f ~/.ssh/bases-sap-deploy_ed25519`.
2. En el servidor, agrega a `~/.ssh/authorized_keys` la línea de arriba: `restrict,command="bash ~/bases-sap/deploy/despachar.sh"`, un espacio y el contenido de `bases-sap-deploy_ed25519.pub`. Si la carpeta de la app no es `~/bases-sap`, cambia la ruta.
3. En GitHub › Settings › Secrets and variables › Actions, guarda la llave privada (`bases-sap-deploy_ed25519`) como el secreto `BASES_SAP_DEPLOY_KEY`.
4. En la pestaña Variables de esa misma pantalla, crea `BASES_SAP_DEPLOY_HOST` (`<host>`), `BASES_SAP_DEPLOY_USER` (`<usuario-cpanel>`) y `BASES_SAP_KNOWN_HOSTS` (la salida de `ssh-keyscan -t ed25519 <host>`, comparada antes con la huella que muestra cPanel).
5. En la pestaña Actions, corre una vez «Deploy ping» (`deploy-ping.yml`). Debe terminar en verde con `ok`. Si el runner no llega al puerto 22, el piloto cambia a un cron en el servidor que trae los cambios.
6. Para el despliegue automático, crea también la variable `BASES_SAP_APP_URL` con la URL pública de la app (`https://…`, sin `/` al final). No es secreta.

### Cron del programador

La cuenta de cPanel tiene un solo crontab, compartido con Gestor de Cartera, Panel, Agente RYR y Firmas. Tocarlo mal detiene las tareas de las otras apps, así que el despliegue solo toca la línea de esta app (orden del centro `20261201-centro-001`, reglas en `investigaciones/20261201-cron-automatico.md` del centro de oficinas):

- **La línea:** `* * * * * cd <carpeta-app> && /opt/alt/php83/usr/bin/php artisan schedule:run >> /dev/null 2>&1 # oficina:bases-sap`. La marca final dice de quién es. El despachador la arma con la carpeta real de la app.
- **Quién la escribe:** `desplegar`, después de que `deploy.sh` terminó (y también sobre un commit ya desplegado), corre `deploy/asegurar-cron.sh bases-sap <carpeta-app> "<línea sin marca>"`. Si falla, `desplegar` sale con 71 y el workflow revierte. La excepción es la salida 69 (no pudo leer el crontab y no cambió nada): `desplegar` imprime en stderr `cron: aviso: no se pudo leer el crontab con esta llave (<motivo>); la línea no se aseguró` y sigue.
- **En esta cuenta la línea es de mejor esfuerzo:** a través de la llave restringida (comando forzado, `restrict` sin terminal, CageFS), `/usr/bin/crontab -l` falla con `Invalid argument` (despliegue 46718307070, que se revirtió por eso). Así que la llave no puede asegurar la línea, y la prueba de que el programador corre es el latido, no la línea marcada. La línea que corre `schedule:run` en la carpeta de la app cada minuto se agregó a mano el 2026-12-01, sin marca; `asegurar-cron.sh` la adoptará si algún día la llave puede leer el crontab.
- **Qué hace `asegurar-cron.sh`:** solo agrega o reemplaza la línea con su marca; nunca borra ni edita otra línea (`MAILTO=`, `SHELL=`, líneas vacías, comentarios y las de las otras apps quedan idénticas y en su orden). Si encuentra la línea vieja sin marca (`schedule:run` con `cd <carpeta-app> `, sin comentar), la reemplaza en su lugar en vez de duplicarla: dos líneas correrían el programador dos veces. Si la línea ya está igual, imprime `cron: ya estaba` y no escribe nada. Nunca imprime el crontab.
- **Respaldo:** antes de cualquier cambio guarda el crontab completo en `~/respaldos/crontab/AAAA-MM-DD_HHMMSS_bases-sap.txt` (carpeta 700, archivo 600) y conserva los últimos 30 de esta oficina; nunca borra los de otra.
- **Verificación:** después de escribir, lee el crontab de nuevo. Si alguna línea ajena cambió o se movió, o la suya no está exactamente una vez, restaura el respaldo con `crontab <respaldo>` y falla (salida 1, y `desplegar` sale con 71). Si `crontab -l` falla por algo distinto de «no crontab», no escribe nada ni hace respaldo y sale con 69.
- **Qué `crontab` usa:** la llave del despliegue corre sin terminal y quizá con un entorno mínimo (CageFS), así que un `PATH` sin `crontab` es la causa más probable de que `crontab -l` falle ahí y no en tu sesión. Por eso `asegurar-cron.sh` y `estado-cron` agregan `/usr/local/bin:/usr/bin:/bin` al `PATH` si le falta `/usr/bin`, buscan `crontab` con `command -v` y, si no está, prueban `/usr/bin/crontab`, `/bin/crontab` y `/usr/local/bin/crontab`. `asegurar-cron.sh` dice cuál usó (`cron: usando <ruta>`, en stderr). Si no hay ninguno, falla con `cron: no se encontró crontab (PATH=<PATH>)`.
- **Por qué falló:** si `crontab -l` o la escritura fallan, el mensaje termina con el motivo entre paréntesis, por ejemplo `cron: no se pudo leer el crontab, no se cambió nada (crontab: permission denied)`. El motivo es solo la primera línea del stderr de `crontab`, sin caracteres de control y con 200 caracteres como máximo; nunca la salida de `crontab -l`, que es la tabla. `estado-cron` da el mismo motivo en su línea `cron-error:`.
- **Candado:** `flock -w 120` sobre `~/respaldos/crontab/.lock`; si el servidor no tiene `flock`, un candado `mkdir` en `~/respaldos/crontab/.lock.d` con la misma espera (uno de más de 10 minutos se da por abandonado).
- **Latido:** Core programa `core:latido` cada minuto; escribe la hora Unix en `storage/app/scheduler-heartbeat` (archivo temporal y `rename`). `estado-cron` lee su edad y el workflow espera hasta 150 s a que tenga menos de 120 s: así prueba que el cron de verdad corre `schedule:run`. Un latido fresco basta, aunque falte la línea marcada o no se pueda leer el crontab.
- **Volver atrás a mano:** `crontab ~/respaldos/crontab/<respaldo>.txt` con tu propia sesión SSH. La llave del despliegue no puede: no abre terminal.

`tests/Feature/Deploy/CronTest.php` prueba el script con un `crontab` falso y un HOME temporal, con el crontab real de la cuenta (rutas inventadas). Para probar la búsqueda sin tocar nunca un `crontab` real, las pruebas cambian el nombre que busca (`CRONTAB_NAME`) y la lista de rutas fijas (`CRONTAB_FALLBACKS`); en el servidor nunca se ponen.

### Cambios del `.env`

Nadie abre el `.env` del servidor con `nano`. Los valores que no son secretos viajan en un PR y los aplica el despliegue; los secretos los pones tú en el servidor sin que se vean.

**Un valor que no es secreto.** En tu PR, agrega a `deploy/env-cambios` una línea con el nombre de la clave, un signo igual y el valor (los comentarios van con `#`). Al fusionar, `deploy.sh` corre `deploy/aplicar-env.sh` después de `composer install` y antes de `migrate` y `optimize`, así que `optimize` ya guarda la configuración nueva. Las reglas:

- La clave tiene que estar en `deploy/env-permitidas`. Para sumar una, el mismo PR (u otro antes) agrega su nombre a esa lista. Un nombre con `KEY`, `SECRET`, `PASS` o `TOKEN`, o que empiece con `DB_` o `MAIL_`, se rechaza aunque esté en la lista, y `tests/Feature/Deploy/EnvChangesTest.php` falla si alguien lo agrega.
- El valor solo lleva letras, números, espacios y `_ . , : / @ + -`: nada de comillas, `$`, `` ` ``, `#` ni `\`. Si tiene espacios, va entre comillas dobles en el `.env`.
- Una línea mala (clave fuera de la lista, valor con otro carácter, clave repetida) detiene todo sin tocar el `.env`, y el mensaje dice solo el número de línea y la clave. `previsualizar <sha>` hace la misma revisión antes del despliegue, con el `aplicar-env.sh` que ya corre en el servidor, así que el workflow se detiene sin entrar en mantenimiento.
- `deploy.sh` vuelve a revisar el `env-cambios` y el `env-permitidas` de la versión nueva antes de mover HEAD, con el `aplicar-env.sh` de esa versión (o el del servidor si ella no trae uno). Si los rechaza, sale con error sin avanzar HEAD, sin escribir `previous` y sin tocar el `.env`: el sitio vuelve a subir con el código de siempre.
- Reemplaza la línea de la clave o la agrega al final; el resto del `.env` queda igual, byte a byte. Escribe en un archivo temporal junto al `.env` y lo mueve encima, con el mismo modo del `.env`.
- Un valor sin comillas seguido de un espacio y un comentario con `#` cuenta solo como el valor: la línea queda tal cual y no se guarda `env.previous`. Un valor entre comillas con comentario se reescribe, como antes.
- Antes de cambiar algo guarda el `.env` anterior en `storage/app/deploy/env.previous` (modo 600). `revertir` lo vuelve a poner justo después de `git reset --hard`, antes de `composer install`, y lo borra; así, si `composer` falla, el código viejo ya tiene su `.env` viejo. Una versión que no cambia nada del `.env` borra el `env.previous` viejo, para que revertirla no traiga un `.env` más antiguo.
- Solo imprime el nombre de cada clave seguido de «cambia» o «igual», nunca un valor. Correrlo dos veces no cambia nada la segunda.

`deploy/env-cambios` puede quedar con sus líneas después del despliegue: la siguiente vez dicen `igual`. Para volver a un valor anterior, cámbialo en otro PR.

**Un secreto.** Lo pones tú, en tu propia sesión SSH; el despachador no tiene esa orden y la rechaza:

1. `ssh cartera-cpanel`
2. `cd ~/bases-sap && bash deploy/set-secret.sh NOMBRE`
3. Escribe el valor dos veces. No se ve en pantalla. Si los dos no coinciden, si está vacío o si `NOMBRE` está en `deploy/env-permitidas`, no escribe nada.

`set-secret.sh` toma el mismo candado que el despachador, con las mismas reglas (`storage/despachar.lock` con su pid; ver «El candado») antes de pedirte el valor y lo suelta al terminar, así que nunca escribe el `.env` en medio de un despliegue. Si hay un despliegue en curso, sale con 75 y te pide intentar de nuevo en unos minutos. Justo antes de cada escritura vuelve a comprobar que el candado sigue a su nombre (si tardas más de 2 horas en escribir el valor, otra corrida puede tomarlo); si no, no escribe nada más y sale con 75. Usa el mismo escritor que `aplicar-env.sh`, escribe también en `storage/app/deploy/env.previous` si existe (así un `revertir` no borra el secreto), corre `php artisan config:cache` (con `PHP=/ruta/php` si el despliegue usa otro binario) e imprime solo `NOMBRE: cambia` o `NOMBRE: igual`.
