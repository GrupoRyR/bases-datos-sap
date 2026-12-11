#!/usr/bin/env bash
#
# Routine deploy of Bases de datos SAP on cPanel (GoDaddy). It runs ON THE SERVER over SSH:
#
#   cd ~/<app-folder> && bash deploy/deploy.sh
#
# Template taken from Portal RYR. Safe to run as many times as needed. The CSS/JS assets
# arrive already compiled in public/build because the server has no Node. It holds no
# secrets: everything sensitive lives in the server's .env.
#
# Optional variables:
#   PHP=/usr/local/bin/php                 PHP binary (use the same one as the account's cron jobs)
#   COMPOSER_BIN="php ~/composer.phar"     Composer command when `composer` does not exist
#   DEPLOY_REF=<sha>                       Fast-forward to exactly this commit instead of pulling.
#                                          deploy/despachar.sh sets it after checking that <sha>
#                                          is on origin/main and a fast-forward of HEAD.
#   DEPLOY_MODE=revert                     With DEPLOY_REF: `git reset --hard` back to it instead
#                                          of fetching and fast-forwarding. Only the dispatcher's
#                                          `revertir` sets it, after checking that DEPLOY_REF is
#                                          the previous release and the current one added no
#                                          migrations (a renamed one counts as added).
#   DEPLOY_CONFIRM=later                   Do not write storage/app/deploy/commit at the end. The
#                                          dispatcher's `desplegar` sets it: the workflow runs
#                                          `confirmar` only after its checks pass.
#   DEPLOY_TEST_BREAK_PIPES=out|err        Tests only: the write end of stdout's (out) or stderr's
#                                          (err) named pipe cannot be opened (see "Output").
#
# Release files in storage/app/deploy (git-ignored):
#   previous  the old HEAD, written just before HEAD moves: the release `revertir` may go back
#             to. A revert deletes it, so a second `revertir` cannot roll forward again.
#   deployed  the new HEAD once the deploy finished: what the dispatcher checks.
#   commit    the commit the robot follows (POST /api/robot/v1/version). The robot never moves
#             backwards, so with DEPLOY_CONFIRM=later only `confirmar` or `revertir` writes it.
#   env.previous  the .env before this release's deploy/env-cambios, mode 600. Written by
#             deploy/aplicar-env.sh only when it changes something, dropped when HEAD moves to a
#             new release, and restored (then deleted) by DEPLOY_MODE=revert.
#
# The .env: before HEAD moves (and before `previous` is written), the target's deploy/env-cambios
# and deploy/env-permitidas are checked with `aplicar-env.sh --previsualizar`, using the target's
# own applier (copied to a temp file under umask 077, removed on exit), else the one here, else
# no check. A refusal exits non-zero with HEAD, the release files and .env untouched. Then, after
# composer install and before migrate and optimize (so `optimize` caches the new config),
# deploy/aplicar-env.sh applies deploy/env-cambios through the deploy/env-permitidas allowlist
# and prints only key names. A revert instead puts env.previous back right after `git reset
# --hard`, before composer install, so a composer failure never leaves the old code with the new
# .env. Secrets never pass through here: the user sets them with deploy/set-secret.sh.
#
# Output: the dispatcher runs this through an SSH connection the client may drop at any moment.
# A write to that dead pipe would kill bash (SIGPIPE) or, with SIGPIPE ignored, fail under set -e,
# and git or composer could die the same way: the deploy would stop halfway, maybe in
# maintenance mode. So, before `artisan down`:
#   - SIGPIPE and SIGHUP are ignored for the whole script and its commands;
#   - stdout and stderr go through `tee -p -a storage/logs/deploy.log` (GNU coreutils >= 8.24):
#     when the client's side dies, tee stops writing there but keeps reading and writing the
#     file, so no command ever sees a broken pipe, and a run whose client went away can still be
#     read there, each run under a "=== deploy <date>, pid <pid>" line. It holds no secrets: the
#     output only names keys. Each tee reads a named pipe (mkfifo) in a private folder under
#     storage/logs, removed once both ends are open; never a process substitution, which needs
#     /dev/fd (deploy run 47192054169). The script opens both ends of each pipe itself before
#     any tee starts, so no open ever waits and no tee is ever left blocked or needs a kill.
#     Without `tee -p`, or when the pipes cannot be made or opened, there is no copy and the
#     output goes out as before (only stdout is copied when only stderr's pipe fails).
#     Over 5 MB, the file is cut to its last 2 MB before a run appends (best effort);
#   - `log` never fails, and on the way out `artisan up` runs before any logging.
# stdout and stderr stay apart, and the dispatcher prints its own `previous:` and `deployed:`
# lines, so what the workflow parses does not change; deploy.sh's last lines may reach the client
# a moment after the dispatcher's next ones, since tee runs alongside.
#
# COMPOSER_BIN is used instead of COMPOSER because Composer reads the COMPOSER variable
# as the name of the composer.json file.
#
# Project choices:
#   - No `storage:link`: the app never uses the `public` disk.
#   - No `queue:restart`: the app queues no jobs.

