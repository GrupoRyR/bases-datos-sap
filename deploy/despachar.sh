#!/usr/bin/env bash
#
# Forced-command dispatcher for the Bases de datos SAP deploy key. It runs ON THE SERVER and
# is the only entry point of that key: its line in ~/.ssh/authorized_keys looks like
#
#   restrict,command="bash ~/bases-sap/deploy/despachar.sh" ssh-ed25519 AAAA... bases-sap-deploy
#
# so sshd ignores whatever the client asks to run and starts this script instead, with the
# client's request in $SSH_ORIGINAL_COMMAND. Only this closed list of orders is accepted:
#
#   ping                   prints "ok"
#   pendientes             migrations not run yet (artisan migrate:status --pending)
#   puede-desplegar        artisan sap:puede-desplegar, exit code passed through
#   previsualizar <sha>    lists and counts the migrations <sha> adds compared with HEAD (a renamed one
#                          counts as added); never migrates.
#                          Also checks <sha>'s deploy/env-cambios with HEAD's deploy/aplicar-env.sh
#                          and lists on stderr which keys would change, names only; exit 65 if invalid
#   desplegar <sha>        fast-forwards to <sha>, which must already be on origin/main, with deploy/deploy.sh;
#                          the robot does not follow it until `confirmar`
#   confirmar <sha>        after the checks pass: lets the robot follow the finished deploy <sha>
#   estado [desde]       HEAD, maintenance mode and the log's errors of today, or since <desde>
#                          (YYYYMMDDHHMMSS, Bogota time): only timestamp, level and exception class
#   revertir <sha>         back to the previous release <sha>, only when the running one added no
#                          migrations (a renamed one counts as added; an edited or deleted one does
#                          not), with deploy/deploy.sh in DEPLOY_MODE=revert
#   estado-cron            proves the Laravel scheduler runs: prints only "cron: ok|falta" (this app's
#                          marked line is in the shared crontab) and "latido: <seconds>|sin latido"
#                          (age of storage/app/scheduler-heartbeat, written every minute by core:latido).
#                          When `crontab -l` fails with something other than "no crontab", or no
#                          crontab is found, a third line "cron-error: <reason>" (the first line of
#                          crontab's stderr, without control characters, at most 200 characters).
#                          Never prints the crontab. Exit 0 when the heartbeat is < 120 s, even with
#                          "cron: falta" or a "cron-error:" line (only schedule:run writes it); exit 66
#                          when the heartbeat is missing or stale
#
# After deploy.sh finishes, desplegar (also on an "already deployed" commit) runs
# deploy/asegurar-cron.sh, which adds or adopts this app's line in the crontab the cPanel
# account shares with other apps, marked "# oficina:bases-sap", with a backup and a check.
# Its exit 69 (crontab unreadable, nothing changed) only prints "cron: aviso: …" on stderr and
# desplegar goes on: through this restricted key `crontab -l` answers "Invalid argument" on the
# server (deploy run 46718307070), so the line is best effort and the heartbeat is the proof.
#
# sshd may start this with a minimal environment (CageFS, no pty): when PATH lacks /usr/bin,
# /usr/local/bin:/usr/bin:/bin is appended, also for deploy.sh and asegurar-cron.sh. estado-cron
# finds crontab like asegurar-cron.sh: CRONTAB_BIN, else `command -v crontab`, else the first
# executable of /usr/bin/crontab, /bin/crontab and /usr/local/bin/crontab.
#
# The request is never evaluated: it must match a strict character set, then it is split
# into words and matched word by word. This script never reads, prints or sources .env itself;
# previsualizar's check reads it through deploy/aplicar-env.sh, which prints key names only.
# Secrets are never set through here: deploy/set-secret.sh is not an order, by design.
#
# Exit codes: 64 order not allowed, 65 commit refused (also a revertir or confirmar whose
# conditions do not hold, or an invalid env-cambios, with the reason), 66 estado-cron: the
# scheduler is not proven yet (no fresh heartbeat), 70 HEAD did not land on <sha>, 71 the deploy
# finished but its cron line could not be ensured (revertir still works; an unreadable crontab
# is only a warning), 75 try again later (lock held or
# sap:puede-desplegar refused).
#
# Overrides, for tests only: BASES_SAP_APP_DIR (default: the folder above this script),
# PHP (default php), DEPLOY_SCRIPT (default deploy/deploy.sh, relative to the app),
# CRON_SCRIPT (default deploy/asegurar-cron.sh, relative to the app), CRON_PHP (the PHP of the
# cron line, default /opt/alt/php83/usr/bin/php), CRONTAB_BIN (the crontab to use), CRONTAB_NAME
# (the name looked up on PATH, default crontab) and CRONTAB_FALLBACKS (space-separated fixed
# paths, default above); the CRONTAB_* ones reach asegurar-cron.sh too.

