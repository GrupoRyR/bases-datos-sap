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
#
# Just before HEAD moves, the old HEAD goes to storage/app/deploy/previous (the release that
# `revertir` may go back to). When it finishes, the new HEAD goes to storage/app/deploy/commit.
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
if [ "$current" != "$target" ]; then
    mkdir -p storage/app/deploy
    printf '%s\n' "$current" > storage/app/deploy/previous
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

# One migrate covers the four databases (app, maestros, cartera and ventas): each migration
# declares its own connection. The databases themselves are created beforehand in cPanel.
log "Running database migrations"
"$PHP" artisan migrate --force

log "Caching config, routes, views and events"
"$PHP" artisan optimize

# The robot asks the app which commit runs here (POST /api/robot/v1/version) and only
# updates itself to that commit: the server always goes first.
log "Recording the deployed commit"
mkdir -p storage/app/deploy
git rev-parse HEAD > storage/app/deploy/commit

trap - EXIT
bring_up

log "Deploy finished"
