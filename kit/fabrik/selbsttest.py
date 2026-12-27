#!/usr/bin/env python3
# Kit-Datei: Formatierer und Linter des Projekts lassen sie aus.
# fmt: off
# ruff: noqa
"""Selbsttest der Datensammlung: Zusagen, die im Zielprojekt gelten müssen.

Das Gate startet ihn, sobald sich etwas unter .claude/fabrik/ ändert. Von Hand:
  python3 .claude/fabrik/selbsttest.py

Es wird nichts gesendet: Ein lokales Repo im Temp-Ordner steht für GitHub, 'gh' läuft nie, und git
darf nur lokale Pfade ansprechen. Puffer und Einstellungen dieses Rechners bleiben unberührt.
"""

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import daten  # noqa: E402
import events  # noqa: E402
import fabrik_lib as lib  # noqa: E402
import usage  # noqa: E402

SECRET = "Geheimer Auftrag"
QUOTA = {"quelle_stand": None, "fenster_5h": None, "woche": None}
PRIVATE = (0, '{"visibility":"PRIVATE"}', "")


class DataTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fabrik-selbsttest-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        env = {key: value for key, value in os.environ.items() if not key.startswith(("GIT_", "GH_", "GITHUB_"))
               and key != "CLAUDE_CODE_REMOTE"}
        env.update(HOME=str(self.tmp), FABRIK_USAGE_LOG=str(self.tmp / "usage.jsonl"),
                   FABRIK_DATEN_FILE=str(self.tmp / "daten.yml"), GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_CONFIG_NOSYSTEM="1", GIT_ALLOW_PROTOCOL="file")
        self.real, self.view, self.push_fails, self.calls = lib._run_impl, PRIVATE, False, []
        for patcher in (mock.patch.dict(os.environ, env, clear=True),
                        mock.patch.object(lib, "_run_impl", self.run_command)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.remote, self.root = self.tmp / "remote.git", self.tmp / "projekt"
        self.git("init", "-q", "--bare", str(self.remote))
        self.git("init", "-q", str(self.root))
        self.git("-C", str(self.root), "remote", "add", "origin", "https://example.com/own/probe.git")
        self.setting("an")
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.root)
        with redirect_stdout(io.StringIO()):
            daten.set_up("own/daten")
        self.buffer = events.buffer_path(self.tmp, "own/probe")
        self.head = self.remote_head()
        self.calls.clear()

    def git(self, *args):
        return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout

    def run_command(self, args, cwd=None, input_text=None, timeout=None):
        self.calls.append(list(args))
        if args[0] == "gh":
            if args[1:3] == ["repo", "view"]:
                return self.view
            if args[1:3] == ["repo", "clone"]:
                return self.real(["git", "clone", "-q", str(self.remote), args[4]], timeout=timeout)
            raise AssertionError(f"unerwarteter Aufruf: gh {' '.join(args[1:3])}")
        if self.push_fails and "push" in args:
            return 1, "", "abgelehnt"
        return self.real(args, cwd=cwd, input_text=input_text, timeout=timeout)

    def setting(self, value):
        path = self.root / lib.CONFIG_PATH
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"daten: {value}\n", encoding="utf-8")

    def log(self, **options):
        usage.log(self.root, "lauf_ende", "codex", "pruefen", QUOTA, **options)

    def remote_head(self):
        return self.git("-C", str(self.remote), "rev-parse", "main")

    def sent(self):
        names = self.git("-C", str(self.remote), "ls-tree", "-r", "--name-only", "main", "ereignisse/").split()
        return "".join(self.git("-C", str(self.remote), "show", f"main:{name}") for name in names)

    def quietly(self):
        err = io.StringIO()
        with redirect_stderr(err):
            daten.send_quietly(self.root)
        return err.getvalue()

    def test_sends_and_empties_the_buffer(self):
        self.log(issue=3)
        self.assertEqual(daten.send(), {"gesendet": 1, "bekannt": 0, "abgelehnt": 0})
        row = json.loads(self.sent())
        events.check(row)
        self.assertEqual((row["projekt"], row["issue"]), ("probe", 3))
        self.assertEqual(self.buffer.read_bytes(), b"")

    def test_switched_off_collects_and_sends_nothing(self):
        self.log()
        before = self.buffer.read_bytes()
        self.setting("aus")
        self.log()
        self.assertEqual(self.buffer.read_bytes(), before)
        self.calls.clear()
        self.assertEqual(self.quietly(), "")
        self.assertEqual(self.calls, [])
        self.assertEqual(self.remote_head(), self.head)

    def test_cloud_session_writes_nothing_without_permission(self):
        self.log(issue=3)
        self.calls.clear()
        with mock.patch.dict(os.environ, CLAUDE_CODE_REMOTE="true"):
            self.assertEqual(self.quietly(), "")
        self.assertFalse([call for call in self.calls if call[0] == "gh"])
        self.assertEqual(self.remote_head(), self.head)

    def test_free_text_is_never_sent(self):
        self.log(decision=SECRET, reason=SECRET, extra={"auftrag": SECRET})
        text = self.buffer.read_text(encoding="utf-8")
        self.assertNotIn(SECRET, text)
        event = json.loads(text)
        lines = [json.dumps(dict(event, **{key: SECRET})) for key in ("grund", "ergebnis", "modell")]
        with self.buffer.open("a", encoding="utf-8") as stream:
            stream.write("\n".join(lines) + "\n")
        self.assertEqual(daten.send(), {"gesendet": 1, "bekannt": 0, "abgelehnt": 3})
        self.assertNotIn(SECRET, self.sent())

    def test_nothing_goes_to_public_or_unverifiable_targets(self):
        self.log()
        before = self.buffer.read_bytes()
        for view in ((0, '{"visibility":"PUBLIC"}', ""), (0, '{"visibility":"INTERNAL"}', ""), (0, "{}", ""),
                     (0, "kaputt", ""), (1, "", "offline"), (1, "", "Could not resolve to a Repository")):
            with self.subTest(view=view):
                self.view = view
                self.calls.clear()
                with self.assertRaises(lib.FabrikError):
                    daten.send()
                self.assertIn("Warnung", self.quietly())
                self.assertFalse([call for call in self.calls if "push" in call])
                self.assertEqual(self.remote_head(), self.head)
                self.assertEqual(self.buffer.read_bytes(), before)

    def test_failed_push_keeps_the_buffer(self):
        self.log()
        before = self.buffer.read_bytes()
        self.push_fails = True
        with self.assertRaises(lib.FabrikError):
            daten.send()
        self.assertIn("Warnung", self.quietly())
        self.assertEqual(self.buffer.read_bytes(), before)
        self.push_fails = False
        self.assertEqual(daten.send()["gesendet"], 1)

    def test_oversized_number_does_not_block_the_rest(self):
        self.log()
        event = json.loads(self.buffer.read_text(encoding="utf-8"))
        with self.buffer.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(dict(event, zaehler={"punkte": 10**400})) + "\n")
        self.assertEqual(daten.send(), {"gesendet": 1, "bekannt": 0, "abgelehnt": 1})


if __name__ == "__main__":
    unittest.main()
