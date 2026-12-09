# Feature: MAESTROS tipo_documento

## Objective

Add the business partner's document type (`OCRD.U_HBT_TipDoc`, the Colombian localization UDF, NVARCHAR(50), present in SGX and SDC) to MAESTROS `clientes` and `proveedores` as `tipo_documento`, next to the number already sent as `nit` (`OCRD.LicTradNum`). Internal order `20261203-sgx-gastos-007`: SGX Gastos will need type + number of employees (vendors with CardCode prefix `EM`). The employees-only view in a separate database is a later PR, out of scope here.

## Scope and constraints

- Pattern: `contacto_principal` / `telefono_2` (migration `2026_11_02_000014`, commits `dedfe8d` and `32c7655`).
- Contract change (§4.2 transition exception, §5.2 columns): minor and backward compatible. The server accepts batches with or without `tipo_documento` and stores `null` while the robot does not send it. Deploy order: server first, robot after.
- `v_clientes` and `v_proveedores` get the column last, after `contacto_principal`; the migration is reversible.
- `tipo_documento` and `nit` are personal data of natural persons: no new consumer, no value logged anywhere.
- No SAP, HANA, VPN or real database; tests use fakes. No `.env`.

## Tasks

| ID | Task | Route | Status |
|---|---|---|---|
| T1 | App: omittable `tipo_documento` (text, 50) on partners, migration `2026_11_02_000021` adding the nullable column and recreating the views with it last, contract §4.2/§5.2, `docs/guia-apps.md`, tests | inline | done |
| T2 | Robot: select `T0."U_HBT_TipDoc"` last in `clientes.sql` and `proveedores.sql`, schema column, CSV, tests | inline | done |

## Acceptance

- A batch with `tipo_documento` stores it and `v_clientes` / `v_proveedores` expose it as their last column.
- A batch without it (old robot) is accepted (201) and stores `null`.
- Migration down() restores the previous tables and views; up() brings them back.
- Robot queries list `U_HBT_TipDoc` explicitly, aliased `tipo_documento`, last; the MAESTROS CSV header ends with it.
- `composer test`, `composer lint` and the full robot pytest suite pass.

## Progress

Branch `feat/maestros-tipo-documento` from `origin/main` (`756bf7a`).

### T1 (done)

- Commit `2dc65ec` feat(sap): add tipo_documento to clientes and proveedores.
- RED: `php artisan test` on PartTest, BatchRowsTest, CloseRunTest and DatasetSchemaTest: 7 failed, 5 errors (column missing, migration file missing). GREEN: 216 passed, 1 skipped.
- `composer lint`: pint passed, phpstan 0 errors.

### T2 (done)

- Commit `32d3bc6` feat(robot): send tipo_documento in clientes and proveedores.
- RED: `pytest tests/test_esquema.py tests/test_queries.py tests/test_envio.py`: 5 failed. GREEN: all passed. Full robot suite: exit 0.
- The queries live in `robot/queries/maestros/`, not `robot/sql/`.

### Full checks

- `composer test`: 1337 tests, 1324 passed, 4 skipped, 9 failed, all in `tests/Feature/Deploy/DispatcherTest.php` (`estado-cron` heartbeat age off by a few seconds on this slow machine; one of them fails the same way on `origin/main`). Not touched by this feature.
- `composer lint`: passed.
- Robot `pytest` (full): exit 0.