set -euo pipefail

case ":${PATH:-}:" in
    *:/usr/bin:*) ;;
    *) export PATH="${PATH:+$PATH:}/usr/local/bin:/usr/bin:/bin" ;;
esac

APP_DIR="${BASES_SAP_APP_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
PHP="${PHP:-php}"
DEPLOY_SCRIPT="${DEPLOY_SCRIPT:-deploy/deploy.sh}"
CRON_SCRIPT="${CRON_SCRIPT:-deploy/asegurar-cron.sh}"
CRON_PHP="${CRON_PHP:-/opt/alt/php83/usr/bin/php}"
OFFICE=bases-sap
HEARTBEAT=storage/app/scheduler-heartbeat
HEARTBEAT_MAX_AGE=120
LOCK_DIR="$APP_DIR/storage/despachar.lock"

refuse() { # <exit code> <message>
    printf '%s\n' "$2" >&2
    exit "$1"
}

not_allowed() { # [detail]
    refuse 64 "order not allowed${1:+: $1}"
}

require_sha() {
    [[ "$1" =~ ^[0-9a-f]{40}$ ]] || not_allowed "invalid sha"
}

# Release files in storage/app/deploy (see deploy/deploy.sh): previous, deployed and commit.
release_file() { # <name>
    cat "storage/app/deploy/$1" 2>/dev/null || true
}

# Atomic (tmp + mv): the app reads `commit` for the robot at any moment.
write_release_file() { # <name> <sha>
    mkdir -p storage/app/deploy
    printf '%s\n' "$2" > "storage/app/deploy/$1.tmp"
    mv -f "storage/app/deploy/$1.tmp" "storage/app/deploy/$1"
}

# --no-renames: a migration renamed to a new timestamp is a new file name, which Laravel runs as
# a new migration, so it counts as added instead of hiding behind git's rename detection.
added_migrations() { # <from> <to>
    git diff --name-only --no-renames --diff-filter=A "$1" "$2" -- '*/migrations/*' 'database/migrations/*'
}

previsualizar() {
    local sha="$1" files count=0
    require_sha "$sha"

    git fetch --quiet origin main
    git cat-file -e "$sha^{commit}" 2>/dev/null || refuse 65 "unknown commit: $sha"

    files="$(added_migrations HEAD "$sha")"
    if [ -n "$files" ]; then
        printf '%s\n' "$files"
        count="$(printf '%s\n' "$files" | wc -l | tr -d ' ')"
    fi

    printf 'migrations: %s\n' "$count"

    # <sha>'s files are only data here: the code that checks them is HEAD's, the deployed
    # release. On stderr, so the workflow's migration summary (stdout) stays as it is. A bad
    # env-cambios stops the workflow here, before maintenance mode.
    if [ -f deploy/aplicar-env.sh ]; then
        printf 'env-cambios:\n' >&2
        bash deploy/aplicar-env.sh --previsualizar \
            <(git show "$sha:deploy/env-cambios" 2>/dev/null || true) \
            <(git show "$sha:deploy/env-permitidas" 2>/dev/null || true) >&2 \
            || refuse 65 "deploy/env-cambios of $sha refused"
    else
        printf 'env-cambios: no deploy/aplicar-env.sh on HEAD, not checked\n' >&2
    fi
}

# The lock (deploy/set-secret.sh takes it the same way): the folder storage/despachar.lock, made
# with mkdir, which is atomic, so only one run gets it. Its owner writes its pid to
# storage/despachar.lock/pid right after. Nobody can remove a lock by hand through this key (it
# opens no shell), so a run takes over a stale one:
#   - with a pid, when that process is no longer running (kill -0), or when the pid file is older
#     than 2 hours even if the pid answers: no deploy or set-secret takes that long, and lsphp
#     workers and cron jobs of this account can reuse a dead owner's pid for hours. The age is
#     the pid file's, never the folder's, which moves with the takeover mark;
#   - without a readable pid (left by the code before the pid file, or by a run killed between
#     its mkdir and its pid), only once the folder is older than 30 minutes.
# Of two runs that find the same stale lock, only the one that creates
# storage/despachar.lock/takeover (mkdir again) goes on: it checks that the owner did not change
# meanwhile, writes its own pid and drops the mark. The other one exits 75. A mark older than 5
# minutes was left by a run killed in between: the run that finds it removes it and exits 75, so
# the next run can go on.
LOCK_MAX_MINUTES=120
NO_OWNER_MAX_MINUTES=30
TAKEOVER_MAX_MINUTES=5

