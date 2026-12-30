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
        self.folder = self.log.parent / "sitzungen" / "session-1"

    def hook(self, command="echo ok", model="one", agent=None):
        data = {"session_id": "session-1", "tool_input": {"command": command}}
        data.update({key: value for key, value in (("model", model), ("agent_id", agent)) if value})
        sessions.record(data)

    def stored(self):
        return "".join(path.read_text() for path in self.folder.rglob("*.json") if path.is_file())

    BUILD = "python3 .claude/fabrik/build.py claude --issue 3 --slice 1/2"
    CALL = ["build.py", "claude", "--issue", "3", "--slice", "1/2"]

    def test_record_and_lookup(self):
        self.hook(self.BUILD + " 2>&1")
        self.assertEqual(sessions.lookup(self.CALL), "one")
        self.hook("echo other", model="two")  # ein späterer Befehl ändert den gemerkten Aufruf nicht
        self.assertEqual(sessions.lookup(self.CALL), "one")
        self.assertEqual(json.loads((self.folder / "haupt.json").read_text())["modell"], "two")

    def test_only_the_exact_command_counts_and_no_text_is_stored(self):
        for command in (self.BUILD + " # Notiz\necho geheim /pfad/x", self.BUILD + " &> /pfad/geheim.log",
                        "echo siehe .claude/fabrik/build.py claude ist geheim", self.BUILD + " --token geheim",
                        "cat > auftrag <<EOF\n" + self.BUILD + "\ngeheim\nEOF",
                        "python3 .claude/fabrik/build.py claude --issue $N --slice 1/2",
                        self.BUILD + " | tail -1",
                        "python3 .claude/fabrik/build.py \\\n claude --issue 3 --slice 1/2",
                        "S=.claude/fabrik/build.py; python3 $S claude --issue 3 --slice 1/2"):
            with self.subTest(command=command):
                self.hook(command)
                self.assertIsNone(sessions.lookup(self.CALL))
                self.assertNotIn("geheim", self.stored())

    def test_other_commands_of_the_scripts_are_no_call(self):
        self.hook(self.BUILD)
        for command in ("python3 .claude/fabrik/build.py claude-fertig --issue 3 --slice 1/2",
                        "python3 .claude/fabrik/build.py wait", "cat .claude/fabrik/build.py"):
            self.hook(command, model="two")
        self.assertEqual(sessions.lookup(self.CALL), "one")

    def test_an_unreadable_call_never_borrows_another_agents_model(self):
        self.hook("cat > auftrag <<EOF\n" + self.BUILD + "\nEOF", model="haupt-modell")
        self.hook(self.BUILD + " > out.log", model="sub-modell", agent="agent-2")
        self.assertIsNone(sessions.lookup(self.CALL))
        self.hook(self.BUILD, model="sub-modell", agent="agent-2")
        self.assertEqual(sessions.lookup(self.CALL), "sub-modell")

    def test_the_latest_caller_wins_unless_it_was_parallel(self):
        self.hook(self.BUILD, model="one", agent="agent-1")
        self.hook(self.BUILD, model="two")
        self.assertIsNone(sessions.lookup(self.CALL))
        path = self.folder / "agent-1.build.json"
        entry = json.loads(path.read_text())
        entry["zeit"] -= 120
        path.write_text(json.dumps(entry))
        self.assertEqual(sessions.lookup(self.CALL), "two")
        self.hook(self.BUILD, model=None)  # der Jüngste nennt kein Modell
        self.assertIsNone(sessions.lookup(self.CALL))

    def test_review_call_from_subagent_and_age(self):
        review_id = "0123456789ab-1/2-89abcdef"
        command = f"python3 .claude/fabrik/review.py pruefer --pr 4 --id {review_id}"
        call = ["review.py", "pruefer", "--pr", "4", "--id", review_id]
        self.hook(command)
        self.assertIsNone(sessions.lookup(call, subagent_only=True))
        self.hook(command, model="two", agent="agent-2")
        self.assertEqual(sessions.lookup(call, subagent_only=True), "two")
        path = self.folder / "agent-2.review.json"
        entry = json.loads(path.read_text())
        entry["zeit"] = time.time() - 601
        path.write_text(json.dumps(entry))
        self.assertIsNone(sessions.lookup(call, subagent_only=True))

    def test_invalid_input_writes_nothing(self):
        sessions.record({"session_id": "../bad", "model": "one"})
        sessions.record({"session_id": "session-1", "agent_id": "../x", "model": "one"})
        self.hook(model="bad model")
        self.hook(model=None)
        self.assertFalse(self.folder.parent.exists())

    def test_broken_and_nonregular_files(self):
        self.folder.mkdir(parents=True)
        (self.folder / "agent-9.build.json").write_text("broken")
        os.mkfifo(self.folder / "agent-8.build.json")
        self.hook(self.BUILD)
        self.assertEqual(sessions.lookup(self.CALL), "one")


if __name__ == "__main__":
    unittest.main()
