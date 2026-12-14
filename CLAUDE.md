# Bases de datos SAP — rules for agents

Central store of SAP Business One master data for the Grupo RYR apps (Segurex SGX and Soluciones y Derivados SDC): Laravel 13, PHP 8.3, MySQL on GoDaddy and Microsoft Entra ID, fed by a Python robot that runs on the TI PC.

## Read first

- `docs/plan-bases-sap.md`: scope, decisions, schedules, folder layout and sessions. It is the source of truth.
- `docs/arquitectura.md`: owners of each folder, module anatomy and provider hooks, the cross-module rule, databases and connections, tests, CI and the protections of `main`. Its rules are as binding as this file.
- `docs/contrato-robot.md`: the robot contract (signature, runs, batches, datasets and update requests). It is shared by two parallel sessions: never change it without the coordinator's review. The coordinator approves contract changes alone and tells the user in one line (user decision, 2026-11-30).

## Hard rules

- Write only inside the zone your session owns (plan §9 and the table below). If you need anything else, stop and ask the coordinator; the coordinator asks the user only when the decision is the user's.
- Never connect to SAP, the Sophos VPN, GoDaddy or any real database, and never send real email. Tests use fakes.
- One exception, for the coordinator session only (user decision, 2026-11-25): it may run the robot's read-only modes against SAP on the TI PC, today `run_robot.py --catalogo` and `--diagnostico`, plus any later mode the robot documents as read-only (for example, reading the text of a saved query in `OUQR`).
  - The robot raises the VPN and uses its own `.env`. The coordinator never reads the `.env` or any credential, and never connects to HANA with its own scripts or ad-hoc queries.
  - Only outside the blocked slots and away from the 02:00 run. The robot's lock and slot checks are never bypassed, so never with `--forzar`.
  - Nothing is written to SAP. The password columns of `OUSR` and the ID number, salary and bank fields of `OHEM` stay excluded, and no catalog or diagnostic mode ever reads a bank account number from `OCRB`.
  - Each run is reported to the user with its outcome. Extracted data stays in `BASES_SAP_CSV_DIR`, never in the repo or in chat.
- Never read or edit any `.env`. Propose `.env.example` lines; the user copies them in.
- Never commit data extracted from SAP. CSV output lives outside the repo, in `BASES_SAP_CSV_DIR`.
- Never select password columns from `OUSR`, nor ID number, salary or bank fields from `OHEM`. List columns one by one; never `SELECT *` on SAP tables.
- Business partner bank accounts (`OCRB`) are never read, with one narrow exception (user decision, 2026-12-11): the TESORERIA dataset's single accounts query (contract §15).
  - The same query may read the partner's default account (`OCRD.DflAccount`) only to flag the default account in memory.
  - The robot encrypts each account number in memory before anything is written or sent. The number is never written to CSV, logs or state files, and TESORERIA writes no CSV at all.
  - Employee accounts are not in SAP; the `OHEM` bank, ID number and salary fields stay forbidden.
  - Every other dataset, `CUENTAS_POR_PAGAR` included, still never reads `OCRB`.
- Archive-only categories (plan §5) are written to CSV and never sent to the API or MySQL.
- The app never deletes master rows; rows missing from a full run are marked inactive.
- No secrets in the repository.
- Push your branch and open a PR against `main`. Never push to `main`, force push or use `--no-verify`.
- An agent never merges: it opens its PR against `main` and tells the coordinator the number and branch.
- Only the coordinator merges into `main` (user decision, 2026-11-26), with `gh pr merge <number> --merge --delete-branch`, after the PR was reviewed with the `code-review` skill, synced with `main`, and has passing local checks, green CI and no secrets in the diff. It reports each merge to the user in one line. Every deploy still needs the user's yes.
- Remote work (SSH, deploy, cPanel) only with the user's explicit authorization for that destination and operation.

## Module zones

| Session | Zone | Migration prefix |
|---|---|---|
| Cimientos | Skeleton, CI, protections, this file, `docs/arquitectura.md`, `docs/contrato-robot.md`, `app/Modules/Core/**`, `tests/Modules/Core/**` | `2026_11_01_` |
| Datos y API | `app/Modules/Sap/**`, `tests/Modules/Sap/**` | `2026_11_02_` |
| Robot | `robot/**` and its tests | — |
| Panel | `app/Modules/Panel/**`, `tests/Modules/Panel/**` | `2026_11_03_` |

Everything outside these zones (`bootstrap/`, `config/`, `routes/`, `app/Providers/`, `app/Support/`, `tests/TestCase.php`, `tests/Architecture/`, `composer.json`, lockfiles, `phpunit.xml`, `phpstan.neon`, `.github/`, `.githooks/`, `.claude/`) belongs to the base: ask the coordinator, who gets the user's yes before anyone touches it.

## Provider hooks

- A module registers everything through its final `<Module>ServiceProvider`, which extends `App\Support\Modules\ModuleServiceProvider`: `registerModule()`, `bootModule()`, `schedule(Schedule)`, `navigation(NavRegistry)`, `webPrefix()` and `apiPrefix()`.
- The base already loads the module's config, migrations, views, translations and `routes/web.php` / `routes/api.php`.
- Never edit `bootstrap/providers.php`, `routes/*.php` or `routes/console.php` for a module.

## Cross-module rule

- A module uses another module only through that module's `App\Modules\<Other>\Contracts` namespace.
- Core uses no other module. Sap may use Core contracts. Panel may use Core and Sap contracts.
- `App\Support` uses no module except `App\Modules\Core\Contracts`. No `dd`, `dump`, `ray`, `var_dump` or `die` in `App`.
- `tests/Architecture/ModulesTest.php` enforces all of this. If you need a contract from another module, ask the coordinator, who asks its owner.

## Migrations and connections

- Each module's migrations start with its reserved prefix (`config/modules.php`), e.g. `2026_11_02_000001_create_…`.
- MAESTROS tables live on the `maestros` connection, CARTERA and CUENTAS_POR_PAGAR tables on `cartera`, VENTAS, PEDIDOS and PRODUCCION tables on `ventas`, and TESORERIA tables on `tesoreria`; everything else on `app`. A migration or model on a dataset connection declares `protected $connection = 'maestros';` (or `'cartera'`, `'ventas'` or `'tesoreria'`).
- Consumer apps read stable `v_*` views with a read-only MySQL user, never the tables.

## Protections of `main`

GitHub does not enforce rules on this private repository, so `main` is protected locally:

- `.claude/settings.json` denies pushes to `main`, force pushes, `--no-verify`, changing `core.hooksPath` and merges through `gh api`, and asks the user before any `gh pr merge`.
- `.githooks/pre-push` rejects any push to `main`. The user enables it once per clone with `git config core.hooksPath .githooks`.
- Never try to work around them. If one blocks you, stop and tell the coordinator.

## Conventions

- UI text: Spanish, informal "tú", sentence case. Code, identifiers and comments: English.
- Commits: Conventional Commits, one work unit per commit, tests and docs with the code, no co-author or AI attribution lines.
- PRs: about 400 changed lines; use chained PRs for larger work.
- Tests first when a runnable test with a clear expected result exists. Module tests go in `tests/Modules/<Module>/{Unit,Feature}`.

## Commands

- `composer format`: format with Pint.
- `composer lint`: Pint check and Larastan (level 6).
- `composer test`: Pest suite (SQLite in memory locally, MySQL 8 in CI).

## Skills

Load the ones that apply before working: `work-unit-commits`, `chained-pr`, `frontend-marca-sgx-sydc`, `robot-sap-hana`, `cpanel-deploy`.
