#!/usr/bin/env bash
## Replacement for WP Cron (fleet fallback)
##
## Prefer per-site entries in /etc/cron.d/rhdwpSites installed by rhdwpStack
## (installCron → rhdwpSiteCron.sh). This script remains as a bulk fallback that
## loops www/ and runs the same WP-CLI path — never public HTTPS wp-cron.php
## (Cloudflare often returns 403 from origin).
set -euo pipefail

runner=/srv/rhdwp/lib/rhdwpSiteCron.sh
wwwRoot=/srv/rhdwp/www

if [[ ! -x "$runner" ]]; then
	echo "Missing executable ${runner}" >&2
	exit 1
fi

for d in "${wwwRoot}"/*; do
	[[ -d "$d" ]] || continue
	[[ -f "${d}/docker-compose.yml" ]] || continue
	# Best-effort per site; do not abort the fleet loop on one failure.
	"$runner" "$d" || true
done
