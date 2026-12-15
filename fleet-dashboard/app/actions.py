"""Allowlisted fleet actions. Every remote command is a fixed script."""

from __future__ import annotations

import base64
import secrets
import threading

from app.collect import invalidate
from app.sshutil import combined_output, run_remote
from app.stats import parse_upgrade_summary, parse_upgraded_packages
from app.validate import (
    format_traefik_command,
    traefik_args,
    valid_memory,
    valid_php,
    valid_site,
    validate_env_text,
)

APT_COMMAND = "sudo apt update && sudo apt upgrade -y --show-upgraded"
PLUGIN_COMMAND = "docker compose run --rm -T wp-cli wp plugin update --all"
EXPORT_COMMAND = "docker compose run --rm -T wp-cli wp db export -"

_OUTPUT_CAP = 400_000

_SITE_PREAMBLE = r"""
set -euo pipefail
site=$1
if [[ ! "$site" =~ ^[A-Za-z0-9]([A-Za-z0-9._-]{0,251}[A-Za-z0-9])?$ ]] || [[ "$site" == *..* ]] || [[ "$site" == .* ]]; then
  echo "Invalid site name." >&2
  exit 2
fi
dir="/srv/rhdwp/www/${site}"
if [[ ! -d "$dir" ]]; then
  echo "Site directory does not exist." >&2
  exit 3
fi
real=$(readlink -f "$dir")
if [[ "$real" != "$dir" ]]; then
  echo "Refusing to operate on a symlinked stack path." >&2
  exit 3
fi
cd "$dir"
"""

_NEED_STACK = r"""
if [[ ! -x ./rhdwpStack ]]; then
  echo "rhdwpStack is not executable in this directory." >&2
  exit 3
fi
if ! sudo -n true; then
  echo "Passwordless sudo is not available, so rhdwpStack cannot run." >&2
  exit 10
fi
"""

_NEED_COMPOSE = r"""
if [[ ! -f ./docker-compose.yml ]]; then
  echo "docker-compose.yml is missing." >&2
  exit 3
fi
"""

_APT_SCRIPT = r"""
set -euo pipefail
if ! sudo -n true; then
  echo "Passwordless sudo is not available, so apt cannot run." >&2
  exit 10
fi
export DEBIAN_FRONTEND=noninteractive
sudo apt update && sudo apt upgrade -y --show-upgraded
"""

_TRAEFIK_SCRIPT = r"""
set -euo pipefail
op=$1
shift
cd /srv/rhdwp
if [[ ! -x ./rhdwpTraefik ]]; then
  echo "rhdwpTraefik is missing." >&2
  exit 3
fi
if ! sudo -n true; then
  echo "Passwordless sudo is not available, so rhdwpTraefik cannot run." >&2
  exit 10
fi
expect_value=""
for arg in "$@"; do
  if [[ -n "$expect_value" ]]; then
    case "$expect_value" in
      level)
        case "$arg" in
          DEBUG|PANIC|FATAL|ERROR|WARN|INFO) ;;
          *) echo "Rejected log level." >&2; exit 2 ;;
        esac
        ;;
      adminer)
        if [[ ! "$arg" =~ ^[a-z0-9]{1,64}$ ]]; then
          echo "Rejected adminer name." >&2
          exit 2
        fi
        ;;
    esac
    expect_value=""
    continue
  fi
  case "$arg" in
    -a|-b|-c|-d|-p|-s) ;;
    -l) expect_value=level ;;
    -m) expect_value=adminer ;;
    *) echo "Rejected flag ${arg}." >&2; exit 2 ;;
  esac
done
if [[ -n "$expect_value" ]]; then
  echo "A flag is missing its value." >&2
  exit 2
fi
if [[ "$op" == "stop" ]]; then
  ./rhdwpTraefik -k
elif [[ "$op" == "start" ]]; then
  ./rhdwpTraefik "$@"
elif [[ "$op" == "restart" ]]; then
  ./rhdwpTraefik -k
  ./rhdwpTraefik "$@"
else
  echo "Unknown Traefik operation." >&2
  exit 2
fi
"""

