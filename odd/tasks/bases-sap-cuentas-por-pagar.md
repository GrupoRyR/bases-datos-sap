# CUENTAS_POR_PAGAR dataset

## Objective

Bring accounts payable (what each company owes its suppliers) of both companies, SGX and SDC, into the central store, so the payables app can move off CxPWeb-ETL. Contract §14, approved by the user on 2026-11-30 («si y verificalo contra sap»).

## Scope and constraints

- Contract: `docs/contrato-robot.md` §14 (plus §1, §7.1, §9 and §13.2). Any later change needs the user's yes.
- Datos y API: `app/Modules/Sap/**`, `tests/Modules/Sap/**`, migrations `2026_11_02_*` on the `cartera` connection.
- Robot: `robot/**`. The query starts from CxPWeb's `etl/queries/cxp.sql`, account-agnostic, with accounts and excluded entries per company from config (like CARTERA's `sql_cuentas()`).
- Never join `OCRB` or bring bank accounts or transfer fields. No real data in tests or in the repo.
- CxPWeb-ETL keeps running until the payables app reads from here.

## Design

- Parts `cuentas_por_pagar` (open balance < 0) and `saldos_favor` (open balance > 0), same 37 columns (CxPWeb names plus `trans_id`). Key `trans_id` + `no_plazo`.
- Mode `todo`, full replacement per part and company on close. `cuentas_por_pagar` never empty. `fecha_corte` column and a daily photo of `cuentas_por_pagar` on the 02:00 run.
- Default accounts: SGX 22050505, 22100505; SDC 22050550, 22100505. SGX excludes `TransId` 143851.
- Totals per part and account (`cxp-<cuenta>`, `sf-<cuenta>`) for `--comparar`.

## Tasks

- [ ] C1 Contract §14 and plan row. Route: coordinator (docs).
- [x] C2 Server: tables, views `v_cuentas_por_pagar` and `v_saldos_favor`, photo, close rules, requests, totals. Route: delegated writer (Datos y API zone). Commits `403becb` (feat(sap): add the CUENTAS_POR_PAGAR dataset) and the next one (feat(sap): add CUENTAS_POR_PAGAR totals and comparisons), on `feat/sap-cuentas-por-pagar` after merging `docs/contrato-cxp-aclaraciones` (§4.1 `fecha_corte`). Evidence: tests written first and RED (unknown enum cases, 422 on start, 8 totals/comparison failures), then GREEN: `php artisan test tests/Modules/Sap` 726 passed and 1 MySQL-only skip; `composer lint` passed. `composer test`: everything else green, but `tests/Modules/Panel/Unit/LabelsTest.php` fails until the Panel zone labels the new dataset and parts.
- [x] C3 Robot: query for both companies, config of accounts and exclusions, CSV folder, nightly run, requests, `--comparar`. Route: Robot. Server first (deploy C2 before the robot sends the dataset). Built on branch `feat/robot-cuentas-por-pagar` (PR against `main`, not merged); robot tests green. The nightly run and the default comparisons skip the dataset until `BASES_SAP_CUENTAS_POR_PAGAR=true` in `robot/.env`; turn it on once C2 is deployed. Requests, `--comparar --conjunto CUENTAS_POR_PAGAR` and `--diagnostico` work with the switch off.
- [ ] C4 Verify against SAP: `--comparar --conjunto CUENTAS_POR_PAGAR` matches for both companies; SGX equals CxPWeb at the same hour; SDC checked against the SAP report «Antigüedad de saldos de proveedores» by the user. Route: coordinator and user.

## Acceptance

- `composer lint`, `composer test` and the robot tests green; CI green.
- C4 done with no unexplained difference.

## Progress

- 2026-11-30: design approved by the user. CxPWeb-ETL mapped: SGX only today; SDC's national payables account is 22050550 (checked in Cerebro's `CONTABILIDAD\SDC\OACT`).
- 2026-11-30: C2 server side done. Runs require `fecha_corte` like CARTERA (`Dataset::hasCutOff()`); only `saldos_favor` may close empty (`Part::mayArriveEmpty()`); the daily photo lives in `cuentas_por_pagar_fotos` (view `v_cuentas_por_pagar_fotos`); totals list every `cxp-<cuenta>` group by account ascending, then every `sf-<cuenta>` group. Pending outside the zone: Panel labels for `CUENTAS_POR_PAGAR`, `cuentas_por_pagar` and `saldos_favor` (the full suite needs them), and the `docs/guia-apps.md` entries of the two views.
- 2026-11-30: C3 built (Robot). The two queries are CxPWeb's, checked by git blob in `robot/tests/test_queries.py`, with the accounts and excluded entries applied outside per company. The robot sends `fecha_corte` for CUENTAS_POR_PAGAR as for CARTERA (§14.3; §4.1 after `docs/contrato-cxp-aclaraciones`).
- 2026-11-30: the robot switch `BASES_SAP_CUENTAS_POR_PAGAR` is now on by default (missing or empty variable), so no one edits `robot\.env`; `false` (0, no...) still turns it off. User decision: everything automatic once the server side (#111) was deployed. Branch `feat/robot-cxp-encendido`.
