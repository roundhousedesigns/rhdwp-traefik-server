# Fleet control

Authenticated console at `https://dash.roundhouse-designs.com` for Linodes tagged `dockerized`.

The running site is a Compose project on the `web` network, with the same Traefik router names as a WordPress stack (`{project}_apache` and `{project}_apache-secure`). The project directory is `/srv/rhdwp/www/dash.roundhouse-designs.com`. Its compose file is this directory's `docker-compose.yml` (www/ is gitignored, so that path is a symlink). The password lives only in that directory's `.env` (`DASH_USER`, `DASH_PASSWORD`, mode 600).

## Auth

Anonymous requests can load the sign-in page and `/healthz`. Every host list, stat snapshot, and action requires the session cookie. The cookie is HttpOnly, Secure, and SameSite=Strict. Actions also send the CSRF token from `/api/me`, and the JSON body must repeat the host label or site directory name in `confirm`.

Failed sign-ins are limited to 8 attempts per client address in 15 minutes.

## What it runs

Commands match the current `rhdwpTraefik` and `rhdwpStack` flags. The dashboard does not shell out to a free-form string.

- Packages: `sudo apt update && sudo apt upgrade -y --show-upgraded` (with `DEBIAN_FRONTEND=noninteractive` so a config prompt cannot hang). Successful output lists the upgraded packages.
- Traefik, from `/srv/rhdwp`: stop is `./rhdwpTraefik -k`. Start is `./rhdwpTraefik` plus optional `-a -b -c -d -l -m -p -s`. Restart is stop, then start. Start follows the script, which recreates the Traefik project.
- Site stack, from `/srv/rhdwp/www/<site>`:
  - `docker compose run --rm -T wp-cli wp plugin update --all`
  - `docker compose run --rm -T wp-cli wp db export -` written to `extra/db-YYYYMMDD-HHMMSS.sql`
  - `./rhdwpStack -m LIMIT:MAX`
  - `./rhdwpStack -l` (shuffle salts)
  - `./rhdwpStack -e REDIS=true|false`
  - `./rhdwpStack -d on|off` (off deletes `site_files/wp-content/debug.log`)
  - `./rhdwpStack -e PHP_VER=<version>`
  - replace `.env`, then `./rhdwpStack -q`

`.env` text is rejected when it contains command substitution or an unquoted statement separator, because `rhdwpStack` sources that file.

`rhdwpStack` and `rhdwpTraefik` call sudo before they do anything else. Only hosts where `sudo -n true` succeeds can run those actions. Plugin updates and database exports use the Docker group and do not need sudo. As of the first deploy, papabear has `gaswirth ALL=(ALL) NOPASSWD: ALL` and the other dockerized Linodes ask for a password.

## Deploy

```bash
install -d -m 755 /srv/rhdwp/www/dash.roundhouse-designs.com
ln -sfn /srv/rhdwp/fleet-dashboard/docker-compose.yml \
  /srv/rhdwp/www/dash.roundhouse-designs.com/docker-compose.yml
# write .env (mode 600) with DASH_USER and DASH_PASSWORD
docker compose -f /srv/rhdwp/www/dash.roundhouse-designs.com/docker-compose.yml \
  --project-directory /srv/rhdwp/www/dash.roundhouse-designs.com \
  up -d --build
```

The image runs as uid 1000, read-only, with the operator SSH key and Linode CLI config mounted read-only. It does not mount the Docker socket. Fleet data is collected over SSH.
