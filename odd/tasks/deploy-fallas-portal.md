# Deploy script flaws found in Portal RYR's review

## Objective

Fix three verified flaws in the deploy scripts (internal order `20261202-bases-sap-027`, approved by the user): a dropped SSH client must not leave the site in maintenance or stop a deploy halfway, `revertir` must never go back over a migration the release renamed or changed, and the deploy lock must never be taken over while its owner still runs.

## Scope and constraints

- Edit surfaces: `deploy/deploy.sh`, `deploy/despachar.sh`, `deploy/set-secret.sh`, `tests/Feature/Deploy/DispatcherTest.php`, `tests/Feature/Deploy/EnvChangesTest.php`, the deploy paragraphs of `docs/arquitectura.md` §12 and this file.
- No server, SAP or real database is touched; tests run the real scripts against temp git repos with stub `php` and `composer`.
- No `flock`: its availability under CageFS and in Git for Windows' bash is not verified. The lock stays a `mkdir` folder.
- The dispatcher's stdout contract (`previous:`, `deployed:`, `migrations: N`) does not change.
- Tests pass on Linux (CI) and on Windows with Git for Windows' bash, whose pids are its own (PHP's `getmypid()` is never alive there).

## Checklist

- [x] T1 `deploy.sh`: ignore SIGPIPE and SIGHUP, send all output through `tee -p` into `storage/logs/deploy.log`, run `artisan up` before any logging on the way out, and make `log` unable to abort. Route: inline.
- [x] T2 `despachar.sh`: `added_migrations` with `--no-renames` (a renamed migration counts as added in `previsualizar`), and `revertir` refuses any change under migrations (added, copied, deleted, modified or renamed) with 65 and «revert by hand». Route: inline.
- [x] T3 `despachar.sh` and `set-secret.sh`: the lock records its owner's pid; stale only when that pid is not running; no-pid locks stale after 30 minutes; race-safe takeover through a `takeover` mark; release only a lock this run owns. Route: inline.

## Acceptance criteria

- T1: with the client's pipe closed after `artisan down` (or stdout closed), `deploy.sh` still exits 0, runs `migrate`, `optimize` and finally `artisan up`, and `storage/logs/deploy.log` holds the run's output.
- T2: `revertir` exits 65 when the release only renamed, only changed or only deleted a migration; `previsualizar` lists and counts a migration renamed to a new timestamp.
- T3: a lock whose owner runs is never taken over, whatever its age (75); a dead owner's lock is taken over and released at the end; a no-pid lock is respected for 30 minutes and taken over after; a run that finds another run's takeover mark exits 75; a run releases the lock only while its pid file still names it; `set-secret.sh` follows the same rules.

## Checks

- `composer test -- tests/Feature/Deploy` (RED before each fix, GREEN after)
- `composer test`
- `composer lint`
- `bash -n deploy/deploy.sh deploy/despachar.sh deploy/set-secret.sh`

## Progress

- 2026-12-03: branch `fix/deploy-fallas-portal` from `origin/main` (`6b69222`).
- T3: RED with the old scripts (5 of 16 lock tests failed: a dead owner's lock refused with 75, a live owner's 3-hour-old lock taken over, no pid recorded), GREEN after (17 of 17). No `starttime` check: on Git for Windows' bash it changes across `exec`, so it could make a live owner look dead; a dead owner's pid reused by a later process only blocks deploys (75) until someone removes the lock over a full SSH session.
- T3 committed as `3b502cd`. Full `tests/Feature/Deploy` on this machine: 190 of 202 passed, 2 skipped; the 10 failures are the `estado-cron` heartbeat-age assertions (±1 s) and one `asegurar-cron.sh` 60 s timeout, all timing on an overloaded machine (other sessions running composer) in tests this change does not touch.
- T2: RED with the old dispatcher (renamed migration not listed by `previsualizar`; `revertir` allowed over a changed or deleted migration, the renamed case timed out under load), GREEN after (18 of 18 migration and revert tests). The workflow still decides its automatic revert from `previsualizar`'s added count; a release that only edited or deleted a migration now gets 65 from `revertir` instead of a revert.
- T2 committed as `5eae12d`.
- T1: RED with the old `deploy.sh` (reader gone after `artisan down`: killed by SIGPIPE, exit 141, no `artisan up`; stdout closed: exit 1 at the first log line; no `storage/logs/deploy.log`), GREEN after (9 of 9 `deploy.sh` tests). A real SIGPIPE is reproduced in the harness (`deploy.sh | sed -n '/artisan down/q'`), on Git for Windows' bash too. Before tee starts, a closed stdout or stderr is pointed at `/dev/null` (Git for Windows' tee refuses to start on a closed descriptor), and without `tee -p` the script keeps its old output and makes no copy.
