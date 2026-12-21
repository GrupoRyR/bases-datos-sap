# Contract bases-compras: SAP master data and purchase orders for Compras

## Objective

Give the Compras y Proveedores app (office `compras`) read-only SAP data from the central store, with no robot of its own: suppliers, chart of accounts, cost centers, units of measure and purchase orders. Request: hub ticket `buzon/bases-sap/20261218-compras-018.md`, accepted by the user on 2026-12-21 («Sí, acéptalo y estúdialo»). Compras is still in its study stage (no code); it needs this before its phase F1.

## Scope and constraints

- Read only. Nothing is written to SAP. No bank accounts (`OCRB`), no employee data, no real data in tests or in the repo.
- Companies: SGX and SDC. The robot already reads both companies for MAESTROS, so SDC adds no work.
- `OACT`, `OPRC` and `OUOM` are archive-only today (plan §5: CSV only, never MySQL). Moving them to MySQL changes the plan and was approved by the user on 2026-12-21 (decision D1).
- Contract changes (`docs/contrato-robot.md`) are reviewed and approved by the coordinator. The hub contract `bases-compras` is published with the user's yes.
- New view columns go at the end, in new migrations. The views are stable for consumers.
- On GoDaddy, MySQL permissions are per database, not per view: a Compras user on `maestros_sap` would also see clients and contacts (personal data, Ley 1581). A per-view `GRANT` exists only on the VPS (decision D2).
- Deploy order: server first, robot second (contract §4).

## Findings (2026-12-21)

- `v_proveedores` already has `codigo`, `nombre`, `nit` (`LicTradNum` as in SAP), `tipo_documento` (`U_HBT_TipDoc`), `correo` (`OCRD.E_Mail` only) and `activo`. `activo` joins `validFor = 'N'` and `frozenFor = 'Y'` into one flag; there is no separate blocked flag. It also carries the `EM…` employee partners and columns Compras does not need (phones, credit limit).
- The default contact's email is not in `proveedores`. `robot/queries/tesoreria/beneficiarios.sql` already applies the rule "`E_Mail`, else the default contact's `E_MailL`" (join `OCPR` on `CardCode` and `Name = CntctPrsn`).
- Archive queries already select the needed columns: `OACT` (`AcctCode`, `AcctName`, `FormatCode`, `Postable`, `Levels`, `FatherNum`, `Frozen`), `OPRC` (`PrcCode`, `PrcName`, `DimCode`, `ValidFrom`, `ValidTo`, `Active`), `OUOM` (`UomEntry`, `UomCode`, `UomName`, `Locked`). They still say "validate with real data".
- Nothing reads `OPOR` today. `PEDIDOS` is customer orders (`ORDR`).
- SAP user fields (catalog `_CATALOGO\SGX\campos_usuario\2026-12-20.csv`, metadata only): `OPOR` has 88 user fields. Segurex's own fields use the `SGX_` prefix (44 in all tables); `HBT_` belongs to the localization add-on. `U_SGX_IdPedidoApp` («ID Pedido App», numeric, size 6) and `U_hbt_NumPedidoInterno` («Pedido Interno», alphanumeric 30) already exist on `OPOR` and on every marketing document.
- No diagnostic counts suppliers by `U_HBT_TipDoc` or checks the `LicTradNum` format.

## Design

The binding text is `docs/contrato-robot.md` 1.2, §16 (plus the §4.1, §4.2, §4.3, §5 and §13.2 edits). Summary:

- Suppliers: `bloqueado` and `correo_contacto` at the end of `proveedores` / `v_proveedores`; slim view `v_proveedores_compras` without `EM…` partners.
- Catalogs (MAESTROS, mode `todo`): `cuentas_contables`, `centros_costo`, `unidades_medida` with views; requested through `catalogos`; totals count active rows; transition exception lets an old robot omit them in the nightly run.
- Purchase orders: dataset `COMPRAS` on the `maestros` connection, part `ordenes_compra`, upsert by `doc_entry`, never deleted; the robot reads `DocDate` or `UpdateDate` since `ventana_desde`; may arrive empty; no totals.
- Access: GoDaddy now with a read-only user on `maestros_sap` (D2); VPS `compras_ro` with per-view `GRANT`.
- Schedule: the 02:00 run plus on-demand requests.

## Decisions

