#!/usr/bin/env bash
#
# Applies deploy/env-cambios to the server's .env. deploy/deploy.sh first runs the release's copy
# with --previsualizar before HEAD moves (a refusal stops the deploy there), then applies it after
# composer install and before migrate and optimize, so `optimize` caches the new config:
#
#   bash deploy/aplicar-env.sh                                          apply
#   bash deploy/aplicar-env.sh --previsualizar <cambios> <permitidas>   only say what would change
#
# deploy/env-cambios holds the wanted non-secret `KEY=value` lines (comments with #), and
# deploy/env-permitidas the key names allowed in it, one per line. Both are versioned, so every
# change goes through a PR. Secrets never go here: the user sets them on the server with
# deploy/set-secret.sh, which sources this file for its writer.
#
# Rules:
#   - Every line is checked before .env is read. The key matches ^[A-Z][A-Z0-9_]*$ and is in
#     the allowlist; a name that looks like a secret (KEY, SECRET, PASS, TOKEN, DB_*, MAIL_*) is
#     refused even when listed; the value uses only letters, digits, `_ . , : / @ + -` and
#     spaces; no key repeats. Any bad line: exit 65 with .env untouched, and the message names
#     the line number and the key, never the value.
#   - Each key's line is replaced, or appended when missing; every other byte of .env stays.
#     A value is quoted with double quotes only when it has a space. A line that already holds
#     the value stays byte for byte, also as `KEY=value # note` (unquoted, whitespace, then #).
#   - Writes are atomic: a temp file next to .env (umask 077) with the mode of .env, then mv.
#   - Before changing anything, the current .env is saved to storage/app/deploy/env.previous
#     (mode 600). A DEPLOY_MODE=revert deploy restores it.
#   - Output: only "KEY: cambia" or "KEY: igual". Never a value, never .env.
#
# Exit codes: 64 bad usage, 65 invalid env-cambios or env-permitidas, 66 no .env to change.

set -euo pipefail
export LC_ALL=C

ENV_FILE=.env
ENV_PREVIOUS=storage/app/deploy/env.previous
KEY_PATTERN='^[A-Z][A-Z0-9_]*$'
VALUE_PATTERN='^[A-Za-z0-9_.,:/@+ -]*$'
PLAIN_PATTERN='^[A-Za-z0-9_.,:/@+-]*$'
# A .env assignment: optional `export`, the name, `=` and the spaces around it, then the value.
ASSIGNMENT_PATTERN='^([[:space:]]*(export[[:space:]]+)?([A-Za-z_][A-Za-z0-9_.]*)[[:space:]]*=[[:space:]]*)(.*)$'
# A trailing comment after an unquoted value: whitespace, then #.
COMMENT_PATTERN='[[:space:]]#'

declare -A ALLOWED=()
declare -a KEYS=()
declare -A VALUE=()
declare -A STATUS=()
CHANGED=0
TMP_FILE=''

looks_secret() { # <name>
    [[ $1 =~ (KEY|SECRET|PASS|TOKEN) || $1 =~ ^(DB|MAIL)_ ]]
}