set -euo pipefail

# A dropped SSH client must not kill the deploy halfway: ignore SIGPIPE and SIGHUP (the children
# inherit it). See "Output" above.
trap '' PIPE HUP

# Always work from the project root, wherever the script is called from.
cd "$(dirname "${BASH_SOURCE[0]}")/.."

PHP="${PHP:-php}"
COMPOSER_BIN="${COMPOSER_BIN:-composer}"
DEPLOY_LOG=storage/logs/deploy.log

MODE="${DEPLOY_MODE:-}"

# Never fails: a write error must not stop the deploy.
log() {
    printf '\n==> %s\n' "$1" || true
}

if [ -n "$MODE" ] && [ "$MODE" != revert ]; then
    printf 'DEPLOY_MODE must be empty or revert, not %s\n' "$MODE" >&2
    exit 64
fi
if [ "$MODE" = revert ] && [ -z "${DEPLOY_REF:-}" ]; then
    printf 'DEPLOY_MODE=revert needs DEPLOY_REF\n' >&2
    exit 64
fi
if [ -n "${DEPLOY_CONFIRM:-}" ] && [ "$DEPLOY_CONFIRM" != later ]; then
    printf 'DEPLOY_CONFIRM must be empty or later, not %s\n' "$DEPLOY_CONFIRM" >&2
    exit 64
fi

# Writes a release file atomically, so a reader never sees half a sha.
write_release_file() { # <name> <sha>
    mkdir -p storage/app/deploy
    printf '%s\n' "$2" > "storage/app/deploy/$1.tmp"
    mv -f "storage/app/deploy/$1.tmp" "storage/app/deploy/$1"
}

# artisan up first, then the log line: nothing before it can keep the site in maintenance.
bring_up() {
    "$PHP" artisan up || true
    log "Application back up"
}

# The target's copy of deploy/aplicar-env.sh, while the check below runs it.
CHECK_APPLIER=''

remove_check_applier() {
    if [ -n "$CHECK_APPLIER" ]; then
        rm -f "$CHECK_APPLIER"
        CHECK_APPLIER=''
    fi
}

on_exit() {
    bring_up
    remove_check_applier
}

# Keeps storage/logs/deploy.log from growing forever: over 5 MB, only its last 2 MB stay (temp file
# and mv). Best effort: any failure leaves the file as it is.
trim_output_copy() {
    local size
    [ -f "$DEPLOY_LOG" ] || return 0
    size="$(wc -c <"$DEPLOY_LOG" | tr -d '[:space:]')" || return 0
    [[ "$size" =~ ^[0-9]+$ ]] && [ "$size" -gt $((5 * 1024 * 1024)) ] || return 0
    if tail -c $((2 * 1024 * 1024)) "$DEPLOY_LOG" >"$DEPLOY_LOG.tmp"; then
        mv -f "$DEPLOY_LOG.tmp" "$DEPLOY_LOG"
    else
        rm -f "$DEPLOY_LOG.tmp"
    fi
} 2>/dev/null