_PLUGIN_SCRIPT = _SITE_PREAMBLE + _NEED_COMPOSE + r"""
docker compose run --rm -T wp-cli wp plugin update --all
"""

_EXPORT_SCRIPT = _SITE_PREAMBLE + _NEED_COMPOSE + r"""
tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT
if ! docker compose run --rm -T wp-cli wp db export - >"$tmp"; then
  echo "wp db export failed." >&2
  exit 1
fi
mkdir -p extra
stamp=$(date +%Y%m%d-%H%M%S)
out="extra/db-${stamp}.sql"
mv "$tmp" "$out"
trap - EXIT
echo "EXPORT_PATH=/srv/rhdwp/www/${site}/${out}"
echo "EXPORT_BYTES=$(wc -c < "$out" | tr -d ' ')"
"""

_MEMORY_SCRIPT = _SITE_PREAMBLE + _NEED_STACK + r"""
mem=$2
if [[ ! "$mem" =~ ^[1-9][0-9]{0,4}[KMG]:[1-9][0-9]{0,4}[KMG]$ ]]; then
  echo "Memory values must look like 96M:256M." >&2
  exit 2
fi
./rhdwpStack -m "$mem"
"""

_SALTS_SCRIPT = _SITE_PREAMBLE + _NEED_STACK + r"""
./rhdwpStack -l
"""

_REDIS_SCRIPT = _SITE_PREAMBLE + _NEED_STACK + r"""
value=$2
if [[ "$value" != "true" && "$value" != "false" ]]; then
  echo "Redis must be true or false." >&2
  exit 2
fi
./rhdwpStack -e "REDIS=${value}"
"""

_DEBUG_SCRIPT = _SITE_PREAMBLE + _NEED_STACK + r"""
mode=$2
if [[ "$mode" != "on" && "$mode" != "off" ]]; then
  echo "Debug must be on or off." >&2
  exit 2
fi
./rhdwpStack -d "$mode"
"""

_PHP_SCRIPT = _SITE_PREAMBLE + _NEED_STACK + r"""
php=$2
if [[ ! "$php" =~ ^[0-9]+\.[0-9]+$ ]]; then
  echo "PHP version must look like 8.3." >&2
  exit 2
fi
./rhdwpStack -e "PHP_VER=${php}"
"""

_ENV_SCRIPT = _SITE_PREAMBLE + _NEED_STACK + r"""
payload=$2
tmp=$(mktemp "${dir}/.env.fleet.XXXXXX")
trap 'rm -f "$tmp"' EXIT
if ! printf '%s' "$payload" | base64 -d > "$tmp"; then
  echo "Could not decode the .env payload." >&2
  exit 2
fi
chmod 660 "$tmp"
mv "$tmp" "${dir}/.env"
trap - EXIT
./rhdwpStack -q
"""

_DEBUG_LOG_SCRIPT = _SITE_PREAMBLE + r"""
log="${dir}/site_files/wp-content/debug.log"
if [[ ! -e "$log" ]]; then
  echo "NO_LOG"
  exit 0
fi
if [[ -L "$log" ]]; then
  echo "Refusing to read a symlinked debug.log." >&2
  exit 3
fi
real=$(readlink -f "$log")
if [[ "$real" != "$log" ]]; then
  echo "Refusing to read a symlinked debug.log." >&2
  exit 3
fi
echo "LOG_BYTES=$(wc -c < "$log" | tr -d ' ')"
echo "__FLEET_LOG__"
tail -c 120000 "$log"
"""

_READ_ENV_SCRIPT = _SITE_PREAMBLE + r"""
file="${dir}/.env"
if [[ ! -f "$file" || -L "$file" ]]; then
  echo "No .env file in this stack." >&2
  exit 3
fi
cat "$file"
"""


class Busy(Exception):
    """One mutating action is already running on this host."""


