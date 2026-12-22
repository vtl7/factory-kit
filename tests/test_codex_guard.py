"""Bounded Codex review runs, against a fake codex on PATH."""

import fcntl
import io
import json
import os
import unittest
from unittest import mock

from helpers import git, quota_json
from test_review import APPROVE, ReviewCase

import codex_guard
import usage

FAKE = r'''#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path

mode = os.environ.get("FAKE_MODE", "ok")
box = Path(os.environ["FAKE_BOX"])
(box / "argv").write_text(json.dumps(sys.argv[1:]))
(box / "stdin").write_text(sys.stdin.read())
sessions = Path(os.environ["CODEX_HOME"]) / "sessions" / "2026" / "01" / "01"
sessions.mkdir(parents=True, exist_ok=True)


def rollout(thread, meta, tokens, percent):
    events = [{"type": "session_meta", "payload": meta},
              {"timestamp": "2026-01-01T00:00:00Z", "type": "event_msg", "payload": {
                  "type": "token_count",
                  "info": {"total_token_usage": {"input_tokens": tokens, "cached_input_tokens": 0,
                                                 "output_tokens": 10}},
                  "rate_limits": {"primary": {"used_percent": percent, "window_minutes": 300,
                                              "resets_at": None}}}}]
    path = sessions / f"rollout-2026-01-01T00-00-00-{thread}.jsonl"
    path.write_text("".join(json.dumps(e) + "\n" for e in events))


print(json.dumps({"type": "thread.started", "thread_id": "parent"}), flush=True)
if mode != "no-session":
    rollout("parent", {"source": "exec"}, 700_000 if mode == "expensive" else 1000, 3)
if mode == "subagent":
    rollout("child", {"source": {"subagent": {"thread_spawn": {"parent_thread_id": "parent"}}}}, 5, 3)
if mode in ("expensive", "subagent"):
    time.sleep(30)
print(json.dumps({"type": "item.completed", "item": {"type": "agent_message",
                                                    "text": os.environ["FAKE_ANSWER"]}}))
'''


class GuardCase(ReviewCase):
    def setUp(self):
        super().setUp()
        self.box = self.tmp / "box"
        (self.box / "bin").mkdir(parents=True)
        fake = self.box / "bin" / "codex"
        fake.write_text(FAKE, encoding="utf-8")
        fake.chmod(0o755)
        patcher = mock.patch.dict(os.environ, {
            "PATH": f"{self.box / 'bin'}{os.pathsep}{os.environ['PATH']}", "FAKE_BOX": str(self.box),
            "CODEX_HOME": str(self.tmp / "codex-home"), "FAKE_ANSWER": APPROVE})
        patcher.start()
        self.addCleanup(patcher.stop)
        fast = mock.patch.object(codex_guard, "POLL_S", 0.05)
        fast.start()
        self.addCleanup(fast.stop)
        self.codex_partner()

    def codex_partner(self, command="codex exec --sandbox read-only -", extra=""):
        self.partner.write_text(f"name: codex\npruefen: {command}\nkontingent: 'true'\n{extra}",
                                encoding="utf-8")

    def ran(self):
        return (self.box / "argv").exists()

    def ended(self):
        return [e for e in self.usage() if e["ereignis"] == "lauf_ende"]


class GuardedRunTest(GuardCase):
    def test_switches_off_skills_and_subagents_and_logs_consumption(self):
        code, out = self.call("run", "--pr", "7")
        self.assertEqual(code, 0, out)
        argv = json.loads((self.box / "argv").read_text())
        for flag in ("agents.enabled=false", "skills.include_instructions=false", "apps", "plugins"):
            self.assertIn(flag, argv)
        entry = self.ended()[-1]
        self.assertEqual((entry["sitzungen"], entry["punkte"], entry["auftrag"]), (1, 0, "#3"))
        self.assertEqual(entry["tokens"]["eingabe"], 1000)

    def test_subagent_run_is_stopped_and_gives_no_verdict(self):
        with mock.patch.dict(os.environ, FAKE_MODE="subagent"):
            code, out = self.call("run", "--pr", "7")
        self.assertEqual(code, 2, out)
        self.assertIn("Unteragent", out)
        self.assertEqual(self.pr_comments, [])
        self.assertEqual(self.ended()[-1]["sitzungen"], 2)

    def test_token_cap_stops_the_run(self):
        with mock.patch.dict(os.environ, FAKE_MODE="expensive"):
            code, out = self.call("run", "--pr", "7")
        self.assertEqual(code, 2, out)
        self.assertIn("mehr als 600000 Token", out)
        self.assertEqual(self.pr_comments, [])

    def test_run_without_session_file_gives_no_verdict(self):
        with mock.patch.dict(os.environ, FAKE_MODE="no-session"):
            code, out = self.call("run", "--pr", "7")
        self.assertEqual(code, 2, out)
        self.assertEqual(self.pr_comments, [])

    def test_commands_that_cannot_be_guarded_are_refused(self):
        for command in ("codex review -", "codex exec --ephemeral -"):
            with self.subTest(command=command):
                self.codex_partner(command)
                self.assertEqual(self.call("run", "--pr", "7")[0], 2)
                self.assertFalse(self.ran())

    def test_job_budget_blocks_until_reset(self):
        usage.log(self.repo, "lauf_ende", "codex", "pruefen", usage.lib.parse_quota(""),
                  extra={"auftrag": "#3", "punkte": 30})
        code, out = self.call("run", "--pr", "7")
        self.assertEqual(code, 2, out)
        self.assertFalse(self.ran())
        self.call("reset", "--issue", "3", "--reason", "neu")
        self.assertEqual(usage.spent_points(self.repo, "#3"), 0)

    def test_brake_reads_session_files_without_kit_script(self):
        sessions = self.tmp / "codex-home" / "sessions" / "2026" / "01" / "01"
        sessions.mkdir(parents=True)
        event = {"timestamp": "2026-01-01T00:00:00Z", **json.loads(quota_json(95))}
        (sessions / "old.jsonl").write_text(json.dumps(event) + "\n", encoding="utf-8")
        self.assertEqual(self.call("run", "--pr", "7")[0], 14)
        self.assertFalse(self.ran())

    def test_review_holds_the_machine_lock(self):
        with usage.review_slot():
            with (self.tmp / "review.lock").open("a") as other:
                with self.assertRaises(OSError):
                    fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)


class FreeReviewTest(GuardCase):
    def free(self, text="Auftrag: prüfen"):
        with mock.patch("sys.stdin", io.StringIO(text)):
            return self.call("frei", "--auftrag", "regel")

    def next_commit(self, number):
        self.write("src/a.py", f"x = {number}\n")
        return self.commit(f"change {number}")

    def test_follow_up_sees_only_the_new_commits_and_stops_after_three(self):
        first = git(self.repo, "rev-parse", "HEAD").strip()
        self.assertEqual(self.free()[0], 0)
        self.assertEqual(self.free()[0], 5)
        second = self.next_commit(2)
        self.assertEqual(self.free()[0], 0)
        self.assertIn(f"git diff {first}..{second}", (self.box / "stdin").read_text())
        self.next_commit(3)
        self.assertEqual(self.free()[0], 0)
        self.next_commit(4)
        self.assertEqual(self.free()[0], 4)

    def test_uncommitted_changes_are_refused(self):
        self.write("src/a.py", "x = 9\n")
        self.assertEqual(self.free()[0], 2)
        self.assertFalse(self.ran())


if __name__ == "__main__":
    unittest.main()