# The private folder (mode 700) that holds the named pipes `out` and `err` while keep_output_copy
# sets them up. It is removed as soon as both ends are open: open descriptors outlive the names.
OUTPUT_PIPES=''

remove_output_pipes() {
    if [ -n "$OUTPUT_PIPES" ]; then
        rm -rf "$OUTPUT_PIPES" 2>/dev/null || true
        OUTPUT_PIPES=''
    fi
}

# The descriptors keep_output_copy holds on the named pipes while it sets them up: a read end and
# a write end of each. All of them are closed before it returns.
OUT_READ=''
OUT_WRITE=''
ERR_READ=''
ERR_WRITE=''

# Opens a read end and a write end of the named pipe <fifo> (the write end through <write-path>,
# the same pipe except under DEPLOY_TEST_BREAK_PIPES) into the variables <read-var> and
# <write-var>. No open here can wait: a read-write end opened first is the writer the read-only
# open needs (on Linux an O_RDWR open of a named pipe never blocks), and the read end is the
# reader the write-only open needs. The read-write end counts as a writer, so a tee would never
# see EOF while it stays open: it is closed before this returns, before any tee or command
# starts. On any failure nothing stays open and it returns 1.
open_pipe_ends() { # <fifo> <write-path> <read-var> <write-var>
    local rw r w
    { exec {rw}<>"$1"; } 2>/dev/null || return 1
    if ! { exec {r}<"$1"; } 2>/dev/null; then
        exec {rw}>&-
        return 1
    fi
    if ! { exec {w}>"$2"; } 2>/dev/null; then
        exec {r}<&-
        exec {rw}>&-
        return 1
    fi
    exec {rw}>&-
    printf -v "$3" '%s' "$r"
    printf -v "$4" '%s' "$w"
}

# Starts, in the background, a tee that copies the pipe whose read end is <read-fd> into
# storage/logs/deploy.log and onto this script's stdout (its stderr with `err`). The subshell
# closes every pipe end it inherited before it becomes tee: a tee holding a write end of a pipe
# would never see that pipe's EOF. Its stdin is already open, so it never waits on an open and
# never needs to be stopped: it ends when the last write end of its pipe closes.
start_tee() { # <read-fd> [err]
    (
        exec <&"$1"
        for fd in $OUT_READ $OUT_WRITE $ERR_READ $ERR_WRITE; do
            exec {fd}>&-
        done
        if [ "${2:-}" = err ]; then
            exec tee -p -a "$DEPLOY_LOG" >&2
        fi
        exec tee -p -a "$DEPLOY_LOG"
    ) &
}

# Closes whichever pipe ends keep_output_copy still holds.
close_pipe_ends() {
    local fd
    for fd in $OUT_READ $OUT_WRITE $ERR_READ $ERR_WRITE; do
        exec {fd}>&-
    done
    OUT_READ=''
    OUT_WRITE=''
    ERR_READ=''
    ERR_WRITE=''
}

