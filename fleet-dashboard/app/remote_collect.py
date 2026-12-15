#!/usr/bin/env python3
"""Read-only host snapshot. Sent to a Linode over SSH and executed there.

The script is fixed. It does not accept arguments, source .env files, or
print secret values. Only selected WordPress stack keys are returned.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

WWW = "/srv/rhdwp/www"
SITE_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,251}[A-Za-z0-9])?$")
ENV_KEYS = {
    "PHP_VER": "php",
    "REDIS": "redis",
    "WORDPRESS_DEBUG": "debug",
    "WP_MEMORY_LIMIT": "memory",
    "WP_MAX_MEMORY_LIMIT": "max_memory",
    "VIRTUAL_HOST": "virtual_host",
}
INSPECT_FMT = (
    "{{.Id}}\t{{.Name}}\t{{.Config.Image}}\t"
    '{{index .Config.Labels "com.docker.compose.project.working_dir"}}\t'
    '{{index .Config.Labels "com.docker.compose.service"}}\t'
    '{{index .Config.Labels "com.docker.compose.project"}}\t'
    "{{.State.Status}}"
)


def clean(value: str) -> str:
    """Drop docker's empty-label placeholder."""
    text = (value or "").strip()
    if text == "<no value>":
        return ""
    return text


def host_meta() -> dict:
    """Collect load, memory, and whether passwordless sudo is configured."""
    load = [0.0, 0.0, 0.0]
    try:
        parts = Path("/proc/loadavg").read_text(encoding="utf-8").split()
        load = [float(parts[0]), float(parts[1]), float(parts[2])]
    except (OSError, ValueError, IndexError):
        pass
    mem_total = 0
    mem_available = 0
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            key, raw = line.split(":", 1)
            kib = int(raw.strip().split()[0])
            if key == "MemTotal":
                mem_total = kib * 1024
            elif key == "MemAvailable":
                mem_available = kib * 1024
    except (OSError, ValueError, IndexError):
        pass
    uptime = 0
    try:
        uptime = int(float(Path("/proc/uptime").read_text(encoding="utf-8").split()[0]))
    except (OSError, ValueError, IndexError):
        pass
    sudo = subprocess.run(
        ["sudo", "-n", "true"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
        timeout=20,
    )
    traefik = os.path.isfile("/srv/rhdwp/rhdwpTraefik") and os.access(
        "/srv/rhdwp/rhdwpTraefik", os.X_OK
    )
    return {
        "hostname": os.uname().nodename,
        "load": load,
        "cpus": os.cpu_count() or 0,
        "mem_total": mem_total,
        "mem_available": mem_available,
        "uptime_seconds": uptime,
        "sudo_nopasswd": sudo.returncode == 0,
        "traefik_bin": traefik,
    }


def unquote(value: str) -> str:
    """Strip one pair of matching quotes for display of non-secret keys."""
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def read_public_env(path: str) -> dict:
    """Read the stack keys the dashboard shows. Other lines are ignored."""
    found = {name: "" for name in ENV_KEYS.values()}
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return found
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export ") :].strip()
        if key in ENV_KEYS:
            found[ENV_KEYS[key]] = unquote(value.strip())
    return found


def list_sites() -> list[dict]:
    """List WordPress stack directories under /srv/rhdwp/www."""
    sites = []
    try:
        names = sorted(os.listdir(WWW))
    except OSError:
        return sites
    for name in names:
        if name.startswith(".") or not SITE_RE.fullmatch(name) or ".." in name:
            continue
        path = os.path.join(WWW, name)
        if not os.path.isdir(path):
            continue
        real = os.path.realpath(path)
        if real != path:
            continue
        env = read_public_env(os.path.join(path, ".env"))
        log_path = os.path.join(path, "site_files", "wp-content", "debug.log")
        log_bytes = 0
        if os.path.isfile(log_path) and not os.path.islink(log_path):
            try:
                log_bytes = os.path.getsize(log_path)
            except OSError:
                log_bytes = 0
        sites.append(
            {
                "name": name,
                "has_stack": os.access(os.path.join(path, "rhdwpStack"), os.X_OK),
                "has_compose": os.path.isfile(os.path.join(path, "docker-compose.yml")),
                "debug_log_bytes": log_bytes,
                **env,
            }
        )
    return sites


def docker_stats() -> list[dict]:
    """Return one JSON object per running container from docker stats."""
    completed = subprocess.run(
        ["docker", "stats", "--no-stream", "--format", "{{json .}}"],
        text=True,
        capture_output=True,
        timeout=90,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr.strip() or "docker stats failed")
    rows = []
    for line in completed.stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        rows.append(json.loads(line))
    return rows


def docker_inspect() -> list[dict]:
    """Return compose labels for running containers, without environment values."""
    listed = subprocess.run(
        ["docker", "ps", "-q"],
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )
    if listed.returncode != 0:
        raise RuntimeError(listed.stderr.strip() or "docker ps failed")
    ids = [item for item in listed.stdout.split() if item]
    rows = []
    for offset in range(0, len(ids), 40):
        chunk = ids[offset : offset + 40]
        completed = subprocess.run(
            ["docker", "inspect", "--format", INSPECT_FMT, *chunk],
            text=True,
            capture_output=True,
            timeout=60,
            check=False,
        )
        if completed.returncode != 0:
            raise RuntimeError(completed.stderr.strip() or "docker inspect failed")
        for line in completed.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) < 7:
                continue
            rows.append(
                {
                    "id": parts[0],
                    "name": parts[1].lstrip("/"),
                    "image": clean(parts[2]),
                    "working_dir": clean(parts[3]).rstrip("/"),
                    "service": clean(parts[4]),
                    "project": clean(parts[5]),
                    "status": clean(parts[6]),
                }
            )
    return rows


