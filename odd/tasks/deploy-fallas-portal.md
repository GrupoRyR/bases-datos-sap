# Deploy script flaws found in Portal RYR's review

## Objective

Fix three verified flaws in the deploy scripts (internal order `20261202-bases-sap-027`, approved by the user): a dropped SSH client must not leave the site in maintenance or stop a deploy halfway, `revertir` must never go back over a migration the release added, under a new name too, and the deploy lock must never be taken over while its owner still runs.

## Scope and constraints

- Edit surfaces: `deploy/deploy.sh`, `deploy/despachar.sh`, `deploy/set-secret.sh`, `tests/Feature/Deploy/DispatcherTest.php`, `tests/Feature/Deploy/EnvChangesTest.php`, the deploy paragraphs of `docs/arquitectura.md` §12 and this file.
- No server, SAP or real database is touched; tests run the real scripts against temp git repos with stub `php` and `composer`.
- No `flock`: its availability under CageFS and in Git for Windows' bash is not verified. The lock stays a `mkdir` folder.
- The dispatcher's stdout contract (`previous:`, `deployed:`, `migrations: N`) does not change.
- Tests pass on Linux (CI) and on Windows with Git for Windows' bash, whose pids are its own (PHP's `getmypid()` is never alive there).

## Checklist

- [x] T1 `deploy.sh`: ignore SIGPIPE and SIGHUP, send all output through `tee -p` into `storage/logs/deploy.log`, run `artisan up` before any logging on the way out, and make `log` unable to abort. Route: inline.
- [x] T2 `despachar.sh`: `added_migrations` with `--no-renames` (a renamed migration counts as added in `previsualizar`), and `revertir` refuses (65, «revert by hand») only on added migrations, renamed ones included; an edited or deleted migration does not block it. Route: inline.
- [x] T3 `despachar.sh` and `set-secret.sh`: the lock records its owner's pid; stale only when that pid is not running; no-pid locks stale after 30 minutes; race-safe takeover through a `takeover` mark; release only a lock this run owns. Route: inline.
- [x] T4 `deploy.sh`: the output copy goes through named pipes (`mkfifo`) instead of process substitution, with the same fallback (no copy, the deploy goes on) and no pipe left behind. Route: delegated writer (order 029, 2026-12-04).
- [x] T5 `set-secret.sh`: right before each `write_env`, check that the lock's pid file still names this run; otherwise exit 75 and write nothing more. Route: delegated writer (order 029, 2026-12-04).

## Acceptance criteria

- T1: with the client's pipe closed after `artisan down` (or stdout closed), `deploy.sh` still exits 0, runs `migrate`, `optimize` and finally `artisan up`, and `storage/logs/deploy.log` holds the run's output.
- T2: `revertir` exits 65 when the release renamed a migration to a new timestamp, and reverts a release that only edited or deleted one; `previsualizar` lists and counts a migration renamed to a new timestamp.
- T4: no `exec` line in `deploy/*.sh` uses a process substitution; a deploy keeps its copy in `storage/logs/deploy.log` with no `deploy.log.pipes.*` folder left; when `mkfifo` fails or stdout cannot open its pipe, the deploy exits 0 with a "no copy" line and never hangs.
- T5: when another run takes the lock over while `set-secret.sh` waits for the value, it exits 75, leaves `.env` as it was, runs no `config:cache` and leaves the other run's lock in place.
- T3: a lock whose owner runs is never taken over, whatever its age (75); a dead owner's lock is taken over and released at the end; a no-pid lock is respected for 30 minutes and taken over after; a run that finds another run's takeover mark exits 75; a run releases the lock only while its pid file still names it; `set-secret.sh` follows the same rules.

## Checks

- `php artisan test tests/Feature/Deploy` (RED before each fix, GREEN after; `composer test -- <path>` passes the path to `config:clear` and fails)
- `composer test`
- `composer lint`
- `bash -n` on each of `deploy/deploy.sh`, `deploy/despachar.sh` and `deploy/set-secret.sh`

## Progress