# Copies everything this script and its commands print into storage/logs/deploy.log, through
# `tee -p`: when the client's pipe dies, tee stops writing to it but keeps reading and writing the
# file, so no command here ever sees a broken pipe. A closed stdout or stderr is first pointed at
# /dev/null, so tee always starts.
#
# Named pipes, not process substitution: `exec > >(tee …)` makes bash open /dev/fd/N, and the
# server's bash could not (deploy run 47192054169: "/dev/fd/62: No such file or directory"; with
# one substitution per `exec` a subshell probe failed there too, so no copy was kept). Most likely
# /dev/fd is not usable under the account's CageFS; a named pipe is a plain file-system path.
#
# Every end of both pipes is opened here before any tee starts (open_pipe_ends), so nothing ever
# waits on an open. An earlier version let each background tee open its own pipe and killed it
# when this script's side failed: a SIGTERM that reached the forked bash before it reset its
# signal handlers was swallowed, the child stayed blocked in open() for good, and `wait` hung
# the deploy (CI run 47385799918). Now a failure only closes descriptors: no tee was started for
# a pipe that did not open, so there is nothing to kill or wait for. Every step that fails here
# is not fatal: the deploy goes on with no copy, or with stdout's only. The folder is removed on
# the way out of this function, also if set -e ends the script.
#
# It clears the EXIT trap on its way out, so it must run before `trap on_exit EXIT`.
keep_output_copy() {
    local out_path err_path

    { true 3>&1; } 2>/dev/null || exec >/dev/null
    true 3>&2 || exec 2>/dev/null

    # A tee without -p (coreutils before 8.24) would exit at once and break every write here.
    if ! tee -p </dev/null >/dev/null 2>&1; then
        log "tee -p is not available: no copy of this output in $DEPLOY_LOG"
        return 0
    fi

    mkdir -p "$(dirname "$DEPLOY_LOG")" 2>/dev/null || true
    trap 'close_pipe_ends; remove_output_pipes' EXIT
    if ! OUTPUT_PIPES="$(umask 077 && mktemp -d "$DEPLOY_LOG.pipes.XXXXXX" 2>/dev/null)" \
        || ! mkfifo "$OUTPUT_PIPES/out" "$OUTPUT_PIPES/err" 2>/dev/null \
        || ! [ -p "$OUTPUT_PIPES/out" ] || ! [ -p "$OUTPUT_PIPES/err" ]; then
        remove_output_pipes
        trap - EXIT
        log "Cannot make named pipes next to $DEPLOY_LOG: no copy of this output"
        return 0
    fi

    trim_output_copy || true
    if ! printf '\n=== deploy %s, pid %s\n' "$(date '+%Y-%m-%d %H:%M:%S %z')" "$$" >>"$DEPLOY_LOG" 2>/dev/null; then
        remove_output_pipes
        trap - EXIT
        log "Cannot write $DEPLOY_LOG: no copy of this output"
        return 0
    fi

    out_path="$OUTPUT_PIPES/out"
    err_path="$OUTPUT_PIPES/err"
    case "${DEPLOY_TEST_BREAK_PIPES:-}" in
        out) out_path="$OUTPUT_PIPES/missing/out" ;;
        err) err_path="$OUTPUT_PIPES/missing/err" ;;
    esac

    if ! open_pipe_ends "$OUTPUT_PIPES/out" "$out_path" OUT_READ OUT_WRITE; then
        remove_output_pipes
        trap - EXIT
        log "Cannot send the output to $DEPLOY_LOG: no copy of this output"
        return 0
    fi
    if ! open_pipe_ends "$OUTPUT_PIPES/err" "$err_path" ERR_READ ERR_WRITE; then
        log "Cannot send stderr to $DEPLOY_LOG: only stdout is copied"
    fi
    # Both names can go now: every end this script needs is open.
    remove_output_pipes

    # stderr's tee writes to the stderr this script had (>&2), not to stdout's tee.
    start_tee "$OUT_READ"
    if [ -n "$ERR_READ" ]; then
        start_tee "$ERR_READ" err
    fi

    # Dups of descriptors already open: they cannot wait. Then only fds 1 and 2 stay on the pipes.
    exec >&"$OUT_WRITE"
    if [ -n "$ERR_WRITE" ]; then
        exec 2>&"$ERR_WRITE"
    fi
    close_pipe_ends
    trap - EXIT
}