# The pid the lock records, or nothing when it has none or it is not a pid.
lock_owner() {
    local pid=''
    { read -r pid <"$LOCK_DIR/pid"; } 2>/dev/null || true
    if [[ "$pid" =~ ^[1-9][0-9]*$ ]]; then
        printf '%s' "$pid"
    fi
}

# Prints why the lock is stale, or fails when it must be respected.
lock_stale_reason() { # <owner pid, or empty>
    if [ -n "$1" ]; then
        if [ -n "$(find "$LOCK_DIR/pid" -maxdepth 0 -type f -mmin +"$LOCK_MAX_MINUTES" 2>/dev/null)" ]; then
            printf 'its pid file is older than %s minutes' "$LOCK_MAX_MINUTES"
        elif kill -0 "$1" 2>/dev/null; then
            return 1
        else
            printf 'its owner, process %s, is not running' "$1"
        fi
    elif [ -n "$(find "$LOCK_DIR" -maxdepth 0 -type d -mmin +"$NO_OWNER_MAX_MINUTES" 2>/dev/null)" ]; then
        printf 'no owner recorded and older than %s minutes' "$NO_OWNER_MAX_MINUTES"
    else
        return 1
    fi
}

# Run when the takeover mark exists: removes it if a killed run left it, then refuses either way.
refuse_takeover_busy() { # <exit code> <message>
    if [ -n "$(find "$LOCK_DIR/takeover" -maxdepth 0 -type d -mmin +"$TAKEOVER_MAX_MINUTES" 2>/dev/null)" ]; then
        printf 'removing a stale takeover mark (older than %s minutes): the next run can take the lock\n' "$TAKEOVER_MAX_MINUTES" >&2
        rmdir "$LOCK_DIR/takeover" 2>/dev/null || true
    fi
    refuse "$1" "$2"
}

# Only a lock this run still owns: its pid file, then the folder.
release_lock() {
    if [ "$(lock_owner)" = "$$" ]; then
        rm -f "$LOCK_DIR/pid"
        rmdir "$LOCK_DIR" 2>/dev/null || true
    fi
}

take_lock() {
    local busy='deploy already running (lock: storage/despachar.lock)' owner reason

    if mkdir "$LOCK_DIR" 2>/dev/null; then
        printf '%s\n' "$$" >"$LOCK_DIR/pid" || {
            rmdir "$LOCK_DIR"
            refuse 75 "$busy"
        }
    else
        owner="$(lock_owner)"
        reason="$(lock_stale_reason "$owner")" || refuse 75 "$busy"
        mkdir "$LOCK_DIR/takeover" 2>/dev/null || refuse_takeover_busy 75 "$busy"
        if [ "$(lock_owner)" != "$owner" ] || ! printf '%s\n' "$$" >"$LOCK_DIR/pid"; then
            rmdir "$LOCK_DIR/takeover"
            refuse 75 "$busy"
        fi
        rmdir "$LOCK_DIR/takeover"
        printf 'took over a stale lock (%s)\n' "$reason" >&2
    fi

    # Only once this run owns it: a refused run must not release someone else's lock.
    trap release_lock EXIT
}

# This app's line in the shared crontab, without its marker.
cron_line() {
    printf '* * * * * cd %s && %s artisan schedule:run >> /dev/null 2>&1' "$APP_DIR" "$CRON_PHP"
}

