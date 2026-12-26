"""Waiting for the CI of a PR: green, red, missing and timeout, without real waiting."""

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from helpers import FakeGh, RepoCase, lib, pr_json
import ci

GATE = lib.GATE_CHECK_NAME


def run(number=1, conclusion="success", workflow=1, event="pull_request", name="fabrik"):
    return {"id": number, "workflow_id": workflow, "event": event, "name": name, "check_suite_id": number * 10,
            "status": "completed" if conclusion else "in_progress", "conclusion": conclusion}


def check(name=GATE, conclusion="success", suite=10, app="github-actions", number=1):
    return {"id": number, "name": name, "app": {"slug": app}, "check_suite": {"id": suite}, "conclusion": conclusion,
            "status": "completed" if conclusion else "in_progress", "started_at": f"2026-01-01T10:00:{number:02}Z"}


class EvaluateTest(unittest.TestCase):
    def code(self, runs, checks):
        return ci.evaluate(runs, checks)[0]

    def test_green_red_running_and_missing(self):
        self.assertEqual(self.code([run()], [check()]), ci.GREEN)
        self.assertEqual(self.code([run()], [check(), check("lint", "skipped"), check("doku", "neutral")]), ci.GREEN)
        for bad in ("failure", "cancelled", "timed_out", "action_required", "stale"):
            with self.subTest(bad=bad):
                self.assertEqual(self.code([run()], [check(), check("lint", bad)]), ci.RED)
        self.assertEqual(self.code([run(conclusion=None)], [check(conclusion=None)]), ci.RUNNING)
        self.assertEqual(self.code([], []), ci.MISSING)
        self.assertEqual(self.code([run(workflow=2)], [check("lint")]), ci.MISSING)

    def test_red_is_reported_only_when_nothing_runs_any_more(self):
        checks = [check("lint", "failure"), check(conclusion=None)]
        self.assertEqual(self.code([run(conclusion=None)], checks), ci.RUNNING)

    def test_job_that_waits_for_another_is_not_forgotten(self):
        # Das Gate ist fertig, der Job danach steht noch nicht in der Liste.
        self.assertEqual(self.code([run(conclusion=None)], [check()]), ci.RUNNING)

    def test_workflow_that_fails_without_a_job_is_red(self):
        code, names = ci.evaluate([run(), run(2, "startup_failure", workflow=2, name="extra")], [check()])
        self.assertEqual((code, names), (ci.RED, ["extra (Lauf 2): startup_failure"]))

    def test_newer_run_of_the_same_workflow_replaces_the_old_one(self):
        old, new = check(conclusion="cancelled"), check(suite=20, number=2)
        self.assertEqual(self.code([run(2), run(1, "cancelled")], [old, new]), ci.GREEN)
        self.assertEqual(self.code([run(1), run(2, "failure")], [check(), check(suite=20, conclusion="failure")]), ci.RED)

    def test_same_job_name_in_two_workflows_hides_nothing(self):
        runs = [run(1, "failure", workflow=1), run(2, workflow=2)]
        checks = [check("build", "failure"), check("build", suite=20, number=2), check(suite=20)]
        self.assertEqual(self.code(runs, checks), ci.RED)

    def test_other_apps_and_commit_statuses_count(self):
        self.assertEqual(self.code([run()], [check(), check("scan", "failure", 30, "scanner")]), ci.RED)
        self.assertEqual(self.code([run()], [check(), check("scan", "failure", 30, "scanner"),
                                             check("scan", "success", 31, "scanner", 2)]), ci.GREEN)
        for state, expected in (("success", ci.GREEN), ("pending", ci.RUNNING), ("error", ci.RED)):
            with self.subTest(state=state):
                self.assertEqual(self.code([run()], [check(), {"context": "deploy", "state": state}]), expected)
        self.assertEqual(self.code([], [{"context": GATE, "state": "success"}]), ci.GREEN)


class WaitTest(RepoCase):
    def wait(self, *states, pull=None, timeout=540):
        """states: one (runs, checks) or error text per look, the last one stays."""
        self.now, self.looks = 0, 0
        fake = self.fake = FakeGh()

        def answer(args):
            path = args[-1]
            if "/pulls/" in path:
                self.looks += 1
                return 0, json.dumps({**self.pull_data, **(pull or {})}), ""
            state = states[min(self.looks, len(states)) - 1]
            if isinstance(state, str):
                return 1, "", state
            runs, checks = state
            key, found = (("workflow_runs", runs) if "/actions/runs?" in path else
                          ("check_runs", checks) if "/check-runs?" in path else ("statuses", []))
            return 0, json.dumps([{"total_count": len(found), key: found}]), ""

        sha = pr_json()["headRefOid"]
        self.pull_data = {"number": 7, "state": "open", "mergeable": True, "head": {"sha": sha}}
        fake.on(["api"], answer)

        def sleep(seconds):
            self.assertGreater(seconds, 0)
            self.now += seconds

        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(lib, "_run_impl", fake), mock.patch.object(ci.time, "sleep", sleep), \
                mock.patch.object(ci.time, "monotonic", lambda: self.now), \
                mock.patch.object(lib, "repo_root", lambda: self.repo), redirect_stdout(out), redirect_stderr(err):
            code = ci.main(["wait", "--pr", "7", "--timeout", str(timeout)])
        self.output = out.getvalue() + err.getvalue()
        return code

    def test_waits_until_green_and_names_the_whole_commit(self):
        running = ([run(conclusion=None)], [check(conclusion=None)])
        self.assertEqual(self.wait(([], []), running, ([run()], [check()])), 0)
        self.assertEqual((self.now, self.looks), (2 * ci.INTERVAL_S, 3))
        self.assertIn("a" * 40, self.output)
        self.assertTrue(all(call[0] == "api" for call in self.fake.calls))

    def test_red_names_check_and_run(self):
        self.assertEqual(self.wait(([run(conclusion="failure")], [check(conclusion="failure")])), 1)
        self.assertIn(f"- {GATE}: failure", self.output)
        self.assertIn("Lauf 1", self.output)

    def test_timeout_asks_for_another_call(self):
        self.assertEqual(self.wait(([run(conclusion=None)], [check(conclusion=None)]), timeout=100), 9)
        self.assertEqual(self.now, 100)
        self.assertIn("ci.py wait --pr 7", self.output)

    def test_missing_gate_ends_early_and_names_a_conflict(self):
        self.assertEqual(self.wait(([], [])), 3)
        self.assertEqual(self.now, ci.MISSING_S)
        self.assertNotIn("Konflikte", self.output)
        self.assertEqual(self.wait(([], []), pull={"mergeable": False}), 3)
        self.assertIn("Konflikte", self.output)

    def test_single_errors_are_tolerated_but_not_a_lasting_one(self):
        self.assertEqual(self.wait("HTTP 502", "HTTP 502", ([run()], [check()])), 0)
        self.assertEqual(self.wait("HTTP 403"), 2)
        self.assertEqual(self.looks, ci.MAX_ERRORS)
        self.assertIn("HTTP 403", self.output)

    def test_closed_pr_is_not_awaited(self):
        self.assertEqual(self.wait(([], []), pull={"state": "closed"}), 2)
        self.assertEqual(self.now, 0)


if __name__ == "__main__":
    unittest.main()