# Checks <target>'s deploy/env-cambios and deploy/env-permitidas before HEAD moves, so a refused
# file stops the deploy with HEAD, the release files and .env untouched. The applier is the
# target's own (it is the code that will apply them), else the one here, else none.
check_env_changes() { # <target>
    local target="$1" applier status=0

    if git cat-file -e "$target:deploy/aplicar-env.sh" 2>/dev/null; then
        CHECK_APPLIER="$(umask 077 && mktemp)"
        git show "$target:deploy/aplicar-env.sh" > "$CHECK_APPLIER"
        applier="$CHECK_APPLIER"
    elif [ -f deploy/aplicar-env.sh ]; then
        applier=deploy/aplicar-env.sh
    else
        log "No deploy/aplicar-env.sh here or in $target: env-cambios not checked"
        return 0
    fi

    log "Checking deploy/env-cambios of $target"
    # Only the verdict matters here: the key list is printed when the change is applied.
    bash "$applier" --previsualizar \
        <(git show "$target:deploy/env-cambios" 2>/dev/null || true) \
        <(git show "$target:deploy/env-permitidas" 2>/dev/null || true) > /dev/null \
        || status=$?
    remove_check_applier

    if [ "$status" -ne 0 ]; then
        printf 'deploy/env-cambios of %s refused: HEAD and .env not changed\n' "$target" >&2
        exit "$status"
    fi
}

# Before `trap on_exit EXIT`, never after: keep_output_copy clears the EXIT trap on its way out.
keep_output_copy

# On the first install there is no vendor/ yet, so maintenance mode is not available.
if [ -f vendor/autoload.php ]; then
    log "Entering maintenance mode"
    "$PHP" artisan down --retry=60
fi

# Whatever happens from here on, the site must not stay in maintenance mode.
trap on_exit EXIT

# A revert goes back to a commit that is already here, so it needs no network.
# Separate commands, not `fetch && merge`: set -e ignores a failure on the left of &&.
if [ "$MODE" != revert ]; then
    log "Fetching origin"
    git fetch --quiet origin
fi

if [ -n "${DEPLOY_REF:-}" ]; then
    target="$(git rev-parse --verify "$DEPLOY_REF^{commit}")"
else
    target="$(git rev-parse --verify '@{upstream}^{commit}')"
fi

if [ "$MODE" != revert ]; then
    check_env_changes "$target"
fi

# A retry on the commit already checked out (a deploy that died halfway) keeps the file as is.
current="$(git rev-parse HEAD)"
if [ "$MODE" = revert ]; then
    rm -f storage/app/deploy/previous
elif [ "$current" != "$target" ]; then
    write_release_file previous "$current"
    # An older release's .env must never come back when this one is reverted.
    rm -f storage/app/deploy/env.previous
fi

if [ "$MODE" = revert ]; then
    log "Resetting to $target"
    git reset --hard "$target"

    # Right after the code goes back, before composer: if composer fails, the old code already
    # has its old .env, never the reverted release's.
    if [ -f storage/app/deploy/env.previous ]; then
        log "Restoring the .env saved before the reverted release"
        # mv keeps it atomic; the restored file takes the mode .env has now (600 if none).
        if [ -f .env ]; then
            chmod --reference=.env storage/app/deploy/env.previous
        else
            chmod 600 storage/app/deploy/env.previous
        fi
        mv -f storage/app/deploy/env.previous .env
    fi
else
    log "Fast-forwarding to $target"
    git merge --ff-only "$target"
fi

log "Installing PHP dependencies"
# shellcheck disable=SC2086 # COMPOSER_BIN may be "php composer.phar" on purpose.
$COMPOSER_BIN install --no-dev --optimize-autoloader --no-interaction

if [ "$MODE" != revert ]; then
    log "Applying deploy/env-cambios"
    bash deploy/aplicar-env.sh
fi

# One migrate covers the six databases (app, maestros, cartera, ventas, empleados and tesoreria): each migration
# declares its own connection. The databases themselves are created beforehand in cPanel.
log "Running database migrations"
"$PHP" artisan migrate --force

log "Caching config, routes, views and events"
"$PHP" artisan optimize

# The robot asks the app which commit runs here (POST /api/robot/v1/version) and only
# updates itself to that commit: the server always goes first.
log "Recording the deployed commit"
head="$(git rev-parse HEAD)"
write_release_file deployed "$head"
if [ "${DEPLOY_CONFIRM:-}" != later ]; then
    write_release_file commit "$head"
fi

trap - EXIT
remove_check_applier
bring_up

log "Deploy finished"
