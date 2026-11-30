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
#                                          migrations.
#   DEPLOY_CONFIRM=later                   Do not write storage/app/deploy/commit at the end. The
#                                          dispatcher's `desplegar` sets it: the workflow runs
#                                          `confirmar` only after its checks pass.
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
# The .env: after composer install and before migrate and optimize (so `optimize` caches the new
# config), deploy/aplicar-env.sh applies deploy/env-cambios through the deploy/env-permitidas
# allowlist and prints only key names. A revert instead puts env.previous back. Secrets never
# pass through here: the user sets them with deploy/set-secret.sh.
#
# COMPOSER_BIN is used instead of COMPOSER because Composer reads the COMPOSER variable
# as the name of the composer.json file.
#
# Project choices:
#   - No `storage:link`: the app never uses the `public` disk.
#   - No `queue:restart`: the app queues no jobs.

set -euo pipefail

# Always work from the project root, wherever the script is called from.
cd "$(dirname "${BASH_SOURCE[0]}")/.."

PHP="${PHP:-php}"
COMPOSER_BIN="${COMPOSER_BIN:-composer}"

MODE="${DEPLOY_MODE:-}"

log() {
    printf '\n==> %s\n' "$1"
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

bring_up() {
    log "Bringing the application back up"
    "$PHP" artisan up || true
}

# On the first install there is no vendor/ yet, so maintenance mode is not available.
if [ -f vendor/autoload.php ]; then
    log "Entering maintenance mode"
    "$PHP" artisan down --retry=60
fi

# Whatever happens from here on, the site must not stay in maintenance mode.
trap bring_up EXIT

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
else
    log "Fast-forwarding to $target"
    git merge --ff-only "$target"
fi

log "Installing PHP dependencies"
# shellcheck disable=SC2086 # COMPOSER_BIN may be "php composer.phar" on purpose.
$COMPOSER_BIN install --no-dev --optimize-autoloader --no-interaction

if [ "$MODE" = revert ]; then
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
    log "Applying deploy/env-cambios"
    bash deploy/aplicar-env.sh
fi

# One migrate covers the four databases (app, maestros, cartera and ventas): each migration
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
bring_up

log "Deploy finished"
