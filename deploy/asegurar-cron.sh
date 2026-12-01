#!/usr/bin/env bash
#
# asegurar-cron.sh <oficina> <carpeta_app> "<cron line without marker>"
#
# Runs ON THE SERVER, from deploy/despachar.sh after a deploy. The cPanel account has ONE
# crontab shared by several apps, so this script only ever adds or replaces the line that
# ends in "# oficina:<oficina>" (common step of the offices hub, 20261201-cron-automatico):
#
# - It never deletes or edits another line: MAILTO=, SHELL=, blank lines, comments and the
#   other apps' lines stay byte for byte and in the same order.
# - Adopt: an unmarked, uncommented line that runs schedule:run in "cd <carpeta_app> " is this
#   app's old hand-made line; it is replaced by the marked one in its place (a second line
#   would run the scheduler twice). Extra copies of the app's line are dropped.
# - Idempotent: when nothing would change it prints "cron: ya estaba" and writes nothing.
# - Before any change, the full crontab goes to ~/respaldos/crontab/AAAA-MM-DD_HHMMSS_<oficina>.txt
#   (folder 700, file 600); the latest 30 backups of this office are kept, never another's.
# - After writing it reads the crontab back: every line it does not own must be identical
#   and in the same order, and the wanted line must be there exactly once. Otherwise it
#   restores the backup with `crontab <backup>` and fails.
# - One deploy at a time: flock -w 120 on ~/respaldos/crontab/.lock or, without flock, a
#   mkdir lock on ~/respaldos/crontab/.lock.d with the same wait (one older than 10 minutes
#   was left by a run that died). The lock is always released on exit.
# - It never prints the crontab: only "cron: …" status lines. When `crontab -l` or a write
#   fails, the message ends with "(<reason>)": the first line of crontab's stderr only,
#   without control characters, at most 200 characters. stdout of `crontab -l` (the table)
#   is never printed.
# - The deploy key runs this without a pty and maybe with a minimal environment (CageFS):
#   when PATH lacks /usr/bin, /usr/local/bin:/usr/bin:/bin is appended. crontab is
#   CRONTAB_BIN when set, else `command -v crontab`, else the first executable of
#   /usr/bin/crontab, /bin/crontab and /usr/local/bin/crontab; "cron: usando <path>" goes to
#   stderr once. With none it fails with "cron: no se encontró crontab (PATH=<PATH>)".
#
# Exit codes: 0 done (or nothing to do), 1 failed (no crontab found, write or check failed;
# the backup was restored when it had written), 64 bad arguments, 69 crontab unreadable,
# nothing changed (`crontab -l` failed with something other than "no crontab"; nothing was
# written and no backup was made), 75 lock not taken. Through the restricted deploy key of
# this cPanel account `crontab -l` answers "Invalid argument" (deploy run 46718307070), so
# despachar.sh only warns on 69 and lets the heartbeat prove the scheduler runs.
#
# Overrides, for tests only: HOME, CRONTAB_BIN (the crontab to use), CRONTAB_NAME (the
# name looked up on PATH, default crontab), CRONTAB_FALLBACKS (space-separated fixed paths,
# default above), FLOCK_BIN (default flock) and CRON_LOCK_WAIT (seconds, default 120).

set -euo pipefail
export LC_ALL=C

case ":${PATH:-}:" in
    *:/usr/bin:*) ;;
    *) export PATH="${PATH:+$PATH:}/usr/local/bin:/usr/bin:/bin" ;;
esac

FLOCK_BIN="${FLOCK_BIN:-flock}"
LOCK_WAIT="${CRON_LOCK_WAIT:-120}"
KEEP=30

fail() { # <exit code> <message>
    printf '%s\n' "$2" >&2
    exit "$1"
}

# The first line of a file of crontab's stderr, without control characters, at most 200
# characters. Only ever stderr: stdout of `crontab -l` is the table.
reason_of() { # <file>
    { head -n 1 -- "$1" 2>/dev/null || true; } | tr -d '\000-\037\177' | cut -c1-200
}

# With the reason in parentheses when there is one.
with_reason() { # <message> <stderr file>
    local reason
    reason="$(reason_of "$2")"
    printf '%s%s' "$1" "${reason:+ ($reason)}"
}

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

[ "$#" -eq 3 ] || fail 64 'usage: asegurar-cron.sh <oficina> <carpeta_app> "<cron line without marker>"'

owner="$1"
folder="$2"
line="$3"
cr=$'\r'
nl=$'\n'