def merge(stats_rows: list[dict], inspect_rows: list[dict]) -> list[dict]:
    """Attach stats to inspect rows. Keep stat-only rows if inspect missed them."""
    by_name = {row.get("Name", ""): row for row in stats_rows}
    by_id = {}
    for row in stats_rows:
        if row.get("ID"):
            by_id[row["ID"]] = row
        if row.get("Container"):
            by_id[row["Container"]] = row
    merged = []
    seen = set()
    for item in inspect_rows:
        stats = by_name.get(item["name"]) or by_id.get(item["id"]) or {}
        if stats:
            seen.add(id(stats))
        merged.append(
            {
                **item,
                "cpu": stats.get("CPUPerc", ""),
                "mem_usage": stats.get("MemUsage", ""),
                "mem_percent": stats.get("MemPerc", ""),
                "net_io": stats.get("NetIO", ""),
                "block_io": stats.get("BlockIO", ""),
                "pids": stats.get("PIDs", ""),
            }
        )
    for stats in stats_rows:
        if id(stats) in seen:
            continue
        merged.append(
            {
                "id": stats.get("ID") or stats.get("Container") or "",
                "name": stats.get("Name") or "",
                "image": "",
                "working_dir": "",
                "service": "",
                "project": "",
                "status": "running",
                "cpu": stats.get("CPUPerc", ""),
                "mem_usage": stats.get("MemUsage", ""),
                "mem_percent": stats.get("MemPerc", ""),
                "net_io": stats.get("NetIO", ""),
                "block_io": stats.get("BlockIO", ""),
                "pids": stats.get("PIDs", ""),
            }
        )
    return merged


def main() -> int:
    """Print one JSON object and exit."""
    meta = host_meta()
    try:
        containers = merge(docker_stats(), docker_inspect())
        sites = list_sites()
    except (OSError, RuntimeError, json.JSONDecodeError, subprocess.TimeoutExpired) as exc:
        json.dump({"ok": False, "error": str(exc), "meta": meta}, sys.stdout)
        return 1
    json.dump(
        {"ok": True, "meta": meta, "containers": containers, "sites": sites},
        sys.stdout,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
