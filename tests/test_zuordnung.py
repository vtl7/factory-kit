"""Tests für das Mitschreiben von Zuordnung und Leitstand."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import ROOT, RepoCase, git, lib
import sessions


class NoteCase(RepoCase):
    def setUp(self):
        super().setUp()
        git(self.repo, "remote", "add", "origin", "https://github.com/o/beispiel-shop.git")
        patch = mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "session-1"})
        patch.start()
        self.addCleanup(patch.stop)
        self.base = self.usage_log.parent / "sitzungen"
        self.folder = self.base / "session-1"

    def record(self, issue=3):
        return json.loads((self.folder / f"auftrag-{issue}.json").read_text())


class NoteTest(NoteCase):
    def test_writes_only_identifiers_numbers_and_times(self):
        sessions.note(self.repo, issue=3, slice_spec="1/2", worker="codex", model="gpt-test")
        entry = self.record()
        self.assertIsInstance(entry.pop("zeit"), float)
        self.assertEqual(entry, {"agent": "claude-code", "sitzung": "session-1", "projekt": "o/beispiel-shop",
                                 "auftrag": 3, "scheibe": "1/2", "ausfuehrend": "codex", "modell": "gpt-test"})

    def test_keeps_slice_and_worker_until_told_otherwise(self):
        sessions.note(self.repo, issue=3, slice_spec="1/2", worker="codex", model="gpt-test")
        sessions.note(self.repo, issue=3)
        self.assertEqual((self.record()["scheibe"], self.record()["ausfuehrend"]), ("1/2", "codex"))
        sessions.note(self.repo, issue=3, worker="claude")
        self.assertEqual(self.record()["ausfuehrend"], "claude")
        self.assertNotIn("modell", self.record())

    def test_main_model_comes_from_the_hook(self):
        sessions.record({"session_id": "session-1", "model": "claude-test"})
        sessions.note(self.repo, issue=3, worker="claude", model=sessions.MAIN_MODEL)
        self.assertEqual(self.record()["modell"], "claude-test")

    def test_issue_from_branch_and_nothing_without_one(self):
        sessions.note(self.repo)
        self.assertFalse(self.folder.exists())
        git(self.repo, "checkout", "-q", "-b", "fabrik/12-beispiel")
        sessions.note(self.repo)
        self.assertEqual(self.record(12)["auftrag"], 12)

    def test_invalid_values_are_dropped(self):
        sessions.note(self.repo, issue=3, slice_spec="alles auf einmal", worker="x y", model="a/b")
        entry = self.record()
        self.assertEqual(sorted(entry), ["agent", "auftrag", "projekt", "sitzung", "zeit"])
        sessions.note(self.repo, issue=-1)
        sessions.note(self.repo, issue="3; rm")
        self.assertEqual([p.name for p in self.folder.iterdir()], ["auftrag-3.json"])

    def test_nothing_without_a_session(self):
        for value in ("", "../weg"):
            os.environ["CLAUDE_CODE_SESSION_ID"] = value
            sessions.note(self.repo, issue=3)
            self.assertFalse(sessions.leitstand(self.repo))
        os.environ.pop("CLAUDE_CODE_SESSION_ID")
        sessions.note(self.repo, issue=3)
        self.assertFalse(self.base.exists())

    def test_never_raises_and_never_prints(self):
        self.base.write_text("keine Ablage, sondern eine Datei")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            sessions.note(self.repo, issue=3)
            self.assertFalse(sessions.leitstand(self.repo))
            with mock.patch.object(sessions, "_project", side_effect=KeyboardInterrupt):
                pass
            with mock.patch.object(sessions, "_project", side_effect=RuntimeError("kaputt")):
                sessions.note(self.repo, issue=3)
        self.assertEqual(out.getvalue() + err.getvalue(), "")

    def test_same_name_as_the_dashboard_for_every_remote(self):
        sys.path.insert(0, str(ROOT / "kit"))
        from lagebild import projects
        for url in ("git@" + "github-work:o/beispiel-shop.git", "git@" + "github.com:o/beispiel-shop.git",
                    "ssh://git@example.com:22/o/r.git"):
            git(self.repo, "remote", "set-url", "origin", url)
            sessions.note(self.repo, issue=3)
            self.assertEqual(self.record()["projekt"], projects.repo_of_folder(self.repo), url)

    def test_a_slow_git_is_no_project_and_no_error(self):
        slow = subprocess.TimeoutExpired(["git"], 5)
        with mock.patch.object(lib, "run", side_effect=slow):
            self.assertIsNone(sessions.repo_of_folder(self.repo))

    def test_project_names(self):
        for url, name in (("git@" + "github.com:o/beispiel-shop.git", "o/beispiel-shop"),
                          ("https://example.com/o/r.git", "o/r")):
            git(self.repo, "remote", "set-url", "origin", url)
            sessions.note(self.repo, issue=3)
            self.assertEqual(self.record()["projekt"], name)


class LeadAndReadTest(NoteCase):
    def test_newest_leitstand_per_project_wins(self):
        self.assertTrue(sessions.leitstand(self.repo))
        os.environ["CLAUDE_CODE_SESSION_ID"] = "session-2"
        self.assertTrue(sessions.leitstand(self.repo))
        _, leads = sessions.records()
        self.assertEqual(leads["o/beispiel-shop"]["sitzung"], "session-2")

    def test_cli_is_always_successful(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(lib, "repo_root", return_value=self.repo):
            self.assertEqual(sessions.main(["leitstand"]), 0)
        self.assertEqual(out.getvalue(), "Leitstand gemerkt.\n")
        with contextlib.redirect_stdout(io.StringIO()), \
                mock.patch.object(lib, "repo_root", side_effect=lib.FabrikError("kein Repo")):
            self.assertEqual(sessions.main(["leitstand"]), 0)

    def test_records_skips_broken_and_foreign_entries(self):
        sessions.note(self.repo, issue=3)
        (self.folder / "auftrag-4.json").write_text("kaputt")
        (self.folder / "auftrag-5.json").write_text(json.dumps({**self.record(), "sitzung": "andere"}))
        os.mkfifo(self.folder / "auftrag-6.json")
        assignments, leads = sessions.records()
        self.assertEqual([a["auftrag"] for a in assignments], [3])
        self.assertEqual(leads, {})

    def test_cleanup_removes_only_closed_orders_older_than_the_query(self):
        for issue in (3, 4):
            sessions.note(self.repo, issue=issue)
        sessions.leitstand(self.repo)
        sessions.cleanup("o/anderes", set(), time.time() + 60)
        sessions.cleanup("O/Beispiel-Shop", {4}, time.time() - 60)
        self.assertEqual(len(sessions.records()[0]), 2)
        sessions.cleanup("O/Beispiel-Shop", {4}, time.time() + 60)
        self.assertEqual([a["auftrag"] for a in sessions.records()[0]], [4])
        self.assertIn("o/beispiel-shop", sessions.records()[1])


class ScriptsUnchangedTest(NoteCase):
    """Das Mitschreiben ändert weder Ausgabe noch Exitcode der Skripte."""

    def run_gate(self):
        import gate
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch.object(lib, "repo_root", return_value=self.repo):
            code = gate.main(["--base", "main"])
        return code, out.getvalue(), err.getvalue()

    def test_gate_is_the_same_with_and_without_storage(self):
        git(self.repo, "checkout", "-q", "-b", "fabrik/3-beispiel")
        normal = self.run_gate()
        self.assertEqual(self.record()["auftrag"], 3)
        shutil.rmtree(self.base)
        self.base.write_text("keine Ablage")
        self.assertEqual(self.run_gate(), normal)

    def test_stage_hook_decision_is_unchanged_when_recording_fails(self):
        import stage_hook
        data = {"tool_name": "Bash", "cwd": str(self.repo), "session_id": "session-1", "model": "claude-test",
                "tool_input": {"command": "git push origin main"}}

        def run():
            out = io.StringIO()
            with contextlib.redirect_stdout(out), mock.patch("sys.stdin", io.StringIO(json.dumps(data))):
                return stage_hook.main(), out.getvalue()

        normal = run()
        self.assertIn('"deny"', normal[1])
        with mock.patch.object(sessions, "record", side_effect=RuntimeError("kaputt")):
            self.assertEqual(run(), normal)


if __name__ == "__main__":
    unittest.main()