- 2026-12-03: branch `fix/deploy-fallas-portal` from `origin/main` (`6b69222`).
- T3: RED with the old scripts (5 of 16 lock tests failed: a dead owner's lock refused with 75, a live owner's 3-hour-old lock taken over, no pid recorded), GREEN after (17 of 17). No `starttime` check: on Git for Windows' bash it changes across `exec`, so it could make a live owner look dead; a dead owner's pid reused by a later process only blocks deploys (75) until someone removes the lock over a full SSH session.
- T3 committed as `3b502cd`. Full `tests/Feature/Deploy` on this machine: 190 of 202 passed, 2 skipped; the 10 failures are the `estado-cron` heartbeat-age assertions (±1 s) and one `asegurar-cron.sh` 60 s timeout, all timing on an overloaded machine (other sessions running composer) in tests this change does not touch.
- T2: RED with the old dispatcher (renamed migration not listed by `previsualizar`; `revertir` allowed over a changed or deleted migration, the renamed case timed out under load), GREEN after (18 of 18 migration and revert tests). The workflow still decides its automatic revert from `previsualizar`'s added count; ~~a release that only edited or deleted a migration now gets 65 from `revertir` instead of a revert~~ (superseded by the T2 correction below).
- T2 committed as `5eae12d`.
- T1: RED with the old `deploy.sh` (reader gone after `artisan down`: killed by SIGPIPE, exit 141, no `artisan up`; stdout closed: exit 1 at the first log line; no `storage/logs/deploy.log`), GREEN after (9 of 9 `deploy.sh` tests). A real SIGPIPE is reproduced in the harness (`deploy.sh | sed -n '/artisan down/q'`), on Git for Windows' bash too. Before tee starts, a closed stdout or stderr is pointed at `/dev/null` (Git for Windows' tee refuses to start on a closed descriptor), and without `tee -p` the script keeps its old output and makes no copy.
- T1 committed as `5be3b35`. Full `composer test`: 1320 passed, 4 skipped; `composer lint` green; PR #127 opened, CI green.
- T2 correction (coordinator, 2026-12-03): `revertir` refuses only on added migrations again, through `added_migrations` (which keeps `--no-renames`). Refusing on edited or deleted ones made the workflow's automatic revert (sent when `previsualizar` counted 0 added) fail and leave a broken release up; an edited migration that already ran does not change the schema, so reverting the code is safe. `changed_migrations` removed. Tests: renamed gives 65, edited and deleted are reverted. Committed as `aa6f673`.
- Code review fixes (coordinator, 2026-12-03), in `despachar.sh` and `set-secret.sh` alike: a takeover mark older than 5 minutes (left by a killed run) is removed by the run that finds it, which exits 75, so the next run can go on; a lock whose `pid` file is older than 2 hours is stale even when `kill -0` answers (pid reuse by lsphp workers or cron jobs), measured on the pid file, not the folder; the 30-minute rule for locks without a pid stays. This supersedes "whatever its age" for live owners in T3. `deploy.sh` cuts `storage/logs/deploy.log` to its last 2 MB once it passes 5 MB (best effort), and its `DEPLOY_MODE=revert` note says "added no migrations".
- Hotfix (2026-12-03, branch `fix/deploy-output-copy` from `origin/main` `ad32314`): production deploy run 47192054169 failed before `artisan down` with `deploy/deploy.sh: line 165: /dev/fd/62: No such file or directory` on `exec 2> >(tee …) > >(tee …)`; set -e ended it with exit 1 and the server was left untouched. Likely an older bash on the server mishandling two process substitutions in one `exec` (not confirmed). `keep_output_copy` now opens one substitution per `exec` (stdout, then stderr) after `output_copy_works` tries the same two steps in a subshell; if the probe fails it logs "Cannot copy the output to storage/logs/deploy.log on this shell: no copy" and the deploy goes on without a copy. `DEPLOY_TEST_BREAK_PROBE` (tests only) makes the probe fail. A static test rejects any `exec` line in `deploy/*.sh` with more than one process substitution. The server's own `deploy/deploy.sh` must be updated once by hand: the dispatcher runs the server's copy before fast-forwarding.
- T4 (order 029, 2026-12-04, branch `fix/deploy-log-fifo` from `origin/main` `f192ad5`): after PR #129 the production deploy (run 47327282500) logged "Cannot copy the output to storage/logs/deploy.log on this shell: no copy", so the probe's single process substitution failed there too: the server's bash cannot use /dev/fd (most likely CageFS; not confirmed). `keep_output_copy` now runs each tee in the background on a named pipe (`mkfifo`) in a private `storage/logs/deploy.log.pipes.XXXXXX` folder and points stdout and stderr at them with `exec`; the folder is removed once both ends are open, and on any failure. A failed `mkfifo`, header write or `exec` logs a "no copy" line and the deploy goes on; tees still waiting on a pipe are killed so none holds the client's pipe. `output_copy_works` and `DEPLOY_TEST_BREAK_PROBE` are gone; `DEPLOY_TEST_BREAK_PIPES` (tests only) makes stdout's `exec` fail while both tees wait. The static test now rejects any `exec` line with a process substitution. RED with the old `deploy.sh` (3 of 5: both fallback cases and the static test), GREEN after (8 of 8 focused tests). Committed as `4f78cef`.
- T5 (same branch): `set-secret.sh` checks right before each `write_env` that `storage/despachar.lock/pid` still names its pid, else exits 75 (the busy message before `.env`; before `env.previous`, a message that says `.env` already has it). RED with the old script (exit 0 after another run took the lock over while it waited for the value), GREEN after.
