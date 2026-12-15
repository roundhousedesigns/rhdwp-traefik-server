"""Parse docker stats strings and apt upgrade output."""

from __future__ import annotations

import re

_SIZE_RE = re.compile(r"^\s*([0-9]*\.?[0-9]+)\s*([A-Za-z]*)\s*$")
_CPU_RE = re.compile(r"^\s*([0-9]*\.?[0-9]+)\s*%\s*$")
_UPGRADED_RE = re.compile(r"^(\d+)\s+upgraded\b")

_UNITS = {
    "": 1,
    "b": 1,
    "k": 1000,
    "kb": 1000,
    "m": 1000**2,
    "mb": 1000**2,
    "g": 1000**3,
    "gb": 1000**3,
    "t": 1000**4,
    "tb": 1000**4,
    "ki": 1024,
    "kib": 1024,
    "mi": 1024**2,
    "mib": 1024**2,
    "gi": 1024**3,
    "gib": 1024**3,
    "ti": 1024**4,
    "tib": 1024**4,
}


def parse_bytes(text: str) -> int | None:
    """Parse a docker size such as 12.5MiB. Return None when it is not a size."""
    if not text:
        return None
    match = _SIZE_RE.fullmatch(text.strip())
    if not match:
        return None
    number = float(match.group(1))
    unit = match.group(2).lower()
    if unit not in _UNITS:
        return None
    return int(number * _UNITS[unit])


def parse_cpu(text: str) -> float | None:
    """Parse a docker CPU percentage. Return None when the field is empty."""
    if not text:
        return None
    match = _CPU_RE.fullmatch(text.strip())
    if not match:
        return None
    return float(match.group(1))


def parse_mem_usage(text: str) -> tuple[int | None, int | None]:
    """Parse 'used / limit' from docker stats MemUsage."""
    if not text or "/" not in text:
        return None, None
    used_text, limit_text = text.split("/", 1)
    return parse_bytes(used_text), parse_bytes(limit_text)


def parse_pids(text: str) -> int:
    """Parse the PIDs column. Non-numeric values become 0."""
    try:
        return int(str(text).strip())
    except (TypeError, ValueError):
        return 0


def annotate_container(row: dict) -> dict:
    """Add numeric CPU, memory, and PID fields next to the raw docker strings."""
    used, limit = parse_mem_usage(row.get("mem_usage") or "")
    annotated = dict(row)
    annotated["cpu_percent"] = parse_cpu(row.get("cpu") or "")
    annotated["mem_used"] = used
    annotated["mem_limit"] = limit
    annotated["pids"] = parse_pids(row.get("pids") or "")
    return annotated


def rollup(containers: list[dict]) -> dict:
    """Sum container CPU, memory, and PIDs for a stack or a host."""
    cpu = 0.0
    mem = 0
    pids = 0
    for container in containers:
        if container.get("cpu_percent") is not None:
            cpu += container["cpu_percent"]
        if container.get("mem_used") is not None:
            mem += container["mem_used"]
        pids += int(container.get("pids") or 0)
    return {
        "containers": len(containers),
        "cpu_percent": round(cpu, 2),
        "mem_used": mem,
        "pids": pids,
    }


def parse_upgraded_packages(output: str) -> list[str]:
    """Return package names from apt's 'will be upgraded' section."""
    packages: list[str] = []
    capture = False
    for line in output.splitlines():
        if line.startswith("The following packages will be upgraded:"):
            capture = True
            remainder = line.split(":", 1)[1].strip()
            if remainder:
                packages.extend(remainder.split())
            continue
        if not capture:
            continue
        if line.startswith((" ", "\t")):
            packages.extend(line.split())
            continue
        capture = False
    return packages


def parse_upgrade_summary(output: str) -> str:
    """Return apt's 'N upgraded, ...' summary line, or an empty string."""
    for line in output.splitlines():
        if _UPGRADED_RE.match(line.strip()):
            return line.strip()
    return ""
