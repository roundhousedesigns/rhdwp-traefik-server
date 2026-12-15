"""Unit tests for parsers and allowlists. No network and no SSH."""

from __future__ import annotations

import unittest

from app.collect import group_snapshot
from app.stats import (
    parse_bytes,
    parse_cpu,
    parse_mem_usage,
    parse_upgraded_packages,
    parse_upgrade_summary,
    rollup,
)
from app.validate import (
    format_traefik_command,
    traefik_args,
    valid_site,
    validate_env_text,
)


class StatsTests(unittest.TestCase):
    """docker stats and apt output."""

    def test_bytes_and_cpu(self) -> None:
        self.assertEqual(parse_bytes("12.5MiB"), int(12.5 * 1024**2))
        self.assertEqual(parse_bytes("2GiB"), 2 * 1024**3)
        self.assertIsNone(parse_bytes("nope"))
        self.assertEqual(parse_cpu("1.25%"), 1.25)
        used, limit = parse_mem_usage("1MiB / 256MiB")
        self.assertEqual(used, 1024**2)
        self.assertEqual(limit, 256 * 1024**2)

    def test_rollup(self) -> None:
        total = rollup(
            [
                {"cpu_percent": 1.5, "mem_used": 100, "pids": 2},
                {"cpu_percent": None, "mem_used": None, "pids": 1},
            ]
        )
        self.assertEqual(total["containers"], 2)
        self.assertEqual(total["cpu_percent"], 1.5)
        self.assertEqual(total["mem_used"], 100)
        self.assertEqual(total["pids"], 3)

    def test_apt_packages(self) -> None:
        output = "\n".join(
            [
                "The following packages will be upgraded:",
                "  nginx openssl",
                "  python3",
                "5 upgraded, 0 newly installed, 0 to remove and 0 not upgraded.",
            ]
        )
        self.assertEqual(parse_upgraded_packages(output), ["nginx", "openssl", "python3"])
        self.assertIn("5 upgraded", parse_upgrade_summary(output))
        self.assertEqual(parse_upgraded_packages("0 upgraded, 0 newly installed, 0 to remove and 0 not upgraded."), [])


class ValidateTests(unittest.TestCase):
    """Reject shell injection and invented Traefik flags."""

    def test_env_allows_quoted_password(self) -> None:
        validate_env_text('WORDPRESS_DB_PASSWORD="a b\\$c"\nPHP_VER=8.3\n# note\n')

    def test_env_rejects_substitution(self) -> None:
        for sample in ("FOO=$(id)\n", "FOO=`id`\n", "FOO=${PATH}\n", "FOO=bar;id\n"):
            with self.assertRaises(ValueError):
                validate_env_text(sample)

    def test_site_names(self) -> None:
        self.assertTrue(valid_site("example.com"))
        self.assertFalse(valid_site(".."))
        self.assertFalse(valid_site(".git"))
        self.assertFalse(valid_site("a/b"))

    def test_traefik_flags_are_the_script_flags(self) -> None:
        args = traefik_args(
            {
                "api": True,
                "buffering": True,
                "clear_logs": False,
                "dev": True,
                "log_level": "ERROR",
                "adminer": "abccom",
                "portainer": True,
                "staging": False,
            }
        )
        self.assertEqual(args, ["-a", "-b", "-d", "-l", "ERROR", "-m", "abccom", "-p"])
        for blocked in ("-k", "-n", "-N", "-f", "-M", "-h"):
            self.assertNotIn(blocked, args)
        self.assertEqual(format_traefik_command("stop", {}), "/srv/rhdwp/rhdwpTraefik -k")
        self.assertTrue(format_traefik_command("restart", {"api": True}).startswith("/srv/rhdwp/rhdwpTraefik -k && "))


class GroupTests(unittest.TestCase):
    """Containers land on the stack that owns their compose working directory."""

    def test_groups(self) -> None:
        snapshot = {
            "meta": {"traefik_bin": True, "sudo_nopasswd": False},
            "containers": [
                {
                    "name": "examplecom-wp-1",
                    "service": "wp",
                    "image": "wp",
                    "working_dir": "/srv/rhdwp/www/example.com",
                    "status": "running",
                    "cpu": "1.00%",
                    "mem_usage": "10MiB / 256MiB",
                    "mem_percent": "4%",
                    "net_io": "1kB / 2kB",
                    "block_io": "0B / 0B",
                    "pids": "3",
                },
                {
                    "name": "traefik",
                    "service": "traefik",
                    "image": "traefik",
                    "working_dir": "/srv/rhdwp/traefik",
                    "status": "running",
                    "cpu": "0.50%",
                    "mem_usage": "20MiB / 256MiB",
                    "mem_percent": "8%",
                    "net_io": "1kB / 2kB",
                    "block_io": "0B / 0B",
                    "pids": "1",
                },
            ],
            "sites": [
                {"name": "example.com", "has_stack": True, "php": "8.3"},
                {"name": "idle.example", "has_stack": True, "php": "8.2"},
            ],
        }
        payload = group_snapshot(snapshot, {"label": "wfm", "fqdn": "wfm.roundhouse-designs.com"})
        kinds = [group["kind"] for group in payload["groups"]]
        self.assertEqual(kinds[:2], ["traefik", "site"])
        titles = [group["title"] for group in payload["groups"]]
        self.assertIn("idle.example", titles)
        self.assertEqual(payload["rollup"]["containers"], 2)
        self.assertFalse(payload["meta"]["sudo_nopasswd"])


if __name__ == "__main__":
    unittest.main()
