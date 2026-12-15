"""Allowlists for hosts, sites, env files, and Traefik flags."""

from __future__ import annotations

import re

LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$")
SITE_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,251}[A-Za-z0-9])?$")
DOMAIN_RE = re.compile(r"^[a-z0-9.-]{1,253}$")
PHP_RE = re.compile(r"^[0-9]+\.[0-9]+$")
MEM_RE = re.compile(r"^[1-9][0-9]{0,4}[KMG]$")
ENV_KEY_RE = re.compile(r"^[A-Z_][A-Z0-9_]*$")
UNQUOTED_RE = re.compile(r"^[A-Za-z0-9_./:@%+,-]*$")
ADMINER_RE = re.compile(r"^[a-z0-9]{1,64}$")
LOG_LEVELS = ("DEBUG", "PANIC", "FATAL", "ERROR", "WARN", "INFO")

# rhdwpStack sources .env. Reject substitutions and statement separators.
_MAX_ENV_BYTES = 131072


def valid_label(label: str) -> bool:
    """Return True when label is safe to use as a Linode SSH name."""
    return bool(LABEL_RE.fullmatch(label or ""))


def valid_site(site: str) -> bool:
    """Return True when site is a single www directory name."""
    return bool(SITE_RE.fullmatch(site or "")) and ".." not in site and not site.startswith(".")


def valid_domain(domain: str) -> bool:
    """Return True when domain is a DNS suffix, not a URL."""
    return bool(DOMAIN_RE.fullmatch(domain or "")) and ".." not in domain


def valid_php(version: str) -> bool:
    """Return True for a PHP_VER value such as 8.3."""
    return bool(PHP_RE.fullmatch(version or ""))


def valid_memory(limit: str, maximum: str) -> bool:
    """Return True for WP memory values accepted by rhdwpStack -m."""
    return bool(MEM_RE.fullmatch(limit or "") and MEM_RE.fullmatch(maximum or ""))


def validate_env_text(text: str) -> None:
    """Reject .env text that would execute when rhdwpStack sources it.

    Raises ValueError with a short reason. Quoted passwords are allowed.
    Command substitution, statement breaks, and multiline quotes are not.
    """
    if not isinstance(text, str):
        raise ValueError(".env must be text")
    raw = text.encode("utf-8")
    if len(raw) > _MAX_ENV_BYTES:
        raise ValueError(".env is larger than 128KB")
    if b"\x00" in raw:
        raise ValueError(".env contains a NUL byte")
    if "`" in text or "$(" in text or "${" in text:
        raise ValueError(".env contains command or parameter substitution")
    for number, line in enumerate(text.splitlines(), start=1):
        if line.endswith("\\"):
            raise ValueError(f"line {number} uses a line continuation")
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("export "):
            stripped = stripped[len("export ") :].lstrip()
        if "=" not in stripped:
            raise ValueError(f"line {number} is not KEY=VALUE")
        key, value = stripped.split("=", 1)
        if not ENV_KEY_RE.fullmatch(key):
            raise ValueError(f"line {number} has an invalid name")
        _validate_env_value(number, value)


def _validate_env_value(number: int, value: str) -> None:
    if value == "":
        return
    if value.startswith('"'):
        _validate_double_quoted(number, value)
        return
    if value.startswith("'"):
        if len(value) < 2 or not value.endswith("'") or "'" in value[1:-1]:
            raise ValueError(f"line {number} has a broken single-quoted value")
        return
    if not UNQUOTED_RE.fullmatch(value):
        raise ValueError(f"line {number} has an unsafe unquoted value")


def _validate_double_quoted(number: int, value: str) -> None:
    if len(value) < 2 or not value.endswith('"'):
        raise ValueError(f"line {number} has a broken double-quoted value")
    body = value[1:-1]
    index = 0
    while index < len(body):
        char = body[index]
        if char == "\\":
            if index + 1 >= len(body):
                raise ValueError(f"line {number} has a dangling escape")
            index += 2
            continue
        if char == '"':
            raise ValueError(f"line {number} has an unescaped quote")
        if char == "$":
            raise ValueError(f"line {number} has an unescaped dollar sign")
        index += 1


def traefik_args(flags: dict) -> list[str]:
    """Build rhdwpTraefik start flags from a JSON object.

    Stop is always -k and is not produced here. Creating sites (-n/-N),
    freshening every stack (-f), and the memory monitor (-M) are omitted.
    """
    if not isinstance(flags, dict):
        raise ValueError("flags must be an object")
    args: list[str] = []
    for key, flag in (
        ("api", "-a"),
        ("buffering", "-b"),
        ("clear_logs", "-c"),
        ("dev", "-d"),
    ):
        if flags.get(key):
            args.append(flag)
    level = flags.get("log_level") or ""
    if level:
        if level not in LOG_LEVELS:
            raise ValueError("log level is not one of DEBUG PANIC FATAL ERROR WARN INFO")
        args.extend(["-l", level])
    adminer = flags.get("adminer") or ""
    if adminer:
        if not ADMINER_RE.fullmatch(adminer):
            raise ValueError("adminer dirname must be lowercase letters and digits")
        args.extend(["-m", adminer])
    if flags.get("portainer"):
        args.append("-p")
    if flags.get("staging"):
        args.append("-s")
    return args


def format_traefik_command(operation: str, flags: dict) -> str:
    """Return the rhdwpTraefik command line for the confirmation dialog."""
    extra = " ".join(traefik_args(flags))
    start = "/srv/rhdwp/rhdwpTraefik" + (f" {extra}" if extra else "")
    if operation == "stop":
        return "/srv/rhdwp/rhdwpTraefik -k"
    if operation == "start":
        return start
    if operation == "restart":
        return f"/srv/rhdwp/rhdwpTraefik -k && {start}"
    raise ValueError("operation must be stop, start, or restart")
