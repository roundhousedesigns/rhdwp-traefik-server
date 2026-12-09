#!/usr/bin/env bash
# Run WP-Cron for a single RHDWP WordPress stack via WP-CLI (in-network).
# Avoids public HTTPS /wp-cron.php, which Cloudflare often blocks from origin.
#
# Usage: rhdwpSiteCron.sh /srv/rhdwp/www/example.com
set -euo pipefail

sitePath=${1:-}
if [[ -z "$sitePath" || ! -d "$sitePath" ]]; then
	echo "Usage: $0 /path/to/www/site.example.com" >&2
	exit 1
fi

if [[ ! -f "${sitePath}/docker-compose.yml" ]]; then
	echo "No docker-compose.yml in ${sitePath}; skipping." >&2
	exit 0
fi

lockDir="${sitePath}/private"
mkdir -p "$lockDir"
lockFile="${lockDir}/rhdwp-site-cron.lock"

exec 9>"$lockFile"
if ! flock -n 9; then
	exit 0
fi

cd "$sitePath"

# Skip quietly if the wp service is not running.
if ! docker compose ps --status running -q wp 2>/dev/null | grep -q .; then
	exit 0
fi

# --no-deps: do not recreate/start mysql/wp just to run cron.
docker compose run --rm --no-deps wp-cli wp cron event run --due-now
