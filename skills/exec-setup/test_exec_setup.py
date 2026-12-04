#!/usr/bin/env python3
"""Tests for `exec-setup`'s config reading and dispatch, without elevation.

    python test_exec_setup.py

`check` runs the real `setup.ps1 -Check`, which is read-only and unelevated; the
writing path is mocked, so no UAC prompt appears and no local user is made. The
temporary home stays beside this package and is removed by `TemporaryDirectory`.
"""

import json
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import _setup  # noqa: E402


CONFIG = """
[exec]
user = "gongga-selftest-does-not-exist"
password_file = "exec/password"

[exec.read]
user = "gongga-selftest-read-does-not-exist"
password_file = "exec/password-ro"

[exec.setup]
create = true
ssh = "none"
"""


def home(config=CONFIG):
    """A throwaway home carrying one config, beside this test."""
    directory = tempfile.TemporaryDirectory(dir=HERE, prefix=".home-")
    config_dir = os.path.join(directory.name, "ship", "config")
    os.makedirs(config_dir)
    with open(os.path.join(config_dir, "config.toml"), "w", encoding="utf-8", newline="\n") as stream:
        stream.write(config)
    return directory


def loaded(directory):
    with open(os.path.join(directory, "ship", "config", "config.toml"), "rb") as stream:
        return tomllib.load(stream)


class AccountTest(unittest.TestCase):
    def test_each_mode_reads_its_own_table(self):
        with home() as directory:
            config = loaded(directory)
            reading = _setup.account(config, "read", directory)
            writing = _setup.account(config, "no-del-home", directory)
        self.assertEqual(reading["user"], "gongga-selftest-read-does-not-exist")
        self.assertEqual(reading["password_file"], "exec/password-ro")
        self.assertEqual(writing["user"], "gongga-selftest-does-not-exist")
        self.assertEqual(writing["password_file"], "exec/password")
        self.assertTrue(writing["create"])

    def test_all_has_no_account(self):
        with home() as directory:
            with self.assertRaises(RuntimeError) as refused:
                _setup.account(loaded(directory), "all", directory)
        self.assertIn("server's own user", str(refused.exception))

    def test_a_table_without_create_is_not_pending(self):
        config = """
[exec]
user = "gongga-selftest-does-not-exist"
password_file = "exec/password"
"""
        with home(config) as directory:
            with self.assertRaises(RuntimeError) as pending:
                _setup.account(
                    loaded(directory), "no-del-home", directory, need_create=True
                )
        self.assertIn("create = true", str(pending.exception))

    def test_unknown_ssh_value_is_refused(self):
        config = CONFIG.replace('ssh = "none"', 'ssh = "skip"')
        with home(config) as directory:
            with self.assertRaises(RuntimeError) as refused:
                _setup.account(loaded(directory), "read", directory)
        self.assertIn("ssh", str(refused.exception))

    def test_absent_ssh_defaults_to_copy(self):
        config = CONFIG.replace('\nssh = "none"', "")
        with home(config) as directory:
            stated = _setup.account(loaded(directory), "read", directory)
        self.assertEqual(stated["ssh"], "copy")

    def test_the_shipped_config_asks_for_a_copy(self):
        path = os.path.join(HERE, "..", "..", "config", "config.toml")
        with open(path, "rb") as stream:
            config = tomllib.load(stream)
        setup = config["exec"]["setup"]
        self.assertTrue(setup["create"])
        self.assertEqual(setup["ssh"], "copy")


class DispatchTest(unittest.TestCase):
    def test_command_names_every_argument(self):
        with home() as directory:
            stated = _setup.account(loaded(directory), "read", directory)
            argv = _setup.command(stated)
        self.assertIn("setup.ps1", argv[argv.index("-File") + 1])
        self.assertEqual(argv[argv.index("-Mode") + 1], "read")
        self.assertEqual(argv[argv.index("-User") + 1], stated["user"])
        self.assertEqual(argv[argv.index("-GonggaHome") + 1], stated["home"])
        self.assertNotIn("-Check", argv)
        self.assertNotIn("-Remove", argv)

    def test_setup_refuses_without_creating_when_create_is_false(self):
        config = CONFIG.replace("create = true", "create = false")
        with home(config) as directory:
            with mock.patch.object(_setup, "_run") as run:
                with self.assertRaises(RuntimeError) as refused:
                    _setup.setup("read", directory)
        run.assert_not_called()
        self.assertIn("create = true", str(refused.exception))

    def test_setup_passes_ssh_copy_to_the_backend(self):
        config = CONFIG.replace('ssh = "none"', 'ssh = "copy"')
        with home(config) as directory:
            finished = subprocess.CompletedProcess([], 0, "", "")
            with mock.patch.object(_setup, "_run", return_value=finished) as run:
                answer = _setup.setup("read", directory)
        argv = run.call_args[0][0]
        self.assertEqual(argv[argv.index("-Ssh") + 1], "copy")
        self.assertTrue(answer["ok"])

    def test_setup_reports_the_elevated_failure_record(self):
        with home() as directory:
            os.makedirs(os.path.join(directory, "exec"))
            with open(
                os.path.join(directory, "exec", "setup-read.json.error"),
                "w",
                encoding="utf-8",
            ) as stream:
                stream.write("a test's refusal")
            finished = subprocess.CompletedProcess([], 1, "", "")
            with mock.patch.object(_setup, "_run", return_value=finished):
                with self.assertRaises(RuntimeError) as refused:
                    _setup.setup("read", directory)
        self.assertIn("a test's refusal", str(refused.exception))

    def test_other_platforms_load_but_refuse(self):
        with home() as directory:
            with mock.patch.object(_setup, "_windows", return_value=False):
                answer = _setup.check("read", directory)
                with self.assertRaises(RuntimeError) as refused:
                    _setup.setup("read", directory)
        self.assertFalse(answer["supported"])
        self.assertIn("unsupported", str(refused.exception))


class CheckTest(unittest.TestCase):
    def test_check_reports_without_changing_anything(self):
        with home() as directory:
            answer = _setup.check("read", directory)
            untouched = os.path.join(directory, "exec")
        self.assertTrue(answer["supported"])
        self.assertTrue(answer["check"])
        self.assertEqual(answer["user"], "gongga-selftest-read-does-not-exist")
        self.assertFalse(answer["user_exists"])
        self.assertFalse(answer["password_exists"])
        self.assertFalse(answer["password_usable"])
        self.assertFalse(answer["stamp_exists"])
        self.assertTrue(answer["actions"])
        self.assertFalse(os.path.exists(untouched))

    def test_check_can_plan_the_ssh_copy(self):
        config = CONFIG.replace('ssh = "none"', 'ssh = "copy"')
        with home(config) as directory:
            answer = _setup.check("read", directory)
        self.assertTrue(
            any("id_ed25519_read" in action for action in answer["actions"])
        )
        self.assertTrue(
            any("Match User" in action for action in answer["actions"])
        )

    def test_entry_prints_check_json(self):
        with home() as directory:
            finished = subprocess.run(
                [
                    sys.executable,
                    os.path.join(HERE, "__main__.py"),
                    "--mode",
                    "read",
                    "--home",
                    directory,
                    "--check",
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
            )
        self.assertEqual(finished.returncode, 0, finished.stderr)
        answer = json.loads(finished.stdout)
        self.assertTrue(answer["supported"])
        self.assertEqual(answer["mode"], "read")


if __name__ == "__main__":
    unittest.main(verbosity=2)
