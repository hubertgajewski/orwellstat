"""Tests for scripts/auth-state.sh and its use in the Playwright workflows.

Each test runs a copy of the script in a temporary tree, with made-up storage states.

Usage:
    python3 scripts/test_auth_state.py
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "auth-state.sh"
WORKFLOWS = REPO_ROOT / ".github" / "workflows"

KEY = "made-up-key-for-tests"
COOKIES = {"populated": "populatedsession123", "empty": "emptysession456"}


def storage_state(value: str | None) -> str:
    cookies = [
        {"name": "SelectedStyle", "value": "plain-style"},
        {"name": "PHPSESSID", "value": value},
    ]
    return json.dumps({"cookies": cookies, "origins": []})


class AuthStateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "scripts").mkdir()
        shutil.copy(SCRIPT, self.root / "scripts")
        self.package = self.root / "playwright" / "typescript"
        self.auth = self.package / ".auth"
        self.archive = self.package / "auth-state.enc"
        self.auth.mkdir(parents=True)
        self.files = {
            "populated.json": storage_state(COOKIES["populated"]),
            "empty.json": storage_state(COOKIES["empty"]),
            "metadata.json": '{"generatedAt": "2026-01-01T00:00:00.000Z"}',
        }
        for name, content in self.files.items():
            (self.auth / name).write_text(content, encoding="utf-8")

    def run_script(self, command, key=KEY, path=os.environ["PATH"]):
        env = {"PATH": path, "TMPDIR": str(self.root)}
        if key is not None:
            env["AUTH_STATE_KEY"] = key
        result = subprocess.run(
            ["bash", str(self.root / "scripts" / "auth-state.sh"), command],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if key:
            self.assertNotIn(key, result.stdout + result.stderr)
        return result

    def assert_no_cookie_values(self, text):
        for value in COOKIES.values():
            self.assertNotIn(value, text)

    def encrypt(self):
        result = self.run_script("encrypt")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_no_cookie_values(result.stdout + result.stderr)
        return self.archive.read_bytes()

    def assert_falls_back(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list(self.package.glob(".auth*")), [])
        self.assert_no_cookie_values(result.stdout + result.stderr)

    def test_round_trip_restores_every_file(self):
        # The second PATH selects the system tools, which on macOS are LibreSSL and bash 3.2.
        for path in (os.environ["PATH"], "/usr/bin:/bin"):
            with self.subTest(path=path):
                self.assertEqual(self.run_script("encrypt", path=path).returncode, 0)
                shutil.rmtree(self.auth)
                result = self.run_script("decrypt", path=path)
                self.assertEqual(result.returncode, 0, result.stderr)
                restored = {p.name: p.read_text(encoding="utf-8") for p in self.auth.iterdir()}
                self.assertEqual(restored, self.files)

    def test_archive_contains_no_readable_content(self):
        archive = self.encrypt()
        for text in (*COOKIES.values(), "PHPSESSID", "populated.json"):
            self.assertNotIn(text.encode(), archive)

    def test_missing_key_creates_no_archive(self):
        for key in (None, ""):
            with self.subTest(key=key):
                self.archive.write_bytes(b"left over")
                result = self.run_script("encrypt", key=key)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("::warning", result.stdout)
                self.assertFalse(self.archive.exists())

    def test_missing_state_file_fails_encryption(self):
        (self.auth / "empty.json").unlink()
        self.assertNotEqual(self.run_script("encrypt").returncode, 0)

    def test_unusable_archive_falls_back_without_leaving_files(self):
        archive = self.encrypt()
        cases = {
            "wrong key": (archive, "another-key"),
            "missing key": (archive, None),
            "truncated": (archive[: len(archive) // 2], KEY),
            "not encrypted": (b"garbage", KEY),
            "empty": (b"", KEY),
        }
        for name, (content, key) in cases.items():
            with self.subTest(name):
                self.auth.mkdir(exist_ok=True)
                (self.auth / "populated.json").write_text("stale", encoding="utf-8")
                self.archive.write_bytes(content)
                result = self.run_script("decrypt", key=key)
                self.assert_falls_back(result)
                self.assertIn("::warning", result.stdout)

    def test_missing_archive_falls_back(self):
        self.assert_falls_back(self.run_script("decrypt"))

    def test_mask_prints_session_cookies_only_as_mask_commands(self):
        result = self.run_script("mask", key=None)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.splitlines(), [f"::add-mask::{value}" for value in COOKIES.values()]
        )
        self.assertEqual(result.stderr, "")

    def test_mask_fails_when_there_is_no_session_cookie_to_mask(self):
        contents = {
            "no cookies": '{"cookies": [], "origins": []}',
            "empty value": storage_state(""),
            "null value": storage_state(None),
            "no value": '{"cookies": [{"name": "PHPSESSID"}], "origins": []}',
            "not JSON": "garbage",
            "missing": None,
        }
        for name, content in contents.items():
            with self.subTest(name):
                target = self.auth / "empty.json"
                target.unlink(missing_ok=True)
                if content is not None:
                    target.write_text(content, encoding="utf-8")
                result = self.run_script("mask", key=None)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("::error", result.stdout)

    def test_unknown_command_fails(self):
        self.assertNotEqual(self.run_script("").returncode, 0)


class WorkflowTests(unittest.TestCase):
    def steps(self, workflow, job):
        text = (WORKFLOWS / workflow).read_text(encoding="utf-8")
        body = re.search(rf"^  {job}:\n(.*?)(?=^  \S|\Z)", text, re.M | re.S)[1]
        return re.split(r"^      - ", body, flags=re.M)[1:]

    def index(self, steps, text):
        matches = [i for i, step in enumerate(steps) if text in step]
        self.assertEqual(len(matches), 1, f"{text!r} found in steps {matches}")
        return matches[0]

    def test_only_the_encrypted_archive_is_uploaded(self):
        for workflow in WORKFLOWS.glob("*.yml"):
            for step in re.split(r"^      - ", workflow.read_text(encoding="utf-8"), flags=re.M):
                if "actions/upload-artifact@" in step:
                    self.assertNotIn("/.auth", step, workflow.name)

        steps = self.steps("playwright-typescript.yml", "auth-setup")
        login = self.index(steps, "--project=setup")
        encrypt = self.index(steps, "auth-state.sh encrypt")
        upload = self.index(steps, "actions/upload-artifact@")
        self.assertLess(login, encrypt)
        self.assertLess(encrypt, upload)
        self.assertIn("AUTH_STATE_KEY: ${{ secrets.AUTH_STATE_KEY }}", steps[encrypt])
        self.assertIn("path: playwright/typescript/auth-state.enc\n", steps[upload])
        self.assertIn("hashFiles('playwright/typescript/auth-state.enc') != ''", steps[upload])

    def test_shards_decrypt_then_mask_before_running_tests(self):
        steps = self.steps("playwright-run.yml", "run")
        order = [
            self.index(steps, "actions/download-artifact@"),
            self.index(steps, "auth-state.sh decrypt"),
            self.index(steps, "id: validate-auth-state"),
            self.index(steps, "--project=setup"),
            self.index(steps, "auth-state.sh mask"),
            self.index(steps, "id: run-playwright-tests"),
        ]
        self.assertEqual(order, sorted(order))
        self.assertIn("path: playwright/typescript/\n", steps[order[0]])
        # Without these two, a missing artifact would fail the job instead of making it log in.
        self.assertIn("continue-on-error: true\n", steps[order[0]])
        self.assertIn("validate-auth-state.outputs.regenerate == 'true'", steps[order[3]])
        self.assertIn("AUTH_STATE_KEY: ${{ secrets.AUTH_STATE_KEY }}", steps[order[1]])
        self.assertNotIn("if:", steps[order[4]])


if __name__ == "__main__":
    unittest.main()
