#!/usr/bin/env -S uv run --no-project python
"""Tests for the version 14 -> 15 migrator.

Version 15 renames the stored session modes: `work` becomes `no-del-home` and
`explore` becomes `read`. The test builds a version 14 database holding both old
words, both new words and the NULL a session that never asked carries, runs the
migrator, and checks that only the old words moved, that the other rows kept
their bytes, and that a second run changes nothing.
"""

import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HARNESS = Path(__file__).resolve().parents[1] / "skills" / "gongga"
sys.path.insert(0, str(HARNESS))
from gongga_skill import python_command  # noqa: E402

HERE = Path(__file__).resolve().parent
MIGRATOR = HERE / "14-to-15.py"

# The part of a version 14 database the migrator touches.
SCHEMA = """
CREATE TABLE sessions (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    mode TEXT
);
"""


class FourteenToFifteen(unittest.TestCase):
    def build(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        db = home / "gongga.db"
        conn = sqlite3.connect(db)
        conn.executescript(SCHEMA)
        rows = (
            ("asked-work", "work"),
            ("asked-explore", "explore"),
            ("asked-all", "all"),
            ("asked-no-del-home", "no-del-home"),
            ("asked-read", "read"),
            ("never-asked", None),
        )
        conn.executemany(
            "INSERT INTO sessions (name, mode) VALUES (?, ?)", rows
        )
        conn.commit()
        conn.close()
        return home, db

    def modes(self, db):
        conn = sqlite3.connect(db)
        try:
            return dict(
                conn.execute("SELECT name, mode FROM sessions ORDER BY name").fetchall()
            )
        finally:
            conn.close()

    def run_migrator(self, home, db):
        result = subprocess.run(
            python_command(str(MIGRATOR), "--home", str(home), "--db", str(db)),
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_old_words_renamed(self):
        home, db = self.build()
        self.run_migrator(home, db)
        self.assertEqual(
            self.modes(db),
            {
                "asked-work": "no-del-home",
                "asked-explore": "read",
                "asked-all": "all",
                "asked-no-del-home": "no-del-home",
                "asked-read": "read",
                "never-asked": None,
            },
        )

    def test_idempotent(self):
        home, db = self.build()
        self.run_migrator(home, db)
        first = self.modes(db)
        self.run_migrator(home, db)
        self.assertEqual(first, self.modes(db), "a second run changes nothing")

    def test_missing_column_is_skipped(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        db = home / "gongga.db"
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE sessions (id INTEGER PRIMARY KEY, name TEXT)")
        conn.execute("INSERT INTO sessions (name) VALUES ('before-modes')")
        conn.commit()
        conn.close()
        self.run_migrator(home, db)
        conn = sqlite3.connect(db)
        try:
            self.assertEqual(
                conn.execute("SELECT name FROM sessions").fetchall(),
                [("before-modes",)],
            )
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