# Runs the release's deploy/asegurar-cron.sh: it only touches the line marked as this office's.
# Its exit 69 (crontab unreadable, nothing changed) is only a warning: through this restricted
# key `crontab -l` answers "Invalid argument" on the server, and estado-cron's heartbeat is the
# proof that the scheduler runs. Any other failure is fatal (71).
ensure_cron() {
    local code=0 errfile="" reason=""
    errfile="$(mktemp 2>/dev/null)" || errfile=""
    if [ -n "$errfile" ]; then
        # Its stderr is replayed as it is, and its reason line gives the warning's reason.
        bash "$CRON_SCRIPT" "$OFFICE" "$APP_DIR" "$(cron_line)" 2>"$errfile" || code=$?
        cat "$errfile" >&2
        reason="$(LC_ALL=C sed -n 's/^cron: no se pudo leer el crontab, no se cambi.* nada (\(.*\))$/\1/p' "$errfile" | tail -n 1)"
        rm -f "$errfile"
    else
        bash "$CRON_SCRIPT" "$OFFICE" "$APP_DIR" "$(cron_line)" || code=$?
    fi

    case "$code" in
        0) ;;
        69)
            printf 'cron: aviso: no se pudo leer el crontab con esta llave (%s); la línea no se aseguró\n' "${reason:-sin motivo}" >&2
            ;;
        *)
            refuse 71 "could not ensure the cron line of the scheduler (deploy/asegurar-cron.sh): the code is deployed but the scheduler may not run; revertir or fix and deploy again"
            ;;
    esac
}

desplegar() {
    local sha="$1" previous recorded head
    require_sha "$sha"

    take_lock

    git fetch --quiet origin main

    # The deploy key is a repository secret (GitHub Free), so any workflow could send any sha.
    # The server only accepts commits that are already on main.
    git merge-base --is-ancestor "$sha" origin/main 2>/dev/null \
        || refuse 65 "commit is not on origin/main: $sha"

    previous="$(git rev-parse HEAD)"

    # deploy.sh moves HEAD before composer and migrate, and writes `deployed` only when it
    # finishes. HEAD on <sha> alone may be a deploy that failed halfway: then it runs again.
    recorded="$(release_file deployed)"
    if [ "$previous" = "$sha" ] && [ "$recorded" = "$sha" ]; then
        # The first deploy of the cron step runs the dispatcher of the release before, which
        # has no such step: sending desplegar again lands here and writes the line.
        ensure_cron
        printf 'already deployed: %s\n' "$sha"
        exit 0
    fi

    git merge-base --is-ancestor "$previous" "$sha" \
        || refuse 65 "commit is not a fast-forward of HEAD ($previous): $sha"

    "$PHP" artisan sap:puede-desplegar --no-ansi \
        || refuse 75 "sap:puede-desplegar refused the deploy, try again later"

    printf 'previous: %s\n' "$previous"

    # DEPLOY_CONFIRM=later: the robot keeps following the old commit until `confirmar`.
    DEPLOY_CONFIRM=later DEPLOY_REF="$sha" bash "$DEPLOY_SCRIPT"

    head="$(git rev-parse HEAD)"
    [ "$head" = "$sha" ] || refuse 70 "HEAD is $head after the deploy, expected $sha"

    ensure_cron

    printf 'deployed: %s\n' "$sha"
    printf 'next: check the app, then confirmar %s so the robot follows it\n' "$sha"
    printf 'to revert: revertir %s (no migrations), or git revert %s on main and desplegar the new main commit (previous: %s)\n' "$previous" "$sha" "$previous"
}

# Lets the robot follow a release only once the checks after its deploy passed. The robot
# never moves backwards, so it must never see a release that may still be reverted.
confirmar() {
    local sha="$1" head
    require_sha "$sha"

    take_lock

    head="$(git rev-parse HEAD)"
    if [ "$head" != "$sha" ] || [ "$(release_file deployed)" != "$sha" ]; then
        refuse 65 "not a finished deploy on HEAD (storage/app/deploy/deployed): $sha"
    fi

    write_release_file commit "$sha"

    printf 'confirmed: %s\n' "$sha"
}

