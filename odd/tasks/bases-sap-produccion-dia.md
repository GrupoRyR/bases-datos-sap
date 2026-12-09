# Feature: Bases SAP daytime PRODUCCION

## Objective

Panel ticket 20261130-panel-003 (accepted by the user on 2026-11-30): SGX production is keyed into SAP during the day, but PRODUCCION only loads in the 02:00 nightly run, so the Panel's «Producción del día anterior» card is a day late. The server places a PRODUCCION update request for SGX at 10:00 and 18:00 (Bogota) every day, and the robot serves it in its per-minute check (contract §7.3, §12), with no robot change and no new Windows task.

## Scope and constraints

- Zone: `app/Modules/Sap/**`, `tests/Modules/Sap/**`, this file. `docs/contrato-robot.md` is updated by the coordinator.
- Registered through `SapServiceProvider::schedule()`; never `routes/console.php` or `bootstrap/`.
- Times from module config, default `10:00,18:00`, app timezone; empty disables; a bad value is skipped with a warning and never breaks the other tasks.
- Requester «Programado» with an invented `.invalid` address; it is never mailed or notified.
- Dedup through `PlaceRequest` (an identical pending or queued request is joined, not stacked).
- No `.env` reads or edits, no SAP, VPN, GoDaddy or real databases, no real email.

## Tasks

| ID | Task | Branch | Route | Status |
|---|---|---|---|---|
| T1 | Scheduled PRODUCCION SGX requests: config, application service, schedule hook, tests, README | `feat/sap-produccion-programada` | inline (delegated writer of the coordinator) | done |

## Acceptance

- `schedule:run` at 10:00 and 18:00 Bogota places one PRODUCCION SGX request (whole dataset) requested by «Programado».
- A second placement while one is pending or queued joins it; no second request.
- Empty config schedules nothing; a bad entry is skipped and `sap:vencer` stays scheduled.
- No mail or notification goes out when a scheduled request is placed, taken and finished.
- `composer lint`, `php artisan test tests/Modules/Sap` and `composer test` pass.

## Progress

### T1

- Finding: nothing in the app or the robot notifies a requester today (no Mail, Notification or Mailable in `app/`; the robot's `notificar.py` only mails its own failure alerts, and `solicitudes/tomar` never sends requester emails). The guard is a test with `Mail::fake()` and `Notification::fake()` over the whole place, take and close flow.
- Test first: `tests/Modules/Sap/Feature/Requests/ScheduledProduccionTest.php` RED before the code (7 tests, 6 failing: config missing, no events, class missing), then GREEN (7 passed, 39 assertions).
- Config key `sap.requests.scheduled_produccion` (`BASES_SAP_PRODUCCION_PROGRAMADA`, default `10:00,18:00`); proposed `.env.example` line for the user: `BASES_SAP_PRODUCCION_PROGRAMADA=10:00,18:00`.
- Checks: `composer lint` passed (Pint, Larastan 0 errors); `php artisan test tests/Modules/Sap` 733 passed, 1 skipped.
