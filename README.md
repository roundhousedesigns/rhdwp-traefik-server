Traefik for the RHDWP Docker stack.
---
Traefik-routed environment with LetsEncrypt support.

- Run `rhdwpStart` to run quick setup and start the main traefik server stack. Also used to rebuild config files, though that's rarely necessary anymore.

- To spin up a new site, use: `./utils/newsite.sh [sitename]` from the `www` directory

## Monitoring

`rhdwpTraefik` starts the `monitoring/` Compose project after Traefik is up and stops it without deleting volumes.

- Grafana is at `https://<host FQDN>` and requires a login. Anonymous access is off. `GRAFANA_ADMIN_USER` (default `admin`) and `GRAFANA_ADMIN_PASSWORD` live in `traefik/.env`. The password is generated the first time that file is written and stored in shell quotes, so a restart keeps spaces and quotation marks. Grafana stores that password only when it creates the admin user. The next `rhdwpTraefik` run resets user id 1 from the current file and sets the login to `GRAFANA_ADMIN_USER`. Recent failed sign-ins do not keep rejecting that password.
- Provisioned boards: Mission control (the home dashboard), Traffic by site, Errors and latency, Containers, and RHDWP Traefik. They use the Prometheus datasource uid `prometheus`. On startup Grafana drops any older Prometheus datasource and creates that uid again, because a later edit of the uid does not replace the one already stored.
- Prometheus (`127.0.0.1:9090`), cAdvisor (`127.0.0.1:8083`), and Traefik's Prometheus entrypoint (`127.0.0.1:8082`) listen on localhost only. Retention is 7 days.

## Fleet dashboard

The console at `https://dash.roundhouse-designs.com` is not in this repository. The app is `roundhousedesigns/rhdwp-fleet-dashboard`. On rhdev the checkout is `/srv/rhdwp-fleet-dashboard`, and `/srv/rhdwp/www/dash.roundhouse-designs.com/docker-compose.yml` is a symlink to that checkout's compose file. Sign-in uses `DASH_USER` and `DASH_PASSWORD` in that site directory's `.env` (mode 600, not in git).