revertir() {
    local sha="$1" previous recorded head
    require_sha "$sha"

    # Under the lock, so no deploy can change HEAD or the release files while they are checked.
    take_lock

    # deploy.sh writes the old HEAD to storage/app/deploy/previous just before it moves HEAD,
    # so only the release that ran right before this one can come back.
    # A revert deletes it, so a second revertir cannot roll forward to the bad release.
    previous="$(release_file previous)"
    if [ -z "$previous" ] || [ "$sha" != "$previous" ]; then
        refuse 65 "not the previous release (storage/app/deploy/previous): $sha"
    fi

    head="$(git rev-parse HEAD)"
    recorded="$(release_file deployed)"
    [ "$head" = "$recorded" ] \
        || refuse 65 "HEAD ($head) is not a finished deploy (storage/app/deploy/deployed): revert by hand"

    git cat-file -e "$sha^{commit}" 2>/dev/null || refuse 65 "unknown commit: $sha"

    # A migration that already ran stays in the database: going back would leave the code
    # older than the schema. A renamed one counts (it runs again as new). An edited or deleted
    # one does not: one that already ran is not run again, so the schema stays as it was, and
    # deploy.yml reverts on its own exactly when previsualizar counted 0 added.
    [ -z "$(added_migrations "$sha" HEAD)" ] || refuse 65 "migrations in the release: revert by hand"

    printf 'reverting: %s -> %s\n' "$head" "$sha"

    DEPLOY_CONFIRM=later DEPLOY_MODE=revert DEPLOY_REF="$sha" bash "$DEPLOY_SCRIPT"

    head="$(git rev-parse HEAD)"
    [ "$head" = "$sha" ] || refuse 70 "HEAD is $head after the revert, expected $sha"

    # The robot never updated to the bad release (it was not confirmed), so `commit` lands
    # where the robot already is. If someone had confirmed it, the robot stays put anyway.
    write_release_file deployed "$sha"
    write_release_file commit "$sha"

    printf 'reverted: %s\n' "$sha"
}