[[ "$owner" =~ ^[a-z0-9-]+$ ]] || fail 64 "cron: invalid office id"
# A drive letter only shows up when the tests run on Windows.
[[ "$folder" == /* || "$folder" =~ ^[A-Za-z]:/ ]] || fail 64 "cron: the app folder must be an absolute path"
[ -n "$line" ] || fail 64 "cron: empty cron line"
case "$folder$line" in
    *"$nl"* | *"$cr"*) fail 64 "cron: the folder and the line must be one line, without CR" ;;
esac
case "$line" in
    *'# oficina:'*) fail 64 "cron: pass the line without its marker" ;;
esac

marker="# oficina:${owner}"
want="${line} ${marker}"

# Before any folder or lock is made: without crontab nothing can be done.
CRONTAB_BIN="$(resolve_crontab)" || fail 1 "cron: no se encontró crontab (PATH=$PATH)"
printf 'cron: usando %s\n' "$CRONTAB_BIN" >&2

dir="$HOME/respaldos/crontab"
umask 077
mkdir -p "$dir"
chmod 700 "$dir"

lock_dir=""
work=""

cleanup() {
    if [ -n "$work" ]; then
        rm -rf "$work"
    fi
    if [ -n "$lock_dir" ]; then
        rmdir "$lock_dir" 2>/dev/null || true
    fi
}
trap cleanup EXIT

if command -v "$FLOCK_BIN" >/dev/null 2>&1; then
    exec 9>"$dir/.lock"
    "$FLOCK_BIN" -w "$LOCK_WAIT" 9 || fail 75 "cron: no se pudo tomar el candado (~/respaldos/crontab/.lock)"
else
    candidate="$dir/.lock.d"
    waited=0
    until mkdir "$candidate" 2>/dev/null; do
        if [ -n "$(find "$candidate" -maxdepth 0 -type d -mmin +10 2>/dev/null)" ]; then
            printf 'cron: quitando un candado abandonado (más de 10 minutos)\n' >&2
            rmdir "$candidate" 2>/dev/null || true
            continue
        fi
        [ "$waited" -lt "$LOCK_WAIT" ] || fail 75 "cron: no se pudo tomar el candado (~/respaldos/crontab/.lock.d)"
        sleep 1
        waited=$((waited + 1))
    done
    # Set only once this run owns it, so a refused run never releases someone else's lock.
    lock_dir="$candidate"
fi

work="$(mktemp -d "$dir/.trabajo.XXXXXX")"

# Exactly the bytes `crontab -l` prints, kept in files: command substitution would drop
# trailing blank lines. "no crontab for <user>" is an empty table; any other error stops
# here, because treating it as empty would wipe the other apps' lines.
if ! "$CRONTAB_BIN" -l >"$work/before" 2>"$work/error"; then
    if grep -qi 'no crontab' "$work/error"; then
        : >"$work/before"
    else
        fail 69 "$(with_reason "cron: no se pudo leer el crontab, no se cambió nada" "$work/error")"
    fi
fi

is_mine() { # <line>: marked with this office, or its old unmarked schedule:run line
    local l="$1"
    [[ "$l" == *"$marker" ]] && return 0
    [[ "$l" =~ ^[[:space:]]*# ]] && return 1
    [[ "$l" == *'# oficina:'* ]] && return 1
    [[ "$l" == *"cd ${folder} "* && "$l" == *'schedule:run'* ]]
}

# The new table: the first owned line becomes the wanted one, in place; later owned lines go.
# Every other line is copied as it is, to the new table and to the list checked afterwards.
: >"$work/new"
: >"$work/others"
placed=0
while IFS= read -r l || [ -n "$l" ]; do
    if is_mine "$l"; then
        if [ "$placed" -eq 0 ]; then
            printf '%s\n' "$want" >>"$work/new"
            placed=1
        fi
        continue
    fi
    printf '%s\n' "$l" >>"$work/new"
    printf '%s\n' "$l" >>"$work/others"
done <"$work/before"
if [ "$placed" -eq 0 ]; then
    printf '%s\n' "$want" >>"$work/new"
fi

# Compared line by line, so a missing final newline alone is not a change.
lines_of() { # <file>
    local l
    while IFS= read -r l || [ -n "$l" ]; do
        printf '%s\n' "$l"
    done <"$1"
}
lines_of "$work/before" >"$work/before-lines"
if cmp -s "$work/before-lines" "$work/new"; then
    echo "cron: ya estaba"
    exit 0
fi

name="$(date +%Y-%m-%d_%H%M%S)_${owner}.txt"
while [ -e "$dir/$name" ]; do
    sleep 1
    name="$(date +%Y-%m-%d_%H%M%S)_${owner}.txt"
done
backup="$dir/$name"
cp "$work/before" "$backup"
chmod 600 "$backup"

restore() { # <reason>
    if "$CRONTAB_BIN" "$backup"; then
        fail 1 "cron: $1, restaurado ~/respaldos/crontab/$name"
    fi
    fail 1 "cron: $1 y no se pudo restaurar: corre a mano crontab ~/respaldos/crontab/$name"
}

"$CRONTAB_BIN" "$work/new" 2>"$work/error" \
    || restore "$(with_reason "no se pudo escribir" "$work/error")"

"$CRONTAB_BIN" -l >"$work/after" 2>"$work/error" \
    || restore "$(with_reason "verificación falló (no se pudo leer)" "$work/error")"

: >"$work/after-others"
count=0
while IFS= read -r l || [ -n "$l" ]; do
    if [ "$l" = "$want" ]; then
        count=$((count + 1))
        continue
    fi
    printf '%s\n' "$l" >>"$work/after-others"
done <"$work/after"

if [ "$count" -ne 1 ] || ! cmp -s "$work/others" "$work/after-others"; then
    restore "verificación falló"
fi

# Oldest first by name (the stamp sorts like the date); only this office's backups.
backups=("$dir"/*_"${owner}".txt)
if [ "${#backups[@]}" -gt "$KEEP" ]; then
    rm -f -- "${backups[@]:0:${#backups[@]}-KEEP}"
fi

echo "cron: línea agregada, respaldo ~/respaldos/crontab/$name"
