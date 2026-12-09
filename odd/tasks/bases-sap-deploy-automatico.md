# Automatic deploy (pilot)

## Objective

Merging a PR into `main` deploys the server, with QA before and after, and no command typed or output pasted by the user (ticket `20261125-centro-001`, accepted 2026-11-27). After each deploy, the robot updates itself and runs the complements it needs, and a read-only comparison against SAP closes the deploy.

## Problem and why

Today the coordinator deploys by SSH with the user's own key (alias `cartera-cpanel`). That key is a full shell on a cPanel account that hosts several apps and their `.env` files. The pilot replaces it with a forced-command key that GitHub Actions uses, and replaces the SAP report the user downloads by hand with a robot comparison mode.

## Scope and constraints

- Base zone (`deploy/`, `.github/`, `tests/Deploy/`, `docs/arquitectura.md` §12): approved by the user when they accepted the pilot.
- `app/Modules/Sap/**`: Datos y API. `robot/**`: Robot.
- Any change to `docs/contrato-robot.md` needed the user's yes before its PR merged. Since 2026-11-30 the coordinator approves contract changes alone and tells the user in one line (#113).
- Only the user creates and installs keys, stores the GitHub secret, sets secrets on the server and authorizes the first runner test (`ping`) and the first real deploy through the workflow.
- No agent reads a `.env`, a key or a secret; no agent runs anything remote.
- GrupoRyR is a personal account (GitHub Free): the deploy key is a repository secret, so the server must refuse to deploy any commit that is not already on `origin/main`.

## Design

