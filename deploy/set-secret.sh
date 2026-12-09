#!/usr/bin/env bash
#
# Sets one secret in the server's .env without opening it. Only the user runs it, in their own
# SSH session on the server; deploy/despachar.sh does not offer it and never will:
#
#   ssh cartera-cpanel
#   cd ~/bases-sap && bash deploy/set-secret.sh NAME
#
# Before asking for the value it takes the dispatcher's lock with the dispatcher's rules (see
# take_lock in deploy/despachar.sh): the folder storage/despachar.lock, made with mkdir, with this
# run's pid in storage/despachar.lock/pid. A lock whose owner still runs is respected until its
# pid file is 2 hours old (a reused pid must not keep it forever); one whose owner is gone is
# taken over, and so is one without a pid once it is older than 30 minutes, through the same
# storage/despachar.lock/takeover mark, so two runs never both get it. A takeover mark older than
# 5 minutes is removed (and this run exits 75) so the next run can go on. It holds the lock for the .env writes and `config:cache` and releases it on exit, only
# while its pid file still names this run. If a deploy holds it, it exits 75: try again in a few
# minutes. Right before each write it checks again that the pid file names this run (the user may
# take a long time to type the value, and another run may take the lock over meanwhile); if not, it
# writes nothing more and exits 75.
#
# It asks for the value twice without echo and refuses an empty value, two different ones or
# control characters. It refuses a key listed in deploy/env-permitidas: non-secret values go
# through a PR in deploy/env-cambios. It writes with the writer of deploy/aplicar-env.sh (temp
# file with umask 077, the mode of .env kept, then mv), also into
# storage/app/deploy/env.previous when that file exists, so reverting the last release does not
# drop the secret. Then it runs `artisan config:cache`. It prints the key and whether it
# changed («NAME: cambia» or «NAME: igual»), never the value.
#
# Optional variables:
#   PHP=/usr/local/bin/php    PHP binary (the same one deploy/deploy.sh uses)
#
# Exit codes: 64 bad usage or key name, 65 refused key or value, 66 no .env, 75 a deploy holds
# the lock.

set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

# shellcheck source=deploy/aplicar-env.sh
. deploy/aplicar-env.sh

PHP="${PHP:-php}"
LOCK_DIR=storage/despachar.lock

fail() { # <exit code> <message>
    printf '%s\n' "$2" >&2
    exit "$1"
}

[ "$#" -eq 1 ] || fail 64 'usage: bash deploy/set-secret.sh NAME'
key="$1"

[[ $key =~ $KEY_PATTERN ]] || fail 64 'invalid key name: capital letters, digits and _, starting with a letter'
load_allowlist deploy/env-permitidas || fail 65 'deploy/env-permitidas has invalid lines'
[ -z "${ALLOWED[$key]+x}" ] \
    || fail 65 "$key is in deploy/env-permitidas: change it in deploy/env-cambios through a PR"
[ -f "$ENV_FILE" ] || fail 66 'no .env here: run this from the app folder on the server'

# The dispatcher's lock, with the same rules (see take_lock in deploy/despachar.sh; keep both in
# step), so a deploy never runs while this writes .env and caches the config.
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
fail_takeover_busy() { # <exit code> <message>
    if [ -n "$(find "$LOCK_DIR/takeover" -maxdepth 0 -type d -mmin +"$TAKEOVER_MAX_MINUTES" 2>/dev/null)" ]; then
        printf 'removing a stale takeover mark (older than %s minutes): the next run can take the lock\n' "$TAKEOVER_MAX_MINUTES" >&2
        rmdir "$LOCK_DIR/takeover" 2>/dev/null || true
    fi
    fail "$1" "$2"
}

# Only a lock this run still owns: its pid file, then the folder.
release_lock() {
    if [ "$(lock_owner)" = "$$" ]; then
        rm -f "$LOCK_DIR/pid"
        rmdir "$LOCK_DIR" 2>/dev/null || true
    fi
}

busy='a deploy is running (lock: storage/despachar.lock): nothing written, try again in a few minutes'
mkdir -p "$(dirname "$LOCK_DIR")"
if mkdir "$LOCK_DIR" 2>/dev/null; then
    printf '%s\n' "$$" >"$LOCK_DIR/pid" || {
        rmdir "$LOCK_DIR"
        fail 75 "$busy"
    }
else
    owner="$(lock_owner)"
    reason="$(lock_stale_reason "$owner")" || fail 75 "$busy"
    mkdir "$LOCK_DIR/takeover" 2>/dev/null || fail_takeover_busy 75 "$busy"
    if [ "$(lock_owner)" != "$owner" ] || ! printf '%s\n' "$$" >"$LOCK_DIR/pid"; then
        rmdir "$LOCK_DIR/takeover"
        fail 75 "$busy"
    fi
    rmdir "$LOCK_DIR/takeover"
    printf 'took over a stale lock (%s)\n' "$reason" >&2
fi
# Only once this run owns the lock: a refused run must not release someone else's.
trap 'cleanup_tmp; release_lock' EXIT

# -s: no echo. -p prints the prompt only when the input is a terminal.
value=''
again=''
IFS= read -rs -p "Value for $key (hidden): " value || true
if [ -t 0 ]; then
    printf '\n' >&2
fi
IFS= read -rs -p 'Type it again: ' again || true
if [ -t 0 ]; then
    printf '\n' >&2
fi

[ -n "$value" ] || fail 65 'empty value: nothing written'
[ "$value" = "$again" ] || fail 65 'the two values differ: nothing written'
if [[ $value =~ [[:cntrl:]] ]]; then
    fail 65 'the value has control characters: nothing written'
fi

KEYS=("$key")
VALUE[$key]="$value"
unset value again

# While this run waited for the value, another run may have taken the lock over (its pid file
# names that run now): then this one writes nothing more.
own_lock_or_fail() { # <message>
    [ "$(lock_owner)" = "$$" ] || fail 75 "$1"
}

own_lock_or_fail "$busy"
write_env "$ENV_FILE"
status="${STATUS[$key]}"

# A revert puts env.previous back as .env: it must hold the secret too.
if [ -f "$ENV_PREVIOUS" ]; then
    own_lock_or_fail "a deploy took the lock (storage/despachar.lock): $key set in .env but not in $ENV_PREVIOUS, run this again once it ends"
    write_env "$ENV_PREVIOUS"
fi

printf '%s: %s\n' "$key" "$status"

"$PHP" artisan config:cache
