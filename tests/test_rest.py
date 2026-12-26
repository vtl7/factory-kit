"""Reads from GitHub go over REST: whole lists, the right PR, no GraphQL."""

import json
import unittest
from unittest import mock

from helpers import FakeGh, RepoCase, git, lib, pr_json, verdict_comment
import stage_hook as hook

HERE = "repos/{owner}/{repo}"


def check(conclusion="SUCCESS", **extra):
    return {"__typename": "CheckRun", "name": lib.GATE_CHECK_NAME, "status": "COMPLETED", "conclusion": conclusion, **extra}


class ReadTest(RepoCase):
    def info(self, pull, ref=7, repo=None, **kw):
        self.fake = pull if isinstance(pull, FakeGh) else FakeGh().pull(pull)
        with mock.patch.object(lib, "_run_impl", self.fake):
            return lib.pr_info(ref, repo, cwd=self.repo, **kw)

    def test_lists_longer_than_a_page_are_read_completely(self):
        comments = [f"Hinweis {n}" for n in range(250)] + [verdict_comment("APPROVE")]
        files = [f"src/{n}.py" for n in range(250)] + ["src/auth/last.py"]
        info = self.info(pr_json(comments=comments, files=files, checks=[check()] * 101))
        self.assertEqual((info["comments"], info["files"], len(info["checks"])), (comments, files, 101))
        with mock.patch.object(lib, "_run_impl", FakeGh().issue({"comments": comments})):
            self.assertEqual(lib.issue_comments(3), comments)

    def test_incomplete_lists_are_an_error(self):
        short = {"files": [{"filename": "README.md"}], "check-runs": {"total_count": 2, "check_runs": [{}]}}
        for part, page in short.items():
            with self.subTest(part=part):
                fake = FakeGh().pull(pr_json(files=["README.md", "src/auth/a.py"]))
                real = fake._rest
                fake._rest = lambda args: (0, json.dumps([page]), "") if part in args[-1] else real(args)
                with self.assertRaisesRegex(lib.FabrikError, "unvollständig"):
                    self.info(fake)

    def test_only_requested_parts_are_read(self):
        info = self.info(pr_json(files=["a"], comments=["b"]), parts=())
        self.assertEqual((info["files"], info["comments"], info["checks"]), ([], [], []))
        self.assertEqual(self.fake.calls, [["api", f"{HERE}/pulls/7"]])

    def test_newest_check_run_decides_whatever_the_order(self):
        old = check("FAILURE", started_at="2026-01-01T10:00:00Z")
        new = check(started_at="2026-01-01T11:00:00Z")
        for checks in ([old, new], [new, old]):
            self.assertEqual(lib.gate_state(self.info(pr_json(checks=checks))["checks"]), "success")
        running = {"__typename": "CheckRun", "name": lib.GATE_CHECK_NAME, "status": "QUEUED", "conclusion": None}
        for checks in ([old, running], [running, old]):  # not started yet: newer than any that was
            self.assertEqual(lib.gate_state(self.info(pr_json(checks=checks))["checks"]), "pending")

    def test_commit_status_counts_as_gate(self):
        for state, expected in (("SUCCESS", "success"), ("PENDING", "pending"), ("ERROR", "failure")):
            status = {"__typename": "StatusContext", "context": lib.GATE_CHECK_NAME, "state": state}
            self.assertEqual(lib.gate_state(self.info(pr_json(checks=[status]))["checks"]), expected)

    def test_pr_by_number_address_and_branch(self):
        pull = pr_json()
        for ref in (7, "7", "#7", "work", None):
            with self.subTest(ref=ref):
                self.assertEqual(self.info(pull, ref)["number"], 7)
        self.info({**pull, "url": "https://git.example.com/other/repo/pull/7"},
                  "https://git.example.com/other/repo/pull/7/files", "o/r")
        self.assertEqual(self.fake.calls[0], ["api", "--hostname", "git.example.com", "repos/other/repo/pulls/7"])

    def test_branch_without_exactly_one_open_pr_is_an_error(self):
        git(self.repo, "checkout", "-q", "-b", "local")
        for ref in ("other", "$PR", "owner:work", None):
            with self.subTest(ref=ref), self.assertRaisesRegex(lib.FabrikError, "PR-Nummer"):
                self.info(pr_json(), ref)
        # Der Branch heißt bei GitHub anders als lokal.
        git(self.repo, "config", "branch.local.merge", "refs/heads/work")
        self.assertEqual(self.info(pr_json(), None)["number"], 7)

    def test_branch_name_cannot_break_the_query(self):
        git(self.repo, "checkout", "-q", "-b", "repo-x/{owner}&state=all")
        with self.assertRaises(lib.FabrikError):
            self.info(pr_json(), None)
        self.assertEqual(self.fake.calls[0][-1], f"{HERE}/pulls?state=open&head={{owner}}%3A"
                                                 "repo-x%2F%7Bowner%7D%26state%3Dall&per_page=100")

    def test_unreadable_repo_name_is_an_error(self):
        for repo in ("o", "a/b/c/d", "$REPO", "o/r?x=1", "{owner}/other"):
            with self.subTest(repo=repo), self.assertRaisesRegex(lib.FabrikError, "Repo"):
                self.info(pr_json(), 7, repo)
        self.assertEqual(self.info(pr_json(), 7, "https://github.com/o/r.git")["number"], 7)
        self.assertEqual(self.fake.calls[0], ["api", "--hostname", "github.com", "repos/o/r/pulls/7"])

    def test_error_names_the_address(self):
        with self.assertRaisesRegex(lib.FabrikError, "pulls/8.*404"):
            self.info(pr_json(), 8)


class HookTest(RepoCase):
    def test_merge_over_rest_with_placeholders_is_judged_like_gh_pr_merge(self):
        for verdict, files, expected in (("APPROVE", ["src/a.py"], hook.PASS), ("APPROVE", ["src/auth/a.py"], hook.ASK),
                                         ("CHANGES", ["src/a.py"], hook.DENY)):
            fake = FakeGh().pull(pr_json(files=files, comments=[verdict_comment(verdict)]))
            for command in ("gh pr merge 7 --squash", "gh api -X PUT 'repos/{owner}/{repo}/pulls/7/merge'",
                            "gh api -X PUT repos/o/r/pulls/7/merge"):
                with self.subTest(command=command, verdict=verdict), mock.patch.object(lib, "_run_impl", fake):
                    self.assertEqual(hook.decide(command, self.repo)[0], expected)


if __name__ == "__main__":
    unittest.main()
