"""Bounded Codex review runs, against a fake codex on PATH."""

import fcntl
import io
import json
import os
import threading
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
(box / "env").write_text(json.dumps(sorted(os.environ)))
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
if mode not in ("no-session", "late", "orphan"):
    rollout("parent", {"source": "exec"}, 700_000 if mode == "expensive" else 1000, 3)
if mode == "subagent":
    rollout("child", {"source": {"subagent": {"thread_spawn": {"parent_thread_id": "parent"}}}}, 5, 3)
if mode == "orphan":
    rollout("child", {"source": {"subagent": {"thread_spawn": {"parent_thread_id": "parent"}}}}, 5, 3)
if mode in ("expensive", "subagent"):
    time.sleep(30)
if mode == "late":
    rollout("parent", {"source": "exec"}, 700_000, 3)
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
            "CODEX_HOME": str(self.tmp / "codex-home"), "FAKE_ANSWER": APPROVE,
            "HOME": str(self.tmp / "home")})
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
        for flag in ("agents.enabled=false", "skills.include_instructions=false",
                     "skills.bundled.enabled=false", "apps", "plugins"):
            self.assertIn(flag, argv)
        entry = self.ended()[-1]
        self.assertEqual((entry["sitzungen"], entry["punkte"], entry["auftrag"]), (1, 0, "#3"))
        self.assertEqual(entry["tokens"]["eingabe"], 1000)

    def test_partner_runs_without_credentials(self):
        with mock.patch.dict(os.environ, GH_TOKEN="t", OPENAI_API_KEY="k", SSH_AUTH_SOCK="/s"):
            code, out = self.call("run", "--pr", "7")
        self.assertEqual(code, 0, out)
        names = json.loads((self.box / "env").read_text())
        self.assertIn("OPENAI_API_KEY", names)
        self.assertNotIn("GH_TOKEN", names)
        self.assertNotIn("SSH_AUTH_SOCK", names)

    def test_run_without_env_filters_credentials(self):
        with mock.patch.dict(os.environ, GH_TOKEN="t", OPENAI_API_KEY="k"):
            (code, _, _), _ = codex_guard.run("codex exec -", self.repo, "x", 30, 10**9, 100)
        self.assertEqual(code, 0)
        names = json.loads((self.box / "env").read_text())
        self.assertIn("OPENAI_API_KEY", names)
        self.assertNotIn("GH_TOKEN", names)

    def test_subagent_run_is_stopped_and_gives_no_verdict(self):
        with mock.patch.dict(os.environ, FAKE_MODE="subagent"):
            code, out = self.call("run", "--pr", "7")
        self.assertEqual(code, 2, out)
        self.assertIn("Unteragent", out)
        self.assertEqual(self.pr_comments, [])
        self.assertEqual(self.ended()[-1]["sitzungen"], 2)
        self.assertEqual(self.ended()[-1]["tokens"], {"eingabe": 1005, "cache": 0, "ausgabe": 20})

    def test_child_session_without_main_session_gives_no_verdict(self):
        for poll in (0.05, 5):  # noticed while running, and only after exit code 0
            with self.subTest(poll=poll), mock.patch.dict(os.environ, FAKE_MODE="orphan"), \
                    mock.patch.object(codex_guard, "POLL_S", poll):
                code, out = self.call("run", "--pr", "7")
                self.assertEqual(code, 2, out)
                self.assertIn("Unteragent", out)
                self.assertEqual(self.pr_comments, [])

    def test_only_real_spawn_calls_count_as_subagent(self):
        path = self.tmp / "session.jsonl"
        for payload, expected in (
                ({"type": "function_call", "name": "spawn_agent", "arguments": "{}"}, True),
                ({"type": "function_call", "name": "collaboration__spawn_agent", "arguments": "{}"}, True),
                ({"type": "function_call", "name": "exec_command",
                  "arguments": json.dumps({"cmd": "rg spawn_agent kit"})}, False),
                ({"type": "custom_tool_call", "name": "exec",
                  "input": 'text(/tools.spawn_agent(foo)/.source); tools.exec_command({cmd: "rg spawn_agent"})'}, False),
                ({"type": "function_call", "name": "respawn_agents", "arguments": "{}"}, False)):
            with self.subTest(payload=payload):
                path.write_text(json.dumps({"type": "response_item", "payload": payload}) + "\n", encoding="utf-8")
                self.assertEqual(codex_guard._usage_of(path)[2], expected)

    def test_five_hour_window_is_found_by_its_duration(self):
        path = self.tmp / "session.jsonl"
        short = {"used_percent": 7, "window_minutes": 300, "resets_at": 100}
        week = {"used_percent": 60, "window_minutes": 10080, "resets_at": 200}
        for limits, expected in (({"primary": short, "secondary": week}, [(7, 100)]),
                                 ({"primary": week, "secondary": short}, [(7, 100)]),
                                 ({"primary": {"used_percent": 7}, "secondary": None}, [(7, None)]),
                                 (None, [])):
            with self.subTest(limits=limits):
                event = {"payload": {"type": "token_count", "rate_limits": limits}}
                path.write_text(json.dumps(event) + "\n", encoding="utf-8")
                self.assertEqual(codex_guard._usage_of(path)[1], expected)

    def test_unicode_line_separator_in_quota_output(self):
        for prefix in ("\"rate_limits\":", ""):
            limits = '{"limit_name": "a\u2028b", "primary": {"used_percent": 7, "window_minutes": 300}}'
            quota = usage.lib.parse_quota(f"{prefix}{limits}\nstand: 5")
            with self.subTest(prefix=prefix):
                self.assertEqual((quota["fenster_5h"]["prozent"], quota["quelle_stand"]), (7, 5.0))
        self.assertIsNone(usage.lib.parse_quota("")["fenster_5h"])

    def test_unicode_line_separator_does_not_split_records(self):
        job = "Auftrag\u2028zwei"
        usage.log(self.repo, "lauf_ende", "codex", "frei", usage.lib.parse_quota(""),
                  extra={"auftrag": job, "punkte": 5})
        self.assertIn("\u2028", self.usage_log.read_text(encoding="utf-8"))
        self.assertEqual(usage.spent_points(self.repo, job), 5)
        event = json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": job}},
                           ensure_ascii=False)
        self.assertEqual(codex_guard._events(event)[1], job)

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
        for command in ("codex review -", "codex exec --ephemeral -", "codex exec --enable multi_agent -",
                        "codex exec -c agents.enabled=true -", "codex exec -cagents.enabled=true -",
                        "codex exec --config=features.multi_agent=true -",
                        "codex exec -c 'skills.include_instructions=true' -", "codex exec - ; codex exec -"):
            with self.subTest(command=command):
                self.codex_partner(command)
                self.assertEqual(self.call("run", "--pr", "7")[0], 2)
                self.assertFalse(self.ran())

    def test_model_hint_lists_the_models_codex_offers(self):
        home = self.tmp / "codex-home"
        home.mkdir(exist_ok=True)
        partner = {"name": "codex"}
        real = "The 'alt' model is not supported when using Codex with a ChatGPT account."
        with mock.patch.dict(os.environ, CODEX_HOME=str(home)):
            self.assertIn("'/model'", codex_guard.model_hint(partner, "alt", "tief", real))
            (home / "models_cache.json").write_text(json.dumps({"models": [
                {"slug": "neu", "visibility": "list"}, {"slug": "alt", "visibility": "list"},
                {"slug": "intern", "visibility": "hide"}]}), encoding="utf-8")
            for error in (real, "model_not_found: alt", "The model `alt` does not exist"):
                with self.subTest(error=error):
                    hint = codex_guard.model_hint(partner, "alt", "tief", error)
                    self.assertTrue(hint.endswith("Verfügbar laut Codex: neu"), hint)
            self.assertNotIn("neu", codex_guard.model_hint({"name": "anderer"}, "alt", "tief", real))
            self.assertIn("im Partnerbefehl", codex_guard.model_hint(partner, None, "tief", real))
        for error in ("Model metadata for `alt` not found.", "model_not_found: anderes",
                      real + "\n" * 2 + "Zeile\n" * 20, "file alt.txt does not exist"):
            with self.subTest(error=error):
                self.assertIsNone(codex_guard.model_hint(partner, "alt", "tief", error))

    def test_guard_applies_to_codex_under_another_partner_name(self):
        self.partner.write_text("name: other\npruefen: codex exec -\nkontingent: 'true'\n", encoding="utf-8")
        self.assertEqual(self.call("run", "--pr", "7")[0], 0)
        self.assertIn("agents.enabled=false", json.loads((self.box / "argv").read_text()))

    def test_quoted_program_is_still_recognised(self):
        self.assertTrue(codex_guard.applies({"name": "other", "pruefen": '"codex" exec -'}))
        self.assertFalse(codex_guard.applies({"name": "other", "pruefen": "reviewer --codex"}))

    def test_issue_budget_wins_over_job_name(self):
        with mock.patch("sys.stdin", io.StringIO("Entwurf")):
            self.assertEqual(self.call("design", "--issue", "3", "--auftrag", "neu")[0], 0)
        self.assertEqual(self.ended()[-1]["auftrag"], "#3")

    def test_installed_skills_are_switched_off_by_name(self):
        for base, folder, name in ((self.tmp / "codex-home" / "skills", "a", "alpha"),
                                   (self.tmp / "home" / ".agents" / "skills", "beta", "beta")):
            (base / folder).mkdir(parents=True)
            (base / folder / "SKILL.md").write_text(f"---\nname: {name}\n---\n", encoding="utf-8")
        self.assertEqual(self.call("run", "--pr", "7")[0], 0)
        config = [a for a in json.loads((self.box / "argv").read_text()) if a.startswith("skills.config=")]
        for name in ("alpha", "beta"):
            self.assertIn('{name="%s",enabled=false}' % name, config[0])

    def test_finished_run_above_a_cap_keeps_its_verdict_and_warns(self):
        with mock.patch.dict(os.environ, FAKE_MODE="late"), mock.patch.object(codex_guard, "POLL_S", 0.5):
            code, out = self.call("run", "--pr", "7")
        self.assertEqual(code, 0, out)
        self.assertIn("Obergrenze überschritten", out)
        self.assertIn("600000", self.ended()[-1]["ueberschritten"])

    def test_deep_stage_has_higher_caps(self):
        partner = {"name": "codex", "grenzen": {"punkte_auftrag": "50"}}
        self.assertEqual(codex_guard.limits(partner, "standard"),
                         {"tokens": 600_000, "punkte_pruefung": 8, "punkte_auftrag": 50})
        self.assertEqual(codex_guard.limits(partner, "tief"),
                         {"tokens": 1_000_000, "punkte_pruefung": 18, "punkte_auftrag": 50})

    def test_design_needs_issue_or_job_name(self):
        with mock.patch("sys.stdin", io.StringIO("Entwurf")):
            self.assertEqual(self.call("design")[0], 2)
        self.assertFalse(self.ran())
        with mock.patch("sys.stdin", io.StringIO("Entwurf")):
            self.assertEqual(self.call("design", "--auftrag", "idee")[0], 0)
        self.assertEqual(self.ended()[-1]["auftrag"], "idee")

    def test_job_budget_blocks_until_reset(self):
        usage.log(self.repo, "lauf_ende", "codex", "pruefen", usage.lib.parse_quota(""),
                  extra={"auftrag": "#3", "punkte": 40})
        code, out = self.call("run", "--pr", "7")
        self.assertEqual(code, 2, out)
        self.assertFalse(self.ran())
        self.call("reset", "--issue", "3", "--reason", "neu")
        self.assertEqual(usage.spent_points(self.repo, "#3"), 0)

    def test_interrupted_runs_count_towards_the_job_budget(self):
        self.partner.write_text("name: codex\npruefen: codex exec -\nkontingent: \"echo '%s'\"\n"
                                "grenzen:\n  punkte_auftrag: 4\n" % quota_json(1), encoding="utf-8")

        def interrupt(report, *_):
            if report["tokens"]:
                raise KeyboardInterrupt  # Ctrl+C after codex reported its consumption

        with mock.patch.dict(os.environ, FAKE_MODE="expensive"), \
                mock.patch.object(codex_guard, "_breach", interrupt):
            for _ in range(2):
                with self.assertRaises(KeyboardInterrupt):
                    self.call("run", "--pr", "7")
        entry = self.ended()[-1]
        self.assertEqual((entry["entscheidung"], entry["punkte"], entry["tokens"]["eingabe"]),
                         ("abgebrochen", 2, 700_000))
        self.assertEqual(usage.spent_points(self.repo, "#3"), 4)
        (self.box / "argv").unlink()
        self.assertEqual(self.call("run", "--pr", "7")[0], 2)
        self.assertFalse(self.ran())

    def test_reset_waits_for_a_running_review(self):
        waiting, codes, flock = threading.Event(), [], fcntl.flock
        reset = threading.Thread(target=lambda: codes.append(
            self.call("reset", "--issue", "3", "--reason", "neu")[0]))

        def observed(lock, operation):
            if threading.current_thread() is reset and operation == fcntl.LOCK_EX:
                waiting.set()  # the first try failed, now it blocks until the review is done
            return flock(lock, operation)

        def resets():
            return [e for e in self.usage() if e["ereignis"] == "zuruecksetzen"]

        with mock.patch.object(fcntl, "flock", observed):
            with usage.review_slot():
                usage.log(self.repo, "lauf_start", "codex", "pruefen", usage.lib.parse_quota(""))
                reset.start()
                self.assertTrue(waiting.wait(10), "reset nimmt die Sperre nicht")
                self.assertFalse(self.fake.written("/issues/3/comments"))
                self.assertEqual(resets(), [])
                usage.log(self.repo, "lauf_ende", "codex", "pruefen", usage.lib.parse_quota(""),
                          extra={"auftrag": "#3", "punkte": 7})
            reset.join(20)
        self.assertEqual(codes, [0])
        self.assertTrue(self.fake.written("/issues/3/comments"))
        self.assertEqual(len(resets()), 1)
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

    def test_changed_order_is_checked_in_full(self):
        self.assertEqual(self.free("Auftrag A")[0], 0)
        self.assertEqual(self.free("Auftrag B")[0], 0)  # same commit
        self.assertEqual((self.box / "stdin").read_text(), "Auftrag B")
        self.assertEqual(self.free("Auftrag B")[0], 5)
        self.next_commit(2)
        self.assertEqual(self.free("Auftrag C")[0], 0)  # new commit
        self.assertEqual((self.box / "stdin").read_text(), "Auftrag C")
        self.assertEqual(self.free("Auftrag D")[0], 4)

    def test_discarded_runs_count_as_rounds(self):
        for _ in range(3):
            with mock.patch.dict(os.environ, FAKE_MODE="subagent"):
                self.assertEqual(self.free()[0], 2)
        (self.box / "argv").unlink()
        self.assertEqual(self.free()[0], 4)
        self.assertFalse(self.ran())

    def test_uncommitted_changes_are_refused(self):
        self.write("src/a.py", "x = 9\n")
        self.assertEqual(self.free()[0], 2)
        self.assertFalse(self.ran())


class PointsTest(unittest.TestCase):
    def points(self, seen, start=None, started=1000):
        return codex_guard.points({"prozent": seen}, start, started)

    def test_counts_from_the_value_before_the_run(self):
        self.assertEqual(self.points([(12, 9000), (15, 9003)], {"prozent": 10, "reset": 9000}), 5)

    def test_adds_up_across_a_window_change(self):
        self.assertEqual(self.points([(95, 9000), (98, 9000), (4, 27000)], {"prozent": 94, "reset": 9000}), 8)

    def test_window_that_changed_before_the_first_request(self):
        self.assertEqual(self.points([(4, 27000)], {"prozent": 94, "reset": 9000}), 4)

    def test_without_usable_start_counts_from_the_first_reading(self):
        self.assertEqual(self.points([(40, 27000), (42, 27000)], {"prozent": 94, "reset": 500}), 2)
        self.assertEqual(self.points([(40, None), (42, None)]), 2)
        self.assertIsNone(self.points([]))


if __name__ == "__main__":
    unittest.main()
