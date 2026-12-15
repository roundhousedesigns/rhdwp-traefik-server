"""HTTP server for the fleet dashboard. Anonymous callers cannot run actions."""

from __future__ import annotations

import json
import os
import re
import urllib.parse
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from app.actions import (
    JOBS,
    PLUGIN_COMMAND,
    EXPORT_COMMAND,
    Busy,
    read_debug_log,
    read_env,
    run_apt,
    run_db_export,
    run_debug,
    run_env_save,
    run_memory,
    run_php,
    run_plugin_update,
    run_redis,
    run_salts,
    run_traefik,
)
from app.auth import Auth, cookie_value, session_cookie
from app.collect import collect_host
from app.linode import dockerized_hosts, require_host
from app.validate import (
    format_traefik_command,
    traefik_args,
    valid_label,
    valid_memory,
    valid_php,
    valid_site,
    validate_env_text,
)

STATIC = Path(__file__).resolve().parent / "static"
PUBLIC_HOST = "dash.roundhouse-designs.com"
ALLOWED_HOSTS = {PUBLIC_HOST, "localhost", "127.0.0.1"}
FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
}
SITE_ACTION = re.compile(
    r"^/api/hosts/(?P<label>[a-z0-9-]+)/sites/(?P<site>[A-Za-z0-9._-]+)/(?P<action>[a-z-]+)$"
)
HOST_ACTION = re.compile(r"^/api/hosts/(?P<label>[a-z0-9-]+)(?:/(?P<action>[a-z-]+))?$")
JOB_PATH = re.compile(r"^/api/jobs/(?P<job>[a-f0-9]{16})$")

AUTH: Auth | None = None