- D1 (user): move `OACT`, `OPRC` and `OUOM` from archive-only to MySQL (plan §5). **Decided 2026-12-21: yes** («Sí, pásalas a MySQL»). Plan §5 records the exception.
- D2 (user): **Decided 2026-12-21: GoDaddy now** («hazlo de una vez en donde está alojado, con eso cuando nos pasemos al vps ya está eso»), after being told the user would see all of `maestros_sap`, including clients and contacts. Per-view `GRANT` on the VPS.
- D3 (user and Compras): purchase-order reference field. Reuse `U_SGX_IdPedidoApp` if it is unused on `OPOR` and 6 digits are enough, or create `U_SGX_<Name>` (alphanumeric). A SAP superuser creates it in Customization Tools › User-Defined Fields; Bases SAP never writes to SAP. Pending.
- D4 (user): app key for Compras' on-demand requests. Pending, not needed before F1.

## Tasks

- [ ] BC-01 Diagnostic `nit_proveedores`: counts only, per company, by `U_HBT_TipDoc` and by `LicTradNum` pattern (ASCII hyphen with one check digit, digits only, non-ASCII dash, letters or prefix, empty or `N/A`), plus usage of `U_SGX_IdPedidoApp` and `U_hbt_NumPedidoInterno` on `OPOR` (filled or empty). Then the coordinator runs `--diagnostico` and answers Compras and the Gestor (P9). Route: Robot (delegated writer). Needs no decision. Built on branch `feat/robot-diagnostico-nit-proveedores` (parts `nit_proveedores` and `opor_campos`); PR pending review.
- [x] BC-02 Contract `docs/contrato-robot.md`: supplier columns (§5), catalog parts, dataset `COMPRAS` (§1, §7.1, new §16). Plan §5 and dataset table after D1. Route: coordinator (docs).
- [x] BC-03 Server: migrations, `Part`/`Dataset`, apply and close rules, views, requests, Panel labels, schema tests. Route: Datos y API (delegated writer), then Panel labels. Merged 2026-12-21: #156 (catalogs), #164 (supplier columns and `v_proveedores_compras`; replaces #157, closed by GitHub when its base branch was deleted), #159 (COMPRAS).
- [ ] BC-04 Robot: supplier columns, three catalog queries (validated with `--catalogo`), `OPOR` query, schema, nightly and request wiring, fakes and tests. Route: Robot (delegated writer). #160 (catalogs and supplier columns) merged 2026-12-21; #161 (COMPRAS and its initial load) in review.
- [ ] BC-05 Hub contract `bases-compras` 0.1.0 (draft → published with the user's yes) and `contract_notice` to Compras. Route: coordinator.
- [ ] BC-06 Access: `compras_ro` and per-view `GRANT` on the VPS when Bases moves. Route: coordinator with Integración, after D2.

## Acceptance

- Each view returns the documented columns for SGX and SDC, verified with fakes and with a read-only comparison against SAP after deploy.
- No bank, employee or password data in any new query or view.
- Compras acknowledges contract `bases-compras` with `ok`.

## Checks

- `composer lint`, `composer test`, robot `pytest`, CI green, and the deploy QA of `.github/workflows/deploy.yml`.

## Progress

- 2026-12-21: ticket 018 accepted; study done; this plan written. Waiting for D1 to D3 from the user. BC-01 can start now.
- 2026-12-21: D1 decided (yes); plan §5 updated. Waiting for D2 and D3.
- 2026-12-21: D2 decided (GoDaddy now). COMPRAS moved to the `maestros` connection. BC-02 done: contract 1.2 §16, §1, §5, §7.1 and plan dataset row (PR #155).
- 2026-12-21: independent review of the contract (8 findings) applied: transition exception for the new MAESTROS parts, §4 rules for COMPRAS, totals, upsert instead of window delete, catalog types, raw emails.
- 2026-12-21: BC-03 written as three chained PRs: #156 catalogs (migration 000025), #157 `bloqueado`, `correo_contacto` and `v_proveedores_compras` (000026), #159 COMPRAS with `ordenes_compra` (000027). Tests first in each; lint and the Sap and Panel suites pass locally. #156 CI on MySQL fixed (JSON key order in two tests); #157 and #159 run CI once retargeted to `main`.
- 2026-12-21: BC-01 built: `--diagnostico` parts `nit_proveedores` (suppliers by `U_HBT_TipDoc` and `LicTradNum` pattern, EM or rest, active or all) and `opor_campos` (`OPOR` field usage, retried with `NULL` for a field missing in one company); counts only, robot `pytest` green. PR pending review; then the coordinator runs `--diagnostico`.
- 2026-12-21: BC-04 written on `feat/robot-compras` in two work units: (A) the three catalogs and the supplier columns, (B) dataset COMPRAS with `--carga-compras` (`ventana_desde` 2026-11-01). PR pending review; the coordinator validates the catalog and `OPOR.UpdateTS` columns with `--catalogo` before the first run.