# Prints, for every ERROR line of the given logs stamped at or after <since> (YYYYMMDDHHMMSS),
# only "[timestamp] level class". The message is never printed: it can carry SAP data, and
# these lines end up in the GitHub Actions log.
error_lines() { # <since> <log>...
    local since="$1"
    shift

    awk -v since="$since" '
        function unescape(s,    out, j) {
            # The context is JSON, so each backslash of the class name is written twice.
            out = ""
            while ((j = index(s, "\\\\")) > 0) {
                out = out substr(s, 1, j)
                s = substr(s, j + 2)
            }
            return out s
        }

        # Laravel line: [2026-11-27 10:00:00] production.ERROR: message {"exception":"[object] (Class(code: 0): ...
        /^\[[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9] [0-9][0-9]:[0-9][0-9]:[0-9][0-9]\] [^ ]+\.ERROR:/ {
            stamp = substr($0, 2, 19)
            key = stamp
            gsub(/[^0-9]/, "", key)
            if (key < since) {
                next
            }

            level = $3
            sub(/:$/, "", level)

            # The context comes after the message, so the last match is the real one.
            class = "(sin clase)"
            marker = "\"exception\":\"[object] ("
            rest = $0
            while ((i = index(rest, marker)) > 0) {
                rest = substr(rest, i + length(marker))
                if (match(rest, /^[A-Za-z0-9_\\]+\(code:/)) {
                    class = unescape(substr(rest, 1, RLENGTH - 6))
                }
            }

            print "[" stamp "] " level " " class
        }
    ' "$@"
}

estado() {
    local since="${1:-}" label since_day file day matches="" count=0
    local logs=()

    # Laravel names and stamps its logs in app.timezone (Bogota); the server clock may not be.
    if [ -n "$since" ]; then
        [[ "$since" =~ ^[0-9]{14}$ ]] || not_allowed "invalid start moment, expected YYYYMMDDHHMMSS"
        label="errors since $since"
    else
        since="$(TZ=America/Bogota date +%Y%m%d)000000"
        label='errors today'
    fi

    printf 'head: %s\n' "$(git rev-parse HEAD)"

    if [ -e storage/framework/down ]; then
        echo 'maintenance: on'
    else
        echo 'maintenance: off'
    fi

    # The daily channel writes laravel-<date>.log; the single channel, laravel.log.
    since_day="${since:0:4}-${since:4:2}-${since:6:2}"
    for file in storage/logs/laravel-*.log; do
        day="${file#storage/logs/laravel-}"
        day="${day%.log}"
        if [ -f "$file" ] && ! [[ "$day" < "$since_day" ]]; then
            logs+=("$file")
        fi
    done
    if [ -f storage/logs/laravel.log ]; then
        logs+=(storage/logs/laravel.log)
    fi

    if [ "${#logs[@]}" -gt 0 ]; then
        matches="$(error_lines "$since" "${logs[@]}")"
    fi
    if [ -n "$matches" ]; then
        count="$(printf '%s\n' "$matches" | wc -l | tr -d ' ')"
    fi

    printf '%s: %s\n' "$label" "$count"

    if [ "$count" -gt 0 ]; then
        printf '%s\n' "$matches" | tail -n 5 | cut -c1-200
    fi
}

# The same lookup as deploy/asegurar-cron.sh: CRONTAB_BIN, PATH, then the fixed paths.
resolve_crontab() {
    local candidate fallbacks
    if [ -n "${CRONTAB_BIN:-}" ]; then
        printf '%s\n' "$CRONTAB_BIN"
        return 0
    fi
    if candidate="$(command -v "${CRONTAB_NAME:-crontab}" 2>/dev/null)" && [ -n "$candidate" ]; then
        printf '%s\n' "$candidate"
        return 0
    fi
    read -r -a fallbacks <<<"${CRONTAB_FALLBACKS:-/usr/bin/crontab /bin/crontab /usr/local/bin/crontab}"
    for candidate in "${fallbacks[@]}"; do
        if [ -f "$candidate" ] && [ -x "$candidate" ]; then
            printf '%s\n' "$candidate"
            return 0
        fi
    done
    return 1
}

# One line, without control characters, at most 200 characters.
sanitize_line() {
    { head -n 1 || true; } | LC_ALL=C tr -d '\000-\037\177' | cut -c1-200
}

# Read only: whether the marked line is in the crontab and how old the heartbeat is.
estado_cron() {
    local cron=falta latido='sin latido' listing="" beat now code=0 bin errfile listed=0 cron_error=""

    if bin="$(resolve_crontab)"; then
        # stdout (the table) stays in a variable and is only matched, never printed; stderr
        # goes to a file so its first line can explain a failure.
        errfile="$(mktemp 2>/dev/null)" || errfile=""
        # Into a variable first: with pipefail, grep -q closing the pipe early could fail the check.
        listing="$("$bin" -l 2>"${errfile:-/dev/null}")" || listed=$?
        if [ "$listed" -ne 0 ]; then
            listing=""
            if [ -n "$errfile" ] && ! grep -qi 'no crontab' "$errfile"; then
                cron_error="$(sanitize_line <"$errfile")"
                cron_error="${cron_error:-crontab -l salió con $listed}"
            fi
        fi
        if [ -n "$errfile" ]; then
            rm -f "$errfile"
        fi
    else
        cron_error="$(printf 'no se encontró crontab (PATH=%s)' "$PATH" | LC_ALL=C tr -d '\000-\037\177')"
    fi

    if grep -qxF -- "$(cron_line) # oficina:$OFFICE" <<<"$listing"; then
        cron=ok
    fi

    beat="$(head -c 32 "$HEARTBEAT" 2>/dev/null | tr -d '[:space:]' || true)"
    if [[ "$beat" =~ ^[0-9]{1,15}$ ]]; then
        now="$(date +%s)"
        latido=$((now - 10#$beat))
        if [ "$latido" -lt 0 ]; then
            latido=0
        fi
    fi

    printf 'cron: %s\n' "$cron"
    printf 'latido: %s\n' "$latido"
    if [ -n "$cron_error" ]; then
        printf 'cron-error: %s\n' "$cron_error"
    fi

    # Only schedule:run writes the heartbeat, so a fresh one proves cron runs it, also when
    # the marked line is missing or this key cannot read the crontab ("Invalid argument").
    if [[ ! "$latido" =~ ^[0-9]+$ ]] || [ "$latido" -ge "$HEARTBEAT_MAX_AGE" ]; then
        code=66
    fi
    exit "$code"
}

order="${SSH_ORIGINAL_COMMAND:-}"

# Lowercase letters, digits and hyphens, single spaces between words: no shell metacharacter,
# quote, glob, tab or newline gets past this check.
[[ "$order" =~ ^[a-z0-9-]+( [a-z0-9-]+)*$ ]] || not_allowed

read -r -a words <<< "$order"

cd "$APP_DIR"

case "${words[0]} ${#words[@]}" in
    'ping 1') echo ok ;;
    'pendientes 1') exec "$PHP" artisan migrate:status --pending --no-ansi ;;
    'puede-desplegar 1') exec "$PHP" artisan sap:puede-desplegar --no-ansi ;;
    'previsualizar 2') previsualizar "${words[1]}" ;;
    'desplegar 2') desplegar "${words[1]}" ;;
    'estado 1') estado ;;
    'estado 2') estado "${words[1]}" ;;
    'estado-cron 1') estado_cron ;;
    'revertir 2') revertir "${words[1]}" ;;
    'confirmar 2') confirmar "${words[1]}" ;;
    *) not_allowed ;;
esac