class Handler(BaseHTTPRequestHandler):
    """Small router. Mutating routes require a session and a typed confirm value."""

    protocol_version = "HTTP/1.0"
    server_version = "fleet-dashboard"

    def do_HEAD(self) -> None:  # noqa: N802 - stdlib handler name
        """Answer HEAD with the same headers as GET and an empty body."""
        self._suppress_body = True
        try:
            self.do_GET()
        finally:
            self._suppress_body = False

    def do_GET(self) -> None:  # noqa: N802 - stdlib handler name
        """Serve the UI, a host snapshot, or a read-only site file."""
        if not self._host_allowed():
            return
        path = urllib.parse.urlsplit(self.path).path
        if path == "/healthz":
            self._bytes(200, "text/plain; charset=utf-8", b"ok")
            return
        if path in FILES:
            self._static(path)
            return
        if path == "/api/me":
            self._me()
            return
        if path == "/api/hosts":
            self._hosts()
            return
        job = JOB_PATH.fullmatch(path)
        if job:
            self._job(job.group("job"))
            return
        match = SITE_ACTION.fullmatch(path)
        if match and match.group("action") in {"debug-log", "env"}:
            self._site_read(match.group("label"), match.group("site"), match.group("action"))
            return
        match = HOST_ACTION.fullmatch(path)
        if match and not match.group("action"):
            self._host_detail(match.group("label"))
            return
        self.reply(404, {"error": "Not found"})

    def do_POST(self) -> None:  # noqa: N802 - stdlib handler name
        """Login, logout, and confirmed actions."""
        if not self._host_allowed():
            return
        path = urllib.parse.urlsplit(self.path).path
        if path == "/api/login":
            self._login()
            return
        if path == "/api/logout":
            self._logout()
            return
        if self._guard() is None:
            return
        try:
            body = self._json()
        except ValueError as exc:
            self.reply(400, {"error": str(exc)})
            return
        try:
            if path == "/api/hosts":
                self.reply(404, {"error": "Not found"})
                return
            match = SITE_ACTION.fullmatch(path)
            if match:
                self._site_action(match.group("label"), match.group("site"), match.group("action"), body)
                return
            match = HOST_ACTION.fullmatch(path)
            if match and match.group("action") == "apt-upgrade":
                self._apt(match.group("label"), body)
                return
            if match and match.group("action") == "traefik":
                self._traefik(match.group("label"), body)
                return
        except Busy:
            self.reply(409, {"error": "Another action is already running on this host."})
            return
        except KeyError:
            self.reply(404, {"error": "That Linode is not tagged dockerized."})
            return
        except ValueError as exc:
            self.reply(400, {"error": str(exc)})
            return
        except RuntimeError as exc:
            self.reply(502, {"error": str(exc)})
            return
        self.reply(404, {"error": "Not found"})

    def _host_allowed(self) -> bool:
        host = (self.headers.get("Host") or "").split(":")[0].lower()
        if host in ALLOWED_HOSTS:
            return True
        self.reply(421, {"error": "Host is not this dashboard"})
        return False

    def _token(self) -> str:
        return cookie_value(self.headers.get("Cookie"), "fleet_session")

    def _current(self) -> dict | None:
        if AUTH is None:
            return None
        return AUTH.session(self._token())

    def _secure(self) -> bool:
        proto = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
        host = (self.headers.get("Host") or "").split(":")[0].lower()
        return proto == "https" or host == PUBLIC_HOST

    def _guard(self) -> dict | None:
        row = self._current()
        if not row or AUTH is None:
            self.reply(401, {"error": "Sign in required"})
            return None
        header = self.headers.get("X-CSRF-Token") or ""
        if not AUTH.csrf_ok(self._token(), header):
            self.reply(403, {"error": "The page session expired. Reload and try again."})
            return None
        origin = self.headers.get("Origin")
        if origin and origin != f"https://{PUBLIC_HOST}":
            self.reply(403, {"error": "Origin was rejected"})
            return None
        return row

    def _me(self) -> None:
        row = self._current()
        if not row:
            self.reply(401, {"error": "Sign in required"})
            return
        self.reply(200, {"user": row["user"], "csrf": row["csrf"]})

    def _login(self) -> None:
        if AUTH is None:
            self.reply(503, {"error": "Dashboard credentials are not configured"})
            return
        try:
            body = self._json()
        except ValueError as exc:
            self.reply(400, {"error": str(exc)})
            return
        client = (self.headers.get("CF-Connecting-IP") or self.client_address[0])[:64]
        result = AUTH.login(str(body.get("username") or ""), str(body.get("password") or ""), client)
        if result == "locked":
            self.reply(429, {"error": "Too many attempts. Wait and try again."})
            return
        if not result:
            self.reply(401, {"error": "Those credentials were not accepted."})
            return
        self.reply(
            200,
            {"ok": True, "user": result["user"], "csrf": result["csrf"]},
            cookie=session_cookie(result["token"], self._secure()),
        )

    def _logout(self) -> None:
        if AUTH is not None:
            AUTH.logout(self._token())
        self.reply(200, {"ok": True}, cookie=session_cookie("", self._secure(), clear=True))

    def _hosts(self) -> None:
        if self._guard() is None:
            return
        hosts, error = dockerized_hosts()
        self.reply(200, {"hosts": hosts, "error": error})

    def _host_detail(self, label: str) -> None:
        if self._guard() is None:
            return
        if not valid_label(label):
            self.reply(400, {"error": "Invalid host"})
            return
        try:
            host = require_host(label)
        except KeyError:
            self.reply(404, {"error": "That Linode is not tagged dockerized."})
            return
        except RuntimeError as exc:
            self.reply(502, {"error": str(exc)})
            return
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        force = query.get("refresh", ["0"])[0] == "1"
        self.reply(200, collect_host(host, force=force))

    def _apt(self, label: str, body: dict) -> None:
        self._confirm(body, label)
        host = require_host(label)
        command = "sudo apt update && sudo apt upgrade -y --show-upgraded"
        job = JOBS.start(host["label"], f"Upgrade packages on {label}", command, partial(run_apt, label))
        self._accepted(job, command)

    def _traefik(self, label: str, body: dict) -> None:
        self._confirm(body, label)
        host = require_host(label)
        operation = str(body.get("op") or "")
        flags = body.get("flags") or {}
        if not isinstance(flags, dict):
            raise ValueError("flags must be an object")
        traefik_args(flags)
        command = format_traefik_command(operation, flags)
        title = f"Traefik {operation} on {label}"
        job = JOBS.start(
            host["label"],
            title,
            command,
            partial(run_traefik, label, operation, flags),
        )
        self._accepted(job, command)

    def _site_action(self, label: str, site: str, action: str, body: dict) -> None:
        if not valid_site(site):
            raise ValueError("Invalid site")
        self._confirm(body, site)
        host = require_host(label)
        command, work = self._site_work(label, site, action, body)
        title = f"{action} {site} on {label}"
        job = JOBS.start(host["label"], title, command, work)
        self._accepted(job, command)

    def _site_work(self, label: str, site: str, action: str, body: dict):
        if action == "plugin-update":
            return PLUGIN_COMMAND, partial(run_plugin_update, label, site)
        if action == "db-export":
            return EXPORT_COMMAND, partial(run_db_export, label, site)
        if action == "memory":
            limit = str(body.get("limit") or "")
            maximum = str(body.get("maximum") or "")
            if not valid_memory(limit, maximum):
                raise ValueError("Memory values must look like 96M and 256M")
            return f"./rhdwpStack -m {limit}:{maximum}", partial(run_memory, label, site, limit, maximum)
        if action == "salts":
            return "./rhdwpStack -l", partial(run_salts, label, site)
        if action == "redis":
            enabled = body.get("enabled")
            if not isinstance(enabled, bool):
                raise ValueError("enabled must be true or false")
            value = "true" if enabled else "false"
            return f"./rhdwpStack -e REDIS={value}", partial(run_redis, label, site, enabled)
        if action == "debug":
            mode = str(body.get("mode") or "")
            if mode not in {"on", "off"}:
                raise ValueError("mode must be on or off")
            return f"./rhdwpStack -d {mode}", partial(run_debug, label, site, mode)
        if action == "php":
            version = str(body.get("version") or "")
            if not valid_php(version):
                raise ValueError("PHP version must look like 8.3")
            return f"./rhdwpStack -e PHP_VER={version}", partial(run_php, label, site, version)
        if action == "env":
            content = body.get("content")
            if not isinstance(content, str):
                raise ValueError(".env must be text")
            validate_env_text(content)
            return "write .env && ./rhdwpStack -q", partial(run_env_save, label, site, content)
        raise ValueError("Unknown action")

    def _site_read(self, label: str, site: str, action: str) -> None:
        if self._guard() is None:
            return
        if not valid_label(label) or not valid_site(site):
            self.reply(400, {"error": "Invalid host or site"})
            return
        try:
            require_host(label)
            if action == "debug-log":
                self.reply(200, read_debug_log(label, site))
                return
            self.reply(200, {"content": read_env(label, site)})
        except KeyError:
            self.reply(404, {"error": "That Linode is not tagged dockerized."})
        except ValueError as exc:
            self.reply(400, {"error": str(exc)})
        except RuntimeError as exc:
            self.reply(502, {"error": str(exc)})

    def _job(self, job_id: str) -> None:
        if self._guard() is None:
            return
        job = JOBS.get(job_id)
        if not job:
            self.reply(404, {"error": "Job not found"})
            return
        self.reply(200, job)

    def _confirm(self, body: dict, expected: str) -> None:
        if body.get("confirm") != expected:
            raise ValueError(f"Type {expected} to confirm this action")

    def _accepted(self, job: dict, command: str) -> None:
        self.reply(202, {"job_id": job["id"], "title": job["title"], "command": command})

    def _json(self) -> dict:
        length = int(self.headers.get("Content-Length") or "0")
        if length < 0 or length > 262144:
            raise ValueError("Request body is too large")
        raw = self.rfile.read(length) if length else b""
        if not raw:
            return {}
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("Request body must be JSON") from exc
        if not isinstance(payload, dict):
            raise ValueError("Request body must be a JSON object")
        return payload

    def _static(self, path: str) -> None:
        name, content_type = FILES[path]
        file_path = STATIC / name
        data = file_path.read_bytes()
        self._bytes(200, content_type, data)

    def reply(self, status: int, payload: dict, cookie: str | None = None) -> None:
        """Send a JSON response with the dashboard security headers."""
        body = json.dumps(payload).encode("utf-8")
        self._bytes(status, "application/json; charset=utf-8", body, cookie=cookie)

    def _bytes(self, status: int, content_type: str, body: bytes, cookie: str | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self'; script-src 'self'; "
            "img-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
        )
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        if not getattr(self, "_suppress_body", False):
            self.wfile.write(body)


class FleetServer(ThreadingHTTPServer):
    """Threaded server so one slow host does not block the others."""

    allow_reuse_address = True
    daemon_threads = True


def main() -> None:
    """Bind the dashboard. Refuses to start without a password."""
    global AUTH
    user = os.environ.get("DASH_USER", "").strip()
    password = os.environ.get("DASH_PASSWORD", "")
    if not user or not password:
        raise SystemExit("DASH_USER and DASH_PASSWORD are required")
    AUTH = Auth(user, password)
    bind = os.environ.get("DASH_BIND", "0.0.0.0")
    port = int(os.environ.get("DASH_PORT", "8080"))
    server = FleetServer((bind, port), Handler)
    print(f"fleet dashboard listening on {bind}:{port}", flush=True)
    server.serve_forever()
