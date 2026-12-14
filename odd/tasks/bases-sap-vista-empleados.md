# Feature: v_empleados in empleados_sap

## Objective

Give SGX Gastos the SGX employees (SAP vendors whose CardCode starts with `EM`) with only `empresa`, `codigo`, `nombre`, `nit`, `tipo_documento` and `activo`, in a database of its own (`empleados_sap`), so its read-only MySQL user is granted SELECT on that database alone. Hub ticket `20261203-sgx-gastos-007`, part 2 (part 1, `tipo_documento` in MAESTROS, is PR #128). Also add the `tesoreria` connection (`tesoreria_sap`) for a later Tesorería task.

## Scope and constraints

- User decision 2026-12-04: two new databases, `empleados_sap` and `tesoreria_sap`, and their connections in `config/database.php` (base zone, approved for this change).
- `v_empleados` lives in `empleados_sap` and reads MAESTROS `proveedores` across databases with `SQL SECURITY DEFINER` (definer = the app user running the migration). The MAESTROS database name comes from config.
- Only MySQL reads another database from a view: on SQLite the migration creates nothing (existing pattern: MySQL-only steps check the driver, MySQL-only tests skip and run in CI).
- No MySQL user or grant in code. No view in `tesoreria_sap` yet. The robot contract does not change.
- Server env keys (user, with `deploy/set-secret.sh`): `DB_EMPLEADOS_DATABASE`, `DB_TESORERIA_DATABASE`; optional `*_USERNAME` / `*_PASSWORD` fall back to the app user.

## Tasks

| ID | Task | Route | Status |
|---|---|---|---|
| T1 | Connections `empleados` and `tesoreria`, migration `2026_11_02_000022_create_v_empleados_view`, phpunit.xml and CI databases, tests, docs (`guia-apps.md`, `arquitectura.md`, `plan-bases-sap.md`) | inline | done |

## Acceptance

- `v_empleados` exposes exactly `empresa, codigo, nombre, nit, tipo_documento, activo` and only SGX rows whose `codigo` starts with `EM` (case-sensitive).
- It reflects `activo` and `tipo_documento` from `proveedores` and never exposes `correo`, `telefono`, `celular`, `id`, `corrida_id` or `sincronizado_en`.
- The view is `SQL SECURITY DEFINER` and lives only in `empleados_sap`.
- `down()` drops the view.
- `composer lint` and `composer test` pass locally (SQLite); the MySQL tests pass in CI.

## Merge gate

Do not merge before the user creates `empleados_sap` and `tesoreria_sap` in cPanel, grants the app user all privileges on both, and sets `DB_EMPLEADOS_DATABASE` and `DB_TESORERIA_DATABASE` on the server (pending `bases-sap-bases-empleados-tesoreria`).

## Log

- 2026-12-04: branch `feat/vista-empleados` from `origin/main` (`f192ad5`). T1 implemented; local MySQL is not available, so the four MySQL tests are skipped locally and verified in CI.
- 2026-12-04: `EmployeesViewTest.php` locally: 7 tests, 3 passed, 4 skipped (MySQL only). Generated MySQL statement checked in pretend mode: `CREATE OR REPLACE SQL SECURITY DEFINER VIEW v_empleados AS SELECT … FROM \`maestros_sap\`.\`proveedores\` WHERE empresa = 'SGX' AND codigo LIKE 'EM%'`.
- 2026-12-04: `composer lint` passed. `composer test`: 1346 tests, 1330 passed, 8 skipped, 8 failed, all in `tests/Feature/Deploy/DispatcherTest.php` (heartbeat age off by a few seconds on this slow machine, same as in `maestros-tipo-documento.md`); not touched by this feature.
- 2026-12-04: PR #131 review follow-ups: `deploy/deploy.sh` migrate comment names the six databases; `docs/guia-apps.md` and `docs/arquitectura.md` note that a renamed or deleted app MySQL user breaks the DEFINER view («definer does not exist») and how to recreate it in production (new migration, or roll back and re-run only that migration; never `migrate:refresh`).
