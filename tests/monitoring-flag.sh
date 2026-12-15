#!/bin/bash
# MONITORING defaults off. rhdwpTraefik starts Prometheus, cAdvisor, and Grafana
# only when traefik/.env sets MONITORING=true. When it is off, the monitoring
# Compose project is stopped and its named volumes are kept.
set -eo pipefail

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(cd "${script_dir}/.." && pwd)
# shellcheck disable=SC1091
source "${repo_dir}/rhdwpTraefik"

fail() {
	echo "FAIL: $*" >&2
	exit 1
}

assert_enabled() {
	local raw="$1"
	local expect="$2"
	local actual
	MONITORING="$raw"
	if monitoringEnabled; then
		actual=true
	else
		actual=false
	fi
	[[ "$actual" == "$expect" ]] || fail "MONITORING=$(printf '%q' "$raw") enabled=${actual} want ${expect}"
}

unset MONITORING
if monitoringEnabled; then
	fail "unset MONITORING is treated as on"
fi

assert_enabled true true
assert_enabled TRUE true
assert_enabled True true
assert_enabled ' true ' true
assert_enabled $'true\r' true
assert_enabled '"true"' true
assert_enabled "'true'" true
assert_enabled false false
assert_enabled FALSE false
assert_enabled '' false
assert_enabled yes false
assert_enabled 1 false
assert_enabled on false
assert_enabled 'true false' false

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

printf '%s\n' 'FQDN=from-file.example' 'MONITORING=true' >"${tmp}/on.env"
MONITORING=false
FQDN=ambient.example
sourceEnvFile "${tmp}/on.env"
[[ "$MONITORING" == true ]] || fail "file MONITORING=true did not enable"
[[ "$FQDN" == from-file.example ]] || fail "sourceEnvFile dropped other keys"

printf '%s\n' 'FQDN=from-file.example' >"${tmp}/missing.env"
MONITORING=true
sourceEnvFile "${tmp}/missing.env"
[[ "$MONITORING" == false ]] || fail "missing MONITORING stayed on"
[[ "$FQDN" == from-file.example ]] || fail "missing-key file did not load"

printf '%s\n' 'MONITORING=false' >"${tmp}/off.env"
MONITORING=true
sourceEnvFile "${tmp}/off.env"
[[ "$MONITORING" == false ]] || fail "file MONITORING=false did not win"

printf '%s\n' 'MONITORING=yes' >"${tmp}/yes.env"
sourceEnvFile "${tmp}/yes.env"
[[ "$MONITORING" == false ]] || fail "MONITORING=yes was accepted"

sourceEnvFile "${tmp}/does-not-exist.env"
[[ "$MONITORING" == false ]] || fail "unreadable env file left monitoring on"

# Compose argv: up only when on, down without a volume-removal flag when off.
log="${tmp}/docker.log"
mkdir -p "${tmp}/bin" "${tmp}/root/monitoring"
printf '%s\n' 'name: monitoring' >"${tmp}/root/monitoring/docker-compose.yml"
cat >"${tmp}/bin/docker" <<'EOF'
#!/bin/bash
printf 'args:%s\n' "$*" >>"${DOCKER_LOG}"
printf 'cwd:%s\n' "$PWD" >>"${DOCKER_LOG}"
exit 0
EOF
chmod +x "${tmp}/bin/docker"
export DOCKER_LOG="$log"
export PATH="${tmp}/bin:${PATH}"
rootDir="${tmp}/root"
FQDN=host.example
GRAFANA_ADMIN_USER="admin"
sentinel='sentinel-not-a-secret'
GRAFANA_ADMIN_PASSWORD="$sentinel"

: >"$log"
startMonitoring
[[ "$(grep '^args:' "$log")" == 'args:compose -f monitoring/docker-compose.yml up -d' ]] || fail "start did not use compose up -d"
[[ "$(grep '^cwd:' "$log")" == "cwd:${rootDir}" ]] || fail "start ran outside the repo root"
if grep -Fq -- "$sentinel" "$log"; then
	fail "admin password was passed on the docker command line"
fi

: >"$log"
stopMonitoring
[[ "$(grep '^args:' "$log")" == 'args:compose -f monitoring/docker-compose.yml down --remove-orphans' ]] || fail "stop did not use compose down --remove-orphans"
[[ "$(grep '^cwd:' "$log")" == "cwd:${rootDir}" ]] || fail "stop ran outside the repo root"
if grep -Eq '^args:.*(^|[[:space:]])(-v|--volumes)([[:space:]]|$)' "$log"; then
	fail "stop asked compose to delete volumes"
