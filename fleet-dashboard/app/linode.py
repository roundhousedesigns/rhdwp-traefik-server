"""List Linodes tagged dockerized. The API token is never logged."""

from __future__ import annotations

import configparser
import json
import os
import threading
import time
import urllib.error
import urllib.request

from app.sshutil import domain, fqdn_for
from app.validate import valid_label

_API = "https://api.linode.com/v4/linode/instances"
_CACHE_LOCK = threading.Lock()
_cache_lock_time = 0.0
_cache_hosts: list[dict] | None = None
_cache_error: str | None = None


def _token() -> str:
    path = os.environ.get("LINODE_CLI_CONFIG", os.path.expanduser("~/.config/linode-cli"))
    parser = configparser.ConfigParser(interpolation=None)
    read = parser.read(path)
    if not read:
        raise RuntimeError("Linode CLI config is not readable")
    user = parser.get("DEFAULT", "default-user", fallback="").strip()
    if not user or not parser.has_section(user) or not parser.has_option(user, "token"):
        raise RuntimeError("Linode CLI config is missing a token")
    token = parser.get(user, "token").strip()
    if not token:
        raise RuntimeError("Linode CLI config is missing a token")
    return token


def _get(token: str, page: int) -> dict:
    url = f"{_API}?page={page}&page_size=100"
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Linode API HTTP {exc.code}") from None
    except urllib.error.URLError:
        raise RuntimeError("Linode API unreachable") from None
    except json.JSONDecodeError:
        raise RuntimeError("Linode API returned invalid JSON") from None


def _summarize(item: dict) -> dict | None:
    label = str(item.get("label") or "")
    if not valid_label(label):
        return None
    if "dockerized" not in (item.get("tags") or []):
        return None
    return {
        "id": item.get("id"),
        "label": label,
        "fqdn": fqdn_for(label),
        "status": item.get("status") or "",
        "region": item.get("region") or "",
        "type": item.get("type") or "",
        "ipv4": list(item.get("ipv4") or []),
    }


def fetch_dockerized() -> list[dict]:
    """Return every Linode tagged dockerized, sorted by label."""
    token = _token()
    found: list[dict] = []
    page = 1
    pages = 1
    while page <= pages and page <= 20:
        payload = _get(token, page)
        pages = int(payload.get("pages") or 1)
        for item in payload.get("data") or []:
            summary = _summarize(item)
            if summary:
                found.append(summary)
        page += 1
    found.sort(key=lambda host: host["label"])
    return found


def dockerized_hosts(max_age: float = 45) -> tuple[list[dict], str | None]:
    """Return cached Linodes. On failure, keep the last good list and report why."""
    global _cache_lock_time, _cache_hosts, _cache_error
    with _CACHE_LOCK:
        now = time.time()
        if _cache_hosts is not None and now - _cache_lock_time < max_age:
            return list(_cache_hosts), _cache_error
    try:
        hosts = fetch_dockerized()
    except RuntimeError as exc:
        with _CACHE_LOCK:
            _cache_error = str(exc)
            if _cache_hosts is not None:
                return list(_cache_hosts), _cache_error
            return [], _cache_error
    with _CACHE_LOCK:
        _cache_hosts = hosts
        _cache_error = None
        _cache_lock_time = time.time()
        return list(hosts), None


def require_host(label: str) -> dict:
    """Return one dockerized Linode or raise KeyError."""
    hosts, error = dockerized_hosts()
    for host in hosts:
        if host["label"] == label:
            return host
    if error and not hosts:
        raise RuntimeError(error)
    raise KeyError(label)


def domain_name() -> str:
    """Expose the configured DNS suffix for diagnostics."""
    return domain()
