"""Tests for the check-environment-reachable composite action.

The real curl runs against a local server. A wrapper on PATH only swaps the target URL, so the
flags under test are the ones CI uses.

Usage:
    python3 scripts/test_check_environment_reachable.py
"""

from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
import tempfile
import textwrap
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent
ACTION_DIR = REPO_ROOT / ".github" / "actions" / "check-environment-reachable"
ACTION = (ACTION_DIR / "action.yml").read_text(encoding="utf-8")
ACTION_COMMAND = re.search(r"^ +run: (.+)$", ACTION, re.M)[1]
CHECK_SCRIPT = ACTION_DIR / "check.sh"
WORKFLOWS = REPO_ROOT / ".github" / "workflows"
PLAYWRIGHT_CONFIG = REPO_ROOT / "playwright" / "typescript" / "playwright.config.ts"

BASE_URLS = dict(
    re.findall(r"^\s*(\w+): '(https://[^']+)'", PLAYWRIGHT_CONFIG.read_text(encoding="utf-8"), re.M)
)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.requests.append((self.path, dict(self.headers)))
        self.send_response(int(self.path.strip("/").split("-")[0]))
        self.send_header("X-Probe", "secret-header")
        self.send_header("Location", "/200-redirect-target")
        body = b"secret-body"
        # A longer declared length makes curl exit non-zero although a status was received.
        extra = 100 if self.path.endswith("-truncated") else 0
        self.send_header("Content-Length", str(len(body) + extra))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class CheckEnvironmentReachableTests(unittest.TestCase):
    def setUp(self):
        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.server.requests = []
        threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        ).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_port}"

        with socket.socket() as unused:
            unused.bind(("127.0.0.1", 0))
            self.refused = f"http://127.0.0.1:{unused.getsockname()[1]}"

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.calls = self.tmp / "calls.log"
        self.sleeps = self.tmp / "sleeps.log"

    def run_check(self, target_env, *targets, **extra_env):
        """Run the action's own command with attempt N sent to targets[N-1]."""
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir(exist_ok=True)
        self.calls.write_text("", encoding="utf-8")
        self.sleeps.write_text("", encoding="utf-8")
        (self.tmp / "targets").write_text("\n".join(targets) + "\n", encoding="utf-8")
        stubs = {
            "curl": f"""\
                #!/bin/bash
                echo "$*" >> "{self.calls}"
                target=$(sed -n "$(wc -l < "{self.calls}" | tr -d ' ')p" "{self.tmp}/targets")
                exec "{shutil.which('curl')}" "${{@:1:$#-1}}" "$target"
                """,
            "sleep": f"""\
                #!/bin/bash
                echo "$1" >> "{self.sleeps}"
                """,
        }
        for name, body in stubs.items():
            stub = bin_dir / name
            stub.write_text(textwrap.dedent(body), encoding="utf-8")
            stub.chmod(0o755)
        return subprocess.run(
            ["bash", "-eo", "pipefail", "-c", ACTION_COMMAND],
            env={
                "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
                "HOME": str(self.tmp),
                "GITHUB_ACTION_PATH": str(ACTION_DIR),
                "TARGET_ENV": target_env,
                **extra_env,
            },
            capture_output=True,
            text=True,
            timeout=30,
        )

    def call_lines(self):
        return self.calls.read_text(encoding="utf-8").splitlines()

    def test_any_http_status_passes_on_the_first_attempt(self):
        for status in ("200", "302", "401", "404", "503"):
            with self.subTest(status=status):
                result = self.run_check("staging", f"{self.base}/{status}")
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(len(self.call_lines()), 1)
                self.assertNotIn("::error", result.stdout)

    def test_status_followed_by_a_broken_body_passes(self):
        result = self.run_check("staging", f"{self.base}/200-truncated")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(self.call_lines()), 1)

    def test_recovers_when_only_the_last_attempt_connects(self):
        result = self.run_check("staging", self.refused, self.refused, f"{self.base}/401")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(self.call_lines()), 3)
        self.assertNotIn("::error", result.stdout)

    def test_unreachable_fails_with_annotation_inside_the_time_budget(self):
        result = self.run_check("staging", self.refused, self.refused, self.refused)
        self.assertEqual(result.returncode, 1)
        annotations = [line for line in result.stdout.splitlines() if line.startswith("::error")]
        self.assertEqual(len(annotations), 1)
        self.assertIn(BASE_URLS["staging"], annotations[0])
        self.assertIn("Re-run the failed jobs", annotations[0])

        calls = self.call_lines()
        self.assertEqual(len(calls), 3)
        limits = [int(re.search(r"--max-time (\d+)", call)[1]) for call in calls]
        self.assertGreater(min(limits), 0, "curl treats --max-time 0 as no limit")
        pauses = [int(value) for value in self.sleeps.read_text().split()]
        self.assertLess(sum(limits) + sum(pauses), 60)

    def test_contacts_only_the_selected_environment(self):
        for target_env, url in BASE_URLS.items():
            with self.subTest(target_env=target_env):
                self.run_check(target_env, f"{self.base}/200")
                self.assertEqual(re.findall(r"https?://\S+", self.calls.read_text()), [url])

    def test_proxy_variables_are_ignored(self):
        # Going through the dead proxy would make the first attempt fail.
        result = self.run_check("staging", f"{self.base}/200", ALL_PROXY=self.refused)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(self.server.requests), 1)

    def test_redirects_are_not_followed(self):
        self.run_check("staging", f"{self.base}/302")
        self.assertEqual([path for path, _ in self.server.requests], ["/302"])

    def test_unknown_or_empty_environment_fails_without_any_request(self):
        for target_env in ("", "Staging", "https://example.com"):
            with self.subTest(target_env=target_env):
                result = self.run_check(target_env, f"{self.base}/200")
                self.assertEqual(result.returncode, 1)
                self.assertIn("::error title=Unknown environment::", result.stdout)
                self.assertEqual(self.call_lines(), [])

    def test_sends_no_credentials_and_prints_no_response_content(self):
        (self.tmp / ".curlrc").write_text('user = "user:pass"\ninclude\n', encoding="utf-8")
        (self.tmp / ".netrc").write_text(
            "machine 127.0.0.1 login user password pass\n", encoding="utf-8"
        )
        result = self.run_check("staging", f"{self.base}/401")
        self.assertEqual(len(self.server.requests), 1)
        headers = {name.lower() for name in self.server.requests[0][1]}
        self.assertTrue(headers.isdisjoint({"authorization", "cookie"}), headers)
        self.assertNotIn("secret-", result.stdout + result.stderr)


