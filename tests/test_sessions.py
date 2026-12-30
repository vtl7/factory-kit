"""Tests für die Zuordnung von Sitzungen zu Claude-Modellen."""

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import KIT_SCRIPTS  # noqa: F401
import sessions


class SessionsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.log = Path(self.tmp.name) / "usage.jsonl"
        patch = mock.patch.dict(os.environ, {"FABRIK_USAGE_LOG": str(self.log),
                                          "CLAUDE_CODE_SESSION_ID": "session-1"})
        patch.start()
        self.addCleanup(patch.stop)
        self.path = self.log.parent / "sitzungen" / "session-1.json"

    def record(self, **kw):
        sessions.record({"session_id": "session-1", "tool_input": {"command": "echo ok"}, **kw})

    def test_record_and_lookup(self):
        self.record(model="claude-sonnet-4", tool_input={"command": "python3 .claude/fabrik/build.py claude --issue 3 && echo secret"})
        data = json.loads(self.path.read_text())
        self.assertEqual(data["agenten"]["haupt"]["aufruf"], "build.py claude --issue 3")
        self.assertEqual(sessions.lookup(["build.py", "claude", "--issue", "3"]), "claude-sonnet-4")
        self.assertNotIn("secret", self.path.read_text())
        self.record(model="claude-opus-4")
        self.assertEqual(json.loads(self.path.read_text())["agenten"]["haupt"]["aufruf"], "build.py claude --issue 3")
        self.record()
        self.assertIsNone(sessions.lookup(["build.py", "claude", "--issue", "3"]))

    def test_subagent_conflict_and_age(self):
        for agent, model in ((None, "one"), ("agent-2", "two")):
            sessions.record({"session_id": "session-1", "agent_id": agent, "model": model,
                             "tool_input": {"command": "python3 fabrik/review.py pruefer --pr 4"}})
        call = ["review.py", "pruefer", "--pr", "4"]
        self.assertIsNone(sessions.lookup(call))
        self.assertEqual(sessions.lookup(call, subagent_only=True), "two")
        data = json.loads(self.path.read_text())
        data["agenten"]["agent-2"]["zeit"] = time.time() - 601
        self.path.write_text(json.dumps(data))
        self.assertIsNone(sessions.lookup(call, subagent_only=True))

    def test_invalid_inputs_and_commands(self):
        sessions.record({"session_id": "../bad", "model": "one"})
        self.assertFalse(self.path.exists())
        self.record(model="bad model", tool_input={"command": "python3 fabrik/build.py claude"})
        self.assertFalse(self.path.exists())
        self.record(model="one", tool_input={"command": "python3 fabrik/build.py other --token secret"})
        self.assertNotIn("aufruf", json.loads(self.path.read_text())["agenten"]["haupt"])
        self.assertIsNone(sessions.lookup(["build.py", "claude"]))

    def test_newline_ends_the_call(self):
        self.record(model="one", tool_input={"command": "python3 .claude/fabrik/build.py claude --issue 3\necho secret"})
        self.assertEqual(sessions.lookup(["build.py", "claude", "--issue", "3"]), "one")
        self.assertNotIn("secret", self.path.read_text())

    def test_without_model_nothing_is_written(self):
        self.record()
        self.assertFalse(self.path.parent.exists())

    def test_corrupt_and_nonregular_file(self):
        self.path.parent.mkdir()
        self.path.write_text("broken")
        self.record(model="one")
        self.assertEqual(json.loads(self.path.read_text())["agenten"]["haupt"]["modell"], "one")
        self.path.unlink()
        self.path.mkdir()
        self.record(model="two")
        self.assertIsNone(sessions.lookup(["build.py", "claude"]))


if __name__ == "__main__":
    unittest.main()