fi
if grep -Fq -- "$sentinel" "$log"; then
	fail "admin password was passed on the docker command line"
fi

stop_body=$(declare -f stopMonitoring)
if [[ "$stop_body" == *' -v'* || "$stop_body" == *'--volumes'* ]]; then
	fail "stopMonitoring body removes volumes"
fi

start_body=$(awk '/^startStack\(\)/,/^}$/' "${repo_dir}/rhdwpTraefik")
[[ "$start_body" == *reconcileMonitoring* ]] || fail "startStack does not reconcile monitoring"
if [[ "$start_body" == *startMonitoring* ]]; then
	fail "startStack starts monitoring directly"
fi

expect_compose() {
	local want="$1"
	local why="$2"
	: >"$log"
	reconcileMonitoring >/dev/null
	[[ "$(grep '^args:' "$log")" == "$want" ]] || fail "$why (got $(grep '^args:' "$log" || true))"
	if grep -Eq '^args:.*(^|[[:space:]])(-v|--volumes)([[:space:]]|$)' "$log"; then
		fail "monitoring compose command removes volumes"
	fi
}

MONITORING=true
expect_compose 'args:compose -f monitoring/docker-compose.yml up -d' "MONITORING=true did not start"

MONITORING=false
expect_compose 'args:compose -f monitoring/docker-compose.yml down --remove-orphans' "MONITORING=false did not stop"

unset MONITORING
expect_compose 'args:compose -f monitoring/docker-compose.yml down --remove-orphans' "unset MONITORING did not stop"

MONITORING=TRUE
expect_compose 'args:compose -f monitoring/docker-compose.yml up -d' "MONITORING=TRUE did not start"

# writeEnv persists the normalized flag and does not print the generated password.
sudo() { :; }
envFile="${tmp}/written.env"
export serverUser=nobody
export serverGroup=nogroup
export HOSTNAME=host
export CF_API_EMAIL=ops@example.com
export CF_API_KEY=cf-test
export MG_API_KEY=mg-test
export DEV_SMTP_LOGIN=
export DEV_SMTP_PASS=
export DEV_SMTP_FROM=
export LOGLEVEL=ERROR
export DASHBOARD_AUTH=
unset GRAFANA_ADMIN_USER GRAFANA_ADMIN_PASSWORD
MONITORING=yes
# Redirect, do not use a command substitution: that runs writeEnv in a subshell
# and drops the generated password before the next assertion.
writeEnv >"${tmp}/stdout.txt"
stdout=$(<"${tmp}/stdout.txt")
[[ "$(grep '^MONITORING=' "$envFile")" == 'MONITORING=false' ]] || fail "writeEnv kept a non-true MONITORING value"
if [[ "$stdout" != Generated\ GRAFANA_ADMIN_PASSWORD\ in\ *"written.env". ]]; then
	fail "writeEnv stdout was not the generated-password notice"
fi
pass_line=$(grep '^GRAFANA_ADMIN_PASSWORD=' "$envFile")
quoted=${pass_line#GRAFANA_ADMIN_PASSWORD=}
inner=${quoted#\'}
inner=${inner%\'}
if [[ -z "$inner" || ${#inner} -lt 32 ]]; then
	fail "writeEnv did not store a generated admin password"
fi
if [[ "$stdout" == *"$inner"* ]]; then
	fail "writeEnv printed the generated admin password"
fi

saved_user=$GRAFANA_ADMIN_USER
saved_password=$GRAFANA_ADMIN_PASSWORD
MONITORING=true
writeEnv >"${tmp}/stdout.txt"
stdout=$(<"${tmp}/stdout.txt")
[[ "$(grep '^MONITORING=' "$envFile")" == 'MONITORING=true' ]] || fail "writeEnv did not persist MONITORING=true"
if [[ "$stdout" == *"$saved_password"* ]]; then
	fail "writeEnv printed an existing admin password"
fi
[[ "$GRAFANA_ADMIN_PASSWORD" == "$saved_password" ]] || fail "writeEnv replaced an existing admin password"
[[ "$GRAFANA_ADMIN_USER" == "$saved_user" ]] || fail "writeEnv replaced an existing admin user"

help_text=$(help)
[[ "$help_text" == *'MONITORING=true'* ]] || fail "help does not name MONITORING=true"
[[ "$help_text" == *'default is false'* ]] || fail "help does not state the default"

echo "ok"