class WiringTests(unittest.TestCase):
    def test_action_passes_its_input_to_the_script(self):
        self.assertRegex(ACTION, r"(?m)^ +TARGET_ENV: \$\{\{ inputs\.env \}\}$")

    def test_urls_match_the_playwright_and_bruno_targets(self):
        script = CHECK_SCRIPT.read_text(encoding="utf-8")
        checked = dict(re.findall(r"^\s*(\w+)\) target_url=\"(\S+)\"", script, re.M))
        bruno = {
            path.stem: re.search(r"baseUrl: (\S+)", path.read_text(encoding="utf-8"))[1]
            for path in (REPO_ROOT / "bruno" / "environments").glob("*.bru")
        }
        self.assertEqual(set(checked), {"staging", "production"})
        self.assertEqual(checked, BASE_URLS)
        self.assertEqual(checked, bruno)

    def test_every_testing_job_checks_right_after_checkout(self):
        check = re.compile(
            r"uses: \./\.github/actions/check-environment-reachable\n"
            r"\s+with:\n\s+env: \$\{\{ vars\.ENV \}\}\n"
        )
        for name, job in (
            ("playwright-typescript.yml", "auth-setup"),
            ("playwright-run.yml", "run"),
            ("playwright-real-credential.yml", "test"),
            ("bruno.yml", "test"),
        ):
            with self.subTest(workflow=name):
                workflow = (WORKFLOWS / name).read_text(encoding="utf-8")
                body = re.search(rf"^  {job}:\n(.*?)(?=^  \S|\Z)", workflow, re.M | re.S)[1]
                match = check.search(body)
                self.assertIsNotNone(match, f"{name}: {job} does not run the check")
                self.assertEqual(
                    re.findall(r"^\s*(?:- )?(?:uses|run): *([^@\s]+)", body[: match.start()], re.M),
                    ["actions/checkout"],
                )


if __name__ == "__main__":
    unittest.main()
