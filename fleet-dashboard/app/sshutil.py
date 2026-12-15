"""SSH to fleet hosts with a fixed key and no agent forwarding."""

from __future__ import annotations

import os
import subprocess

from app.validate import valid_domain, valid_label


def domain() -> str:
    """DNS suffix appended to Linode labels. Not taken from request input."""
    value = os.environ.get("LINODE_DOMAIN", "roundhouse-designs.com").strip()
    if not valid_domain(value):
        raise RuntimeError("LINODE_DOMAIN is not a DNS name")
    return value


def fqdn_for(label: str) -> str:
    """Build the inventory hostname used by the existing Ansible setup."""
    if not valid_label(label):
        raise ValueError("invalid host label")
    return f"{label}.{domain()}"


def ssh_command(label: str) -> list[str]:
    """Return an argv that runs a remote command as gaswirth."""
    identity = os.environ.get("SSH_IDENTITY", "/home/gaswirth/.ssh/id_ed25519")
    known_hosts = os.environ.get("SSH_KNOWN_HOSTS", "/home/gaswirth/.ssh/known_hosts")
    return [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=12",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "ServerAliveInterval=15",
        "-o",
        "ServerAliveCountMax=4",
        "-o",
        f"IdentityFile={identity}",
        "-o",
        f"UserKnownHostsFile={known_hosts}",
        f"gaswirth@{fqdn_for(label)}",
    ]


def run_remote(
    label: str,
    remote_argv: list[str],
    script: str,
    timeout: int,
) -> tuple[int, str, str]:
    """Run script on stdin of a remote interpreter.

    Returns exit code, stdout, and stderr. Callers decide what to show so a
    warning on stderr cannot corrupt a JSON document on stdout.
    """
    command = ssh_command(label) + remote_argv
    try:
        completed = subprocess.run(
            command,
            input=script,
            text=True,
            errors="replace",
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout or ""
        stderr = exc.stderr or ""
        if isinstance(stdout, bytes):
            stdout = stdout.decode("utf-8", "replace")
        if isinstance(stderr, bytes):
            stderr = stderr.decode("utf-8", "replace")
        return 124, stdout, stderr + f"\nTimed out after {timeout}s."
    return completed.returncode, completed.stdout, completed.stderr


def combined_output(stdout: str, stderr: str) -> str:
    """Join stdout and stderr for an action log."""
    parts = []
    if stdout:
        parts.append(stdout.rstrip("\n"))
    if stderr:
        parts.append(stderr.rstrip("\n"))
    return "\n".join(parts)