- Forced command: `restrict,command="bash ~/bases-sap/deploy/despachar.sh"` in `authorized_keys`. The dispatcher reads `$SSH_ORIGINAL_COMMAND` and accepts only:
  - `ping`, which answers `ok`;
  - `pendientes`;
  - `previsualizar`;
  - `puede-desplegar`;
  - `desplegar <sha>`;
  - `estado [desde]`;
  - `revertir <sha>` (added in T4);
  - `confirmar <sha>` (added in the review of #103): the robot follows a release only once the workflow's checks passed.
- `desplegar <sha>`:
  - takes a lock;
  - runs `git fetch`;
  - checks that `<sha>` is on `origin/main` and is a fast-forward of HEAD;
  - checks `puede-desplegar`;
  - runs `deploy/deploy.sh`;
  - checks that HEAD equals `<sha>`;
  - never prints the `.env`.
- `puede-desplegar` (artisan command in Sap, read-only) refuses to deploy:
  - within `slot_margin_minutes` of a blocked slot;
  - in the nightly window 01:45 to 02:15;
  - while any robot run is open.

  The robot retries a 5xx only 3 times in 14 s (`robot/etl/api.py`), so a deploy in the middle of a run would fail that run.
- `deploy.yml`, on push to `main`:
  1. `composer audit --locked --no-dev`;
  2. `puede-desplegar`;
  3. `previsualizar`, with its SQL going to the job summary;
  4. `desplegar ${{ github.sha }}`;
  5. `/up` with retries, plus a smoke check (`/` answers 302, `public/build` manifest assets answer 200);
  6. `estado`;
  7. the job summary.

  It never retries; a failure says which step failed and how to revert.
- Rollback: the deploy is in place (`git pull`). With no migration in the release, the dispatcher can return to the previous commit. With migrations, it only reports and stops (decision pending, see T7).
- `.env` without `nano`: `deploy/env-cambios` (non-secret `KEY=value`) is applied with an allowlist versioned in the repo; `set-secret <KEY>` on the server reads the value without echo, and only the user runs it.
- After the deploy (robot side, design to agree with Robot and Datos y API): the robot checks the server's deployed commit, runs `git pull --ff-only` outside slots and runs, then runs the complements that commit declares. `--comparar` is a read-only mode that compares SAP counts and totals per company and month with the same aggregates from the API.

## Tasks

- [x] T1 `sap:puede-desplegar` artisan command (slots, nightly window, open runs), with tests. Route: Datos y API session. PR #96, merged at `579dd79`. Follow-ups (same timezone in both windows, reject an empty window, document that the guard cannot see the robot's extraction phase) go in a later PR.
- [x] T2 Phase 0: `deploy/despachar.sh` (all orders; `desplegar` guarded), `tests/Deploy` tests with stubs, `.github/workflows/deploy-ping.yml` (`workflow_dispatch`, `ping` only), docs §12 with the user's one-time steps. Route: delegated writer.
- [x] T3 User: create the key, install the forced-command line, store the `BASES_SAP_DEPLOY_KEY` secret and the `known_hosts` variable, then authorize one `ping` run. If the runner cannot reach port 22, switch to the server-pull cron design (research §2.3 b'). Done 2026-11-30: `deploy-ping` run 46445551854 answered `ok`.
- [x] T4 `deploy.yml` (Phase 1) on push to `main`. Route: delegated writer, after T1 to T3. It carries two review items from #98. First, `estado` must count only the errors since the deploy, not the whole day. Second, only the timestamp and exception class of each error line may reach the Actions log, never the message, because it can hold SAP data. Done in `17f02a7` (`estado [desde]`, `revertir <sha>`, `previous` and `DEPLOY_MODE=revert` in `deploy.sh`) and `fa2c11a` (`deploy.yml`, docs §12). The coordinator sets the `BASES_SAP_APP_URL` variable before the first run.
- [x] T5 `deploy/env-cambios`, the allowlist and `set-secret`. Route: delegated writer. Done in `de5b5f6` (`deploy/aplicar-env.sh`, `deploy/env-permitidas`, `deploy/env-cambios` with no active line, `deploy.sh` applies it before `migrate` and restores `env.previous` on revert, `previsualizar` checks it) and `6633d34` (`deploy/set-secret.sh`, run only by the user).
- [x] T6 Robot self-update and post-deploy complements; deployed-version endpoint. Route: Robot and Datos y API. The user approved the contract change on 2026-11-27 («Ambas piezas»). `deploy.sh` writes the deployed commit to `storage/app/deploy/commit` (git-ignored); `POST /api/robot/v1/version` reads it. Done in #99 and #100.
- [x] T7 Robot `--comparar` read-only mode and its aggregates endpoint, as the last step of each deploy and complement. Route: Robot and Datos y API, approved 2026-11-27. The `/totales` shape is fixed by the coordinator: groups by month (VENTAS), `actual` (CARTERA) or part (MAESTROS), with `filas`, `sumas` and `nulos`. Counts must match exactly; sums must match after rounding. Done in #99 and #100.
- [x] T8 Five deploys in a row with no user commands (success criterion). Done 2026-11-30: #97 `7812d44`, #106 `b9d8119`, #110 `d7854fa`, #111 `44f55a3` (one migration) and #114 `f6c9433`.

## Acceptance

- `composer lint` and `composer test` green, the robot tests green, and the dispatcher tests cover every order and every refusal.
- The `ping` run from a GitHub runner answers `ok`.
- Five deploys in a row through the workflow, with no command or output from the user.

## Progress

- 2026-11-27: the ticket was accepted, and the coordinator made the first deploy by hand (`6a9323c`). The answers to the ticket questions are in the ticket's history.
- 2026-11-27: T2 done in `d982bf8` (dispatcher, `DEPLOY_REF` in `deploy.sh`, `tests/Feature/Deploy/DispatcherTest.php`) and `63d63b5` (`deploy-ping.yml`, docs §12). Dispatcher tests RED (35 failed, script missing) then GREEN (35 passed, 145 assertions); `composer lint` green; `composer test` 948 passed, 2 skipped, on Windows. shellcheck is not installed locally.

- 2026-11-27: coordinator review of T2 added two things. A lock older than 30 minutes is taken over, because nobody can remove it with a forced-command key: test RED (exit 75), then GREEN. `deploy.sh` now records the deployed commit. Dispatcher tests: 36 passed. `composer lint` green.
- 2026-11-27: the `/code-review` of #98 found one important issue. A retry after a half-failed deploy said `already deployed`, because HEAD moves before migrate. It is fixed by also requiring `storage/app/deploy/commit` to equal the sha (test RED, then GREEN). `estado` now uses the Bogota date. Dispatcher tests: 37 passed.
- 2026-11-30: T3 done by the user; the `deploy-ping` run 46445551854 reached port 22 and answered `ok`. T6 and T7 landed in #99 and #100.
- 2026-11-30: T4 in `17f02a7` and `fa2c11a`. Dispatcher tests RED (54 tests: 44 passed, 9 failed, 1 error, all the new `estado [desde]`, `revertir` and `deploy.sh` behaviors), then GREEN (54 passed, 233 assertions). `composer lint` green; `composer test` 1091 passed, 2 skipped, on Windows. `deploy.yml` parses with PyYAML and every `run` block passes `bash -n`. The awk filter of `estado` also passes under `gawk --posix`. shellcheck is not installed locally. The workflow has not run yet: its first run is the merge of this PR.
- Caveat for the first automatic deploy: the server still has the old `despachar.sh` and `deploy.sh`. The old `deploy.sh` writes `commit` (the robot follows at once) but neither `previous` nor `deployed`. So if a check fails, `revertir` refuses and the job asks for a hand revert. If every check passes, `confirmar` refuses (no `deployed`) and the summary says «desplegado pero sin confirmar». A rerun of Actions › Deploy with the same sha then runs the new `deploy.sh`, which writes `deployed`, and confirms. From the second deploy on, both work.
- 2026-11-30: review of #103, three findings (branch merged with main at `171acc8`, plus the coordinator's `4e1feca` with `--abandoned=report`).
  - The robot updated about 1 minute after `deploy.sh` wrote `commit`, before the checks ended, and a revert left it on the bad release. Now `deploy.sh` always writes `storage/app/deploy/deployed` (the finished-deploy marker the dispatcher checks), and writes `commit` only when `DEPLOY_CONFIRM` is not `later`. `desplegar` passes `later`. The new `confirmar <sha>` writes `commit` atomically once HEAD and `deployed` equal `<sha>`. `revertir` writes `deployed` and `commit` with the reverted sha. `deploy.yml` runs `confirmar` only when deploy, smoke and `estado` passed, and adds a «Confirmado» row.
  - A revert deletes `previous`, so a second `revertir` cannot roll forward.
  - The first step of `deploy.yml` stops unless `github.ref` is `refs/heads/main`.
  - Dispatcher tests RED (61 tests: 49 passed, 12 failed), then GREEN (61 passed, 284 assertions). `composer lint` green; `composer test` 1098 passed, 2 skipped, on Windows. `deploy.yml` parses with PyYAML, and every `run` block passes `bash -n`.
- 2026-11-30: #103 merged (88d22f6). Its first automatic run (46454947923) stopped at `composer audit` before touching the server: 14 advisories in laravel/framework, phpseclib/phpseclib and symfony/http-foundation, http-kernel, mailer and routing. They were already in production.
- 2026-11-30: with the user's yes, #104 updated those packages (40 lock updates, same majors; audit clean, 1098 tests passed). Its automatic run (46458125848) deployed 874c9a8 and passed smoke with 0 errors. As expected, `confirmar` failed, because the server's old `deploy.sh` did not write `deployed`. The coordinator reran the workflow with the same sha (46458372292): all green and confirmed. The robot updated itself, and VENTAS matched SAP. T8: this deploy counts as partial, because it needed one manual rerun.
- 2026-11-30: §13.1 of `docs/contrato-robot.md` now says `commit` is written only for a confirmed release (user's yes, 2026-11-30).
- 2026-11-30: T5 in `de5b5f6` and `6633d34`.
  - `deploy/aplicar-env.sh` validates every `env-cambios` line before reading `.env` (key format, allowlist, safe value charset, no duplicates). It also refuses names with KEY, SECRET, PASS or TOKEN, or starting with `DB_` or `MAIL_`, even when listed. It replaces or appends only those keys, writes atomically with the `.env` mode, saves `storage/app/deploy/env.previous` (600) only when something changes, and prints only `KEY: cambia` / `KEY: igual`.
  - `deploy.sh` runs it after `composer install` and before `migrate` and `optimize`. On `DEPLOY_MODE=revert` it restores `env.previous` instead and deletes it. A move to a new release drops a stale `env.previous`, so reverting a release that changed nothing leaves `.env` alone.
  - `previsualizar <sha>` checks `<sha>`'s `env-cambios` with HEAD's applier (never code from `<sha>`) and lists the keys on stderr, so the workflow's migration summary is unchanged; an invalid file exits 65 before the deploy.
  - `deploy/set-secret.sh` also writes into `env.previous` when it exists, so a revert keeps the secret; values round-trip through `Dotenv::parse`. The dispatcher refuses `set-secret`.
  - Deploy tests RED (131 tests: 60 passed, 62 failed, 9 errors), then GREEN (131 passed). Mode assertions run only off Windows (NTFS has no Unix modes). shellcheck is not installed locally.
  - First deploy of this PR: the server's old `deploy.sh` runs (bash keeps reading the file it opened), and `env-cambios` has no active line, so nothing in `.env` changes. From the next deploy on, the applier runs.
- 2026-11-30: follow-up to #106 with the four review findings, branch `fix/deploy-env-robustez`.
  - `1ee5957`: `deploy.sh` runs `aplicar-env.sh --previsualizar` on the target's `env-cambios` and `env-permitidas` before writing `previous` and moving HEAD, with the target's own applier (temp file, umask 077, removed on exit), else the server's, else no check; a refusal exits with HEAD, release files and `.env` untouched. A revert restores `env.previous` right after `git reset --hard`, before `composer install`.
  - `cb22a22`: `set-secret.sh` takes `storage/despachar.lock` (mkdir, stale after 30 minutes) before asking for the value and holds it for the writes and `config:cache`; while a deploy holds it, it exits 75.
  - `cdabe3c`: `same_value` reads `KEY=value # note` (unquoted) as `value`, so the line stays byte for byte and no `env.previous` is written; quoted values keep the old rule.
  - Deploy tests RED (140 tests: 132 passed, 8 failed, all new assertions), then GREEN (140 passed, 727 assertions). `composer lint` green; `composer test` 1177 passed, 2 skipped, on Windows. `bash -n` passes on the three scripts; shellcheck is not installed locally.

- 2026-11-30: #106 (T5) and #110 (its four review fixes) merged and deployed unattended.
- 2026-11-30: T8 done. Five deploys in a row ran through `deploy.yml` with no command or output from the user: #97 `7812d44`, #106 `b9d8119`, #110 `d7854fa`, #111 `44f55a3` (migration `2026_11_02_000020`) and #114 `f6c9433`. Each has its deploy record in the offices hub (`despliegues/`). After `f6c9433` the robot updated itself and the manual `--comparar --conjunto VENTAS` matched SAP for SGX and SDC.

## Next step

None: the pilot is closed and ticket `20261125-centro-001` is done. Deploys stay automatic on every merge into `main`.
