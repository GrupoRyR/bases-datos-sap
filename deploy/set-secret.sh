#!/usr/bin/env bash
#
# Sets one secret in the server's .env without opening it. Only the user runs it, in their own
# SSH session on the server; deploy/despachar.sh does not offer it and never will:
#
#   ssh cartera-cpanel
#   cd ~/bases-sap && bash deploy/set-secret.sh NAME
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
# Exit codes: 64 bad usage or key name, 65 refused key or value, 66 no .env.

set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

# shellcheck source=deploy/aplicar-env.sh
. deploy/aplicar-env.sh

PHP="${PHP:-php}"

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

trap cleanup_tmp EXIT

write_env "$ENV_FILE"
status="${STATUS[$key]}"

# A revert puts env.previous back as .env: it must hold the secret too.
if [ -f "$ENV_PREVIOUS" ]; then
    write_env "$ENV_PREVIOUS"
fi

printf '%s: %s\n' "$key" "$status"

"$PHP" artisan config:cache
