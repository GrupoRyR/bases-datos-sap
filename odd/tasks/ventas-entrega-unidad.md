# VENTAS: entrega, unidad_medida and a wider complemento run

Order `20261209-bases-sap-043` (Panel request `20261209-panel-003`). Branch `feat/sap-ventas-entrega-unidad`.

## Objective

Add `entrega` and `unidad_medida` to VENTAS and let the `complemento` run (contract §10.5) also fill `ciudad_envio`, `familia_gsp`, `entrega` and `unidad_medida` on the months loaded before the robot sent them.

## Constraints

- Server deploys first: the old nightly header (without the new columns) and the old six-column `complemento` header keep passing.
- A `complemento` batch header may bring any of the four optional columns; each one it brings is written on close (`null` included), one it leaves out is not touched. `kilos` and `codigo_envio` stay required.
- Nothing else in §10.5 changes: range, count, `sobran`/`faltan`, no insert or delete, `sincronizado_en` and `corrida_id` untouched.

## Tasks

| ID | Task | Route | Status |
|---|---|---|---|
| T1 | `entrega` (50) and `unidad_medida` (100) at the end of the part and `v_ventas`; migration `2026_11_02_000023`; rollback tests for every `v_ventas` migration; contract §4.2 and §10; guide | inline | done |
| T2 | Wider `complemento`: optional columns in its header, `robot_batches.omitted` (migration `2026_11_02_000024`) keeps what each batch left out, close writes per batch only what it brought; contract §10.5; guide; module README | inline | done |

## Acceptance

- `composer lint` passes; `php artisan test tests/Modules/Sap` passes; CI «Tests (PHP 8.3, MySQL 8)» green.

## Progress

- T1: tests first (9 failing), then green. Commit cd93c10.
- T2: tests first (2 failing), then green.