class Jobs:
    """In-memory action log. One action per host at a time."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, dict] = {}
        self._hosts: dict[str, threading.Lock] = {}

    def start(self, label: str, title: str, command: str, fn) -> dict:
        """Run fn on a daemon thread and return the job record."""
        with self._lock:
            host_lock = self._hosts.setdefault(label, threading.Lock())
        if not host_lock.acquire(blocking=False):
            raise Busy(label)
        job_id = secrets.token_hex(8)
        job = {
            "id": job_id,
            "title": title,
            "label": label,
            "command": command,
            "output": "",
            "done": False,
            "ok": None,
            "exit_code": None,
            "packages": None,
            "export_path": "",
            "summary": "",
        }
        with self._lock:
            self._jobs[job_id] = job
            self._prune_locked()

        def runner() -> None:
            try:
                result = fn()
                output = result.get("output") or ""
                if len(output) > _OUTPUT_CAP:
                    output = output[-_OUTPUT_CAP:]
                job["output"] = f"$ {command}\n\n{output}".strip()
                job["exit_code"] = result.get("exit_code")
                job["ok"] = result.get("exit_code") == 0
                job["packages"] = result.get("packages")
                job["export_path"] = result.get("export_path") or ""
                job["summary"] = result.get("summary") or ""
            except Exception as exc:  # noqa: BLE001 - job boundary
                job["ok"] = False
                job["exit_code"] = 1
                job["output"] = f"$ {command}\n\n{exc}"
            finally:
                job["done"] = True
                host_lock.release()
                invalidate(label)

        threading.Thread(target=runner, name=f"fleet-job-{job_id}", daemon=True).start()
        return dict(job)

    def get(self, job_id: str) -> dict | None:
        """Return a copy of one job."""
        with self._lock:
            job = self._jobs.get(job_id)
            return dict(job) if job else None

    def _prune_locked(self) -> None:
        done = [item for item in self._jobs.values() if item["done"]]
        overflow = len(self._jobs) - 40
        for item in done:
            if overflow <= 0:
                break
            self._jobs.pop(item["id"], None)
            overflow -= 1


JOBS = Jobs()


def _finish(code: int, stdout: str, stderr: str) -> dict:
    text = combined_output(stdout, stderr)
    export_path = ""
    for line in stdout.splitlines():
        if line.startswith("EXPORT_PATH="):
            export_path = line.split("=", 1)[1].strip()
    return {
        "exit_code": code,
        "output": text,
        "packages": None,
        "export_path": export_path,
        "summary": "",
    }


def _bash(label: str, script: str, args: list[str], timeout: int) -> dict:
    code, stdout, stderr = run_remote(label, ["bash", "-s", "--", *args], script, timeout)
    return _finish(code, stdout, stderr)


def run_apt(label: str) -> dict:
    """Run the requested apt upgrade and parse the package list."""
    code, stdout, stderr = run_remote(label, ["bash", "-s"], _APT_SCRIPT, 1200)
    text = combined_output(stdout, stderr)
    return {
        "exit_code": code,
        "output": text,
        "packages": parse_upgraded_packages(text),
        "export_path": "",
        "summary": parse_upgrade_summary(text),
    }


def run_traefik(label: str, operation: str, flags: dict) -> dict:
    """Stop, start, or restart Traefik with optional rhdwpTraefik flags."""
    args = traefik_args(flags)
    if operation == "stop":
        args = []
    return _bash(label, _TRAEFIK_SCRIPT, [operation, *args], 600)


def run_plugin_update(label: str, site: str) -> dict:
    """Update every WordPress plugin with wp-cli."""
    if not valid_site(site):
        raise ValueError("invalid site")
    return _bash(label, _PLUGIN_SCRIPT, [site], 1200)


def run_db_export(label: str, site: str) -> dict:
    """Export the database into the stack extra/ directory."""
    if not valid_site(site):
        raise ValueError("invalid site")
    return _bash(label, _EXPORT_SCRIPT, [site], 600)


def run_memory(label: str, site: str, limit: str, maximum: str) -> dict:
    """Set both WordPress memory limits and recreate the stack."""
    if not valid_site(site) or not valid_memory(limit, maximum):
        raise ValueError("invalid memory settings")
    return _bash(label, _MEMORY_SCRIPT, [site, f"{limit}:{maximum}"], 600)


def run_salts(label: str, site: str) -> dict:
    """Shuffle WordPress salts. This logs every session out."""
    if not valid_site(site):
        raise ValueError("invalid site")
    return _bash(label, _SALTS_SCRIPT, [site], 600)


def run_redis(label: str, site: str, enabled: bool) -> dict:
    """Enable or disable Redis and rebuild the stack."""
    if not valid_site(site):
        raise ValueError("invalid site")
    value = "true" if enabled else "false"
    return _bash(label, _REDIS_SCRIPT, [site, value], 600)


def run_debug(label: str, site: str, mode: str) -> dict:
    """Turn WORDPRESS_DEBUG on or off. Off deletes debug.log."""
    if not valid_site(site) or mode not in {"on", "off"}:
        raise ValueError("invalid debug mode")
    return _bash(label, _DEBUG_SCRIPT, [site, mode], 600)


def run_php(label: str, site: str, version: str) -> dict:
    """Change PHP_VER and rebuild the stack."""
    if not valid_site(site) or not valid_php(version):
        raise ValueError("invalid PHP version")
    return _bash(label, _PHP_SCRIPT, [site, version], 600)


def run_env_save(label: str, site: str, content: str) -> dict:
    """Replace .env and quick-reload the stack."""
    if not valid_site(site):
        raise ValueError("invalid site")
    validate_env_text(content)
    payload = base64.b64encode(content.encode("utf-8")).decode("ascii")
    return _bash(label, _ENV_SCRIPT, [site, payload], 600)


def read_debug_log(label: str, site: str) -> dict:
    """Return the tail of debug.log."""
    if not valid_site(site):
        raise ValueError("invalid site")
    code, stdout, stderr = run_remote(label, ["bash", "-s", "--", site], _DEBUG_LOG_SCRIPT, 60)
    if code != 0:
        raise RuntimeError(combined_output(stdout, stderr) or "Could not read debug.log")
    if stdout.startswith("NO_LOG"):
        return {"bytes": 0, "truncated": False, "text": ""}
    marker = "__FLEET_LOG__\n"
    size = 0
    body = stdout
    if "LOG_BYTES=" in stdout and marker in stdout:
        header, body = stdout.split(marker, 1)
        for line in header.splitlines():
            if line.startswith("LOG_BYTES="):
                try:
                    size = int(line.split("=", 1)[1])
                except ValueError:
                    size = 0
    truncated = size > 120000
    return {"bytes": size, "truncated": truncated, "text": body}


def read_env(label: str, site: str) -> str:
    """Return the raw .env file for an authenticated editor."""
    if not valid_site(site):
        raise ValueError("invalid site")
    code, stdout, stderr = run_remote(label, ["bash", "-s", "--", site], _READ_ENV_SCRIPT, 30)
    if code != 0:
        raise RuntimeError(combined_output(stdout, stderr) or "Could not read .env")
    if len(stdout.encode("utf-8")) > 131072:
        raise ValueError(".env is larger than 128KB")
    return stdout


def command_for(action: str, **details: str) -> str:
    """Return the command line shown before a confirmed action."""
    if action == "apt":
        return APT_COMMAND
    if action == "traefik":
        return format_traefik_command(details["operation"], details["flags"])  # type: ignore[arg-type]
    if action == "plugin":
        return PLUGIN_COMMAND
    if action == "export":
        return EXPORT_COMMAND
    if action == "memory":
        return f"./rhdwpStack -m {details['limit']}:{details['maximum']}"
    if action == "salts":
        return "./rhdwpStack -l"
    if action == "redis":
        return f"./rhdwpStack -e REDIS={details['value']}"
    if action == "debug":
        return f"./rhdwpStack -d {details['mode']}"
    if action == "php":
        return f"./rhdwpStack -e PHP_VER={details['version']}"
    if action == "env":
        return "write .env && ./rhdwpStack -q"
    raise ValueError("unknown action")