trim() { # <text>
    local text="$1"
    text="${text#"${text%%[![:space:]]*}"}"
    printf '%s' "${text%"${text##*[![:space:]]}"}"
}

# Fills ALLOWED. Prints every bad line and returns 1 if there is any.
load_allowlist() { # <file>
    local file="$1" line name n=0 bad=0
    [ -e "$file" ] || return 0

    while IFS= read -r line || [ -n "$line" ]; do
        n=$((n + 1))
        line="${line%$'\r'}"
        name="$(trim "${line%%#*}")"
        [ -n "$name" ] || continue

        if ! [[ $name =~ $KEY_PATTERN ]]; then
            printf 'env-permitidas line %d: invalid key name\n' "$n" >&2
            bad=1
        elif looks_secret "$name"; then
            printf 'env-permitidas line %d (%s): looks like a secret, set it with deploy/set-secret.sh\n' "$n" "$name" >&2
            bad=1
        else
            ALLOWED[$name]=1
        fi
    done < "$file"

    return "$bad"
}

# Fills KEYS (in file order) and VALUE. Prints every bad line and returns 1 if there is any.
load_changes() { # <file>
    local file="$1" line key value reason n=0 bad=0
    [ -e "$file" ] || return 0

    while IFS= read -r line || [ -n "$line" ]; do
        n=$((n + 1))
        line="${line%$'\r'}"
        if [[ $line =~ ^[[:space:]]*(#|$) ]]; then
            continue
        fi

        if [[ $line != *=* ]]; then
            printf 'env-cambios line %d: expected KEY=value\n' "$n" >&2
            bad=1
            continue
        fi

        key="${line%%=*}"
        value="${line#*=}"
        if ! [[ $key =~ $KEY_PATTERN ]]; then
            printf 'env-cambios line %d: invalid key name\n' "$n" >&2
            bad=1
            continue
        fi

        if looks_secret "$key"; then
            reason='looks like a secret, set it with deploy/set-secret.sh'
        elif [ -z "${ALLOWED[$key]+x}" ]; then
            reason='not in deploy/env-permitidas'
        elif [ -n "${VALUE[$key]+x}" ]; then
            reason='duplicate key'
        elif ! [[ $value =~ $VALUE_PATTERN ]]; then
            reason='value has characters that are not allowed'
        else
            KEYS+=("$key")
            VALUE[$key]="$value"
            continue
        fi

        printf 'env-cambios line %d (%s): %s\n' "$n" "$key" "$reason" >&2
        bad=1
    done < "$file"

    return "$bad"
}

# The text after `KEY=` that dotenv reads back as <value>: bare when it is plain, double quotes
# for plain text with spaces, single quotes (no escapes there) when it has no single quote, and
# otherwise double quotes with \, " and $ escaped.
render_value() { # <value>
    local value="$1"
    if [[ $value =~ $PLAIN_PATTERN ]]; then
        printf '%s' "$value"
    elif [[ $value =~ $VALUE_PATTERN ]]; then
        printf '"%s"' "$value"
    elif [[ $value != *"'"* ]]; then
        printf "'%s'" "$value"
    else
        value="${value//\\/\\\\}"
        value="${value//\"/\\\"}"
        value="${value//\$/\\\$}"
        printf '"%s"' "$value"
    fi
}

# Whether the text after `KEY=` already holds <value>, so the line can stay byte for byte.
# An unquoted value followed by whitespace and `#` is a value with a comment: dotenv reads only
# the part before the whitespace. A quoted value must match whole.
same_value() { # <current text> <value>
    local current="$1" value="$2" bare
    [ "$current" = "$(render_value "$value")" ] && return 0
    if [[ $current != [\"\']* && $current =~ $COMMENT_PATTERN && $value =~ $PLAIN_PATTERN ]]; then
        bare="${current%%[[:space:]]#*}"
        bare="${bare%"${bare##*[![:space:]]}"}"
        [ "$bare" = "$value" ] && return 0
    fi
    [[ $value =~ $VALUE_PATTERN ]] || return 1
    [ "$current" = "\"$value\"" ] || [ "$current" = "'$value'" ]
}

# Writes to <dst> what <src> becomes with KEYS set to VALUE, and fills STATUS and CHANGED.
render_file() { # <src> <dst>
    local src="$1" dst="$2" line body cr nl eol=$'\n' last_nl=$'\n' key prefix current
    local -A seen=()

    CHANGED=0
    for key in ${KEYS[@]+"${KEYS[@]}"}; do
        STATUS[$key]=igual
    done

    {
        if [ -e "$src" ]; then
            while :; do
                if IFS= read -r line; then
                    nl=$'\n'
                elif [ -n "$line" ]; then
                    nl=''
                else
                    break
                fi

                cr=''
                body="$line"
                if [[ $body == *$'\r' ]]; then
                    cr=$'\r'
                    body="${body%$'\r'}"
                fi
                if [ -n "$nl" ]; then
                    eol="$cr$nl"
                fi
                last_nl="$nl"

                if [[ $body =~ $ASSIGNMENT_PATTERN ]] && [ -n "${VALUE[${BASH_REMATCH[3]}]+x}" ]; then
                    # Copied first: the next =~ (in same_value) resets BASH_REMATCH.
                    prefix="${BASH_REMATCH[1]}"
                    key="${BASH_REMATCH[3]}"
                    current="${BASH_REMATCH[4]}"
                    seen[$key]=1
                    if ! same_value "$current" "${VALUE[$key]}"; then
                        line="$prefix$(render_value "${VALUE[$key]}")$cr"
                        STATUS[$key]=cambia
                        CHANGED=1
                    fi
                fi

                printf '%s%s' "$line" "$nl"
                [ -n "$nl" ] || break
            done < "$src"
        fi

        for key in ${KEYS[@]+"${KEYS[@]}"}; do
            [ -z "${seen[$key]+x}" ] || continue
            if [ -z "$last_nl" ]; then
                printf '%s' "$eol"
                last_nl="$eol"
            fi
            printf '%s=%s%s' "$key" "$(render_value "${VALUE[$key]}")" "$eol"
            STATUS[$key]=cambia
            CHANGED=1
        done
    } > "$dst"
}

cleanup_tmp() {
    if [ -n "$TMP_FILE" ]; then
        rm -f "$TMP_FILE"
    fi
}

# Copies <file> atomically to <copy> with mode 600.
save_copy() { # <file> <copy>
    mkdir -p "$(dirname "$2")"
    (umask 077 && cp "$1" "$2.tmp")
    chmod 600 "$2.tmp"
    mv -f "$2.tmp" "$2"
}

# Sets KEYS to VALUE in <file> (temp file next to it, its mode kept, then mv) and fills STATUS.
# Does not touch <file> when nothing changes. With <backup>, saves the old file there first.
write_env() { # <file> [backup]
    local file="$1" backup="${2:-}"

    TMP_FILE="$(umask 077 && mktemp "$(dirname "$file")/.env.tmp.XXXXXX")"
    render_file "$file" "$TMP_FILE"

    if [ "$CHANGED" -eq 1 ]; then
        if [ -e "$file" ]; then
            chmod --reference="$file" "$TMP_FILE"
        fi
        if [ -n "$backup" ] && [ -e "$file" ]; then
            save_copy "$file" "$backup"
        fi
        mv -f "$TMP_FILE" "$file"
    else
        rm -f "$TMP_FILE"
    fi
    TMP_FILE=''
}

print_status() {
    local key
    for key in ${KEYS[@]+"${KEYS[@]}"}; do
        printf '%s: %s\n' "$key" "${STATUS[$key]}"
    done
}

usage() {
    printf 'usage: bash deploy/aplicar-env.sh [--previsualizar <env-cambios> <env-permitidas>]\n' >&2
    exit 64
}

main() {
    local cambios=deploy/env-cambios permitidas=deploy/env-permitidas preview='' bad=0

    if [ "${1:-}" = --previsualizar ]; then
        [ "$#" -eq 3 ] || usage
        preview=1
        cambios="$2"
        permitidas="$3"
    elif [ "$#" -ne 0 ]; then
        usage
    fi

    # The preview reads files the dispatcher hands over (process substitution), so it stays
    # where it was called from; applying always works from the project root.
    if [ -z "$preview" ]; then
        cd "$(dirname "${BASH_SOURCE[0]}")/.."
    fi

    load_allowlist "$permitidas" || bad=1
    load_changes "$cambios" || bad=1
    if [ "$bad" -ne 0 ]; then
        exit 65
    fi

    if [ "${#KEYS[@]}" -eq 0 ]; then
        echo 'env-cambios: nothing to apply'
        exit 0
    fi

    if ! [ -f "$ENV_FILE" ]; then
        printf 'no .env here: create it before applying env-cambios\n' >&2
        exit 66
    fi

    if [ -n "$preview" ]; then
        render_file "$ENV_FILE" /dev/null
    else
        trap cleanup_tmp EXIT
        write_env "$ENV_FILE" "$ENV_PREVIOUS"
    fi

    print_status
}

# Sourced by deploy/set-secret.sh for its writer; run, it applies env-cambios.
if [ "${BASH_SOURCE[0]}" = "$0" ]; then
    main "$@"
fi
