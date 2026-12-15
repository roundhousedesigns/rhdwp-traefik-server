"""Group a host snapshot into Traefik, monitoring, and site stacks."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from app import remote_collect
from app.sshutil import combined_output, run_remote
from app.stats import annotate_container, rollup

_CACHE: dict[str, tuple[float, dict]] = {}
_LOCK = threading.Lock()
_COLLECTOR = Path(remote_collect.__file__).read_text(encoding="utf-8")

_TRAEFIK_NAMES = {"traefik"}
_MONITOR_NAMES = {"grafana", "prometheus", "cadvisor"}


def invalidate(label: str) -> None:
    """Drop a cached snapshot after a mutating action."""
    with _LOCK:
        _CACHE.pop(label, None)


def _kind(container: dict) -> tuple[str, str]:
    working = container.get("working_dir") or ""
    name = container.get("name") or ""
    if working.startswith("/srv/rhdwp/www/"):
        site = working[len("/srv/rhdwp/www/") :].split("/", 1)[0]
        return "site", site
    if working == "/srv/rhdwp/traefik" or name in _TRAEFIK_NAMES or "certs-dumper" in name:
        return "traefik", "traefik"
    if working == "/srv/rhdwp/monitoring" or name in _MONITOR_NAMES:
        return "monitoring", "monitoring"
    return "other", working or "unassigned"


def group_snapshot(snapshot: dict, host: dict) -> dict:
    """Turn collector JSON into the payload the dashboard renders."""
    containers = [annotate_container(row) for row in snapshot.get("containers") or []]
    sites = {site["name"]: site for site in snapshot.get("sites") or []}
    buckets: dict[tuple[str, str], list[dict]] = {}
    for container in containers:
        buckets.setdefault(_kind(container), []).append(container)
    for name in sites:
        buckets.setdefault(("site", name), [])
    if ("traefik", "traefik") not in buckets and (snapshot.get("meta") or {}).get("traefik_bin"):
        buckets[("traefik", "traefik")] = []

    groups = []
    for (kind, ident), rows in buckets.items():
        rows.sort(key=lambda item: (item.get("service") or "", item.get("name") or ""))
        title = {"traefik": "Traefik", "monitoring": "Monitoring"}.get(kind, ident)
        groups.append(
            {
                "kind": kind,
                "id": ident,
                "title": title,
                "site": sites.get(ident) if kind == "site" else None,
                "rollup": rollup(rows),
                "containers": rows,
            }
        )

    def sort_key(group: dict) -> tuple:
        order = {"traefik": 0, "monitoring": 1, "site": 2, "other": 3}
        return (order.get(group["kind"], 9), group["title"])

    groups.sort(key=sort_key)
    meta = snapshot.get("meta") or {}
    return {
        "label": host["label"],
        "fqdn": host["fqdn"],
        "id": host.get("id"),
        "status": host.get("status"),
        "region": host.get("region"),
        "type": host.get("type"),
        "ipv4": host.get("ipv4") or [],
        "meta": meta,
        "rollup": rollup(containers),
        "groups": groups,
        "warnings": snapshot.get("warnings") or "",
        "error": snapshot.get("error") or "",
        "collected_at": int(time.time()),
    }


def collect_host(host: dict, force: bool = False) -> dict:
    """SSH to one Linode and return grouped container stats."""
    label = host["label"]
    now = time.time()
    with _LOCK:
        cached = _CACHE.get(label)
        if cached and not force and now - cached[0] < 20:
            return cached[1]
    code, stdout, stderr = run_remote(label, ["python3", "-"], _COLLECTOR, timeout=120)
    snapshot: dict
    if not stdout.lstrip().startswith("{"):
        snapshot = {
            "ok": False,
            "error": combined_output(stdout, stderr) or f"SSH exited {code}",
            "containers": [],
            "sites": [],
        }
    else:
        try:
            snapshot = json.loads(stdout)
        except json.JSONDecodeError:
            snapshot = {
                "ok": False,
                "error": combined_output(stdout, stderr) or "Collector returned invalid JSON",
                "containers": [],
                "sites": [],
            }
        else:
            warning = stderr.strip()
            if warning:
                snapshot["warnings"] = warning[:4000]
            if code != 0 and snapshot.get("ok", True):
                snapshot["ok"] = False
                snapshot["error"] = warning or f"Collector exited {code}"
    if snapshot.get("ok") is False and not snapshot.get("error"):
        snapshot["error"] = "Collector failed"
    payload = group_snapshot(snapshot, host)
    if snapshot.get("ok", True) and not payload["error"]:
        with _LOCK:
            _CACHE[label] = (time.time(), payload)
    return payload
