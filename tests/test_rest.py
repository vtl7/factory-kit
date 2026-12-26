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


class WriteTest(unittest.TestCase):
    def run_with(self, fake, call, *args, **kw):
        self.fake = fake
        with mock.patch.object(lib, "_run_impl", fake):
            return call(*args, **kw)

    def test_comment_text_is_sent_unchanged(self):
        text = '@datei {owner} :repo "Zitat"\n\n<!-- x --> Umlaut ä\u2028'
        self.run_with(FakeGh(), lib.add_comment, 3, text)
        self.assertEqual(self.fake.writes, [("POST /issues/3/comments", {"body": text})])

    def test_label_names_are_encoded_and_added_together(self):
        self.run_with(FakeGh(), lib.change_labels, 3, [lib.LABEL_STUCK, lib.LABEL_WAITING], [lib.LABEL_CLAUDE_ONLY])
        self.assertEqual(self.fake.writes[0], ("POST /issues/3/labels", {"labels": [lib.LABEL_STUCK, lib.LABEL_WAITING]}))
        self.assertEqual(self.fake.writes[1][0], "DELETE /issues/3/labels/Pr%C3%BCfung%3A%20Claude%20allein")

    def test_unknown_label_is_an_error_and_never_created(self):
        fake = FakeGh()
        fake.missing_labels = {"T3"}
        with self.assertRaisesRegex(lib.FabrikError, "Label T3 fehlt"):
            self.run_with(fake, lib.change_labels, 3, ["T1", "T3"], ["T0"])
        self.assertEqual(fake.writes, [])

    def test_only_a_label_that_is_already_gone_may_fail(self):
        gone = FakeGh().write("DELETE ", lambda data, number: (1, "", "gh: Label does not exist (HTTP 404)"))
        self.run_with(gone, lib.change_labels, 3, [], ["T0", "T1"])
        self.assertEqual(gone.labelled(3), [("-", "T0"), ("-", "T1")])
        for error in ("gh: Not Found (HTTP 404)", "HTTP 403"):
            with self.subTest(error=error), self.assertRaises(lib.FabrikError):
                self.run_with(FakeGh().write("DELETE ", lambda data, number: (1, "", error)), lib.change_labels, 3, [], ["T0"])


class HookTest(RepoCase):
    def test_every_spelling_of_the_repo_reaches_the_check(self):
        for command in ("gh pr merge 7 -R o/x", "gh pr merge 7 --repo=o/x", "gh pr merge -Ro/x 7", "gh pr merge 7 -R=o/x",
                        "gh pr -R o/x merge 7", "gh pr merge 7 \\\n  --squash \\\n  --repo o/x",
                        "GH_REPO=o/x gh pr merge 7", "export GH_REPO='o/x'; gh pr merge 7",
                        "GH_REPO=o/x gh api -X PUT 'repos/{owner}/{repo}/pulls/7/merge'",
                        "GH_REPO=o/y gh pr merge 7 -R o/x"):
            with self.subTest(command=command):
                self.assertEqual(hook.find_targets(command), [("merge", {"ref": "7", "repo": "o/x"})])

    def test_repo_in_a_text_or_without_export_does_not_count(self):
        for command in ("gh pr merge 7 -b 'GH_REPO=o/x'", "gh pr merge 7 -b GH_REPO=o/x", "GH_REPO=o/x; gh pr merge 7",
                        "gh pr merge 7 --subject --repo=o/x"):
            with self.subTest(command=command):
                self.assertEqual(hook.find_targets(command), [("merge", {"ref": "7", "repo": None})])

    def test_merge_hidden_in_another_program_is_found(self):
        self.assertEqual(hook.find_targets("python3 -c \"call('repos/o/r/pulls/7/merge')\""),
                         [("merge", {"ref": "7", "repo": "o/r"})])
        self.assertEqual(len(hook.find_targets("gh pr merge 7 -R o/x; x repos/o/r/pulls/7/merge")), 2)

    def test_merge_with_unreadable_address_is_denied(self):
        fake = FakeGh().pull(pr_json(files=["src/a.py"], comments=[verdict_comment("APPROVE")]))
        for command in ("gh api -X PUT repos/o/r/pulls/$PR/merge", 'gh api -X PUT "repos/$R/pulls/7/merge"',
                        "gh api --method PUT repos/$O/$R/pulls/${PR}/merge", "GH_REPO=$R gh pr merge 7"):
            with self.subTest(command=command), mock.patch.object(lib, "_run_impl", fake):
                self.assertEqual(hook.decide(command, self.repo)[0], hook.DENY)

    def test_auto_merge_route_of_the_cloud_is_always_denied(self):
        fake = FakeGh().pull(pr_json(files=["README.md"], comments=[verdict_comment("APPROVE")]))
        for command in ("gh api -X PUT 'repos/{owner}/{repo}/pulls/7/ccr/auto_merge'",
                        "gh api --method PUT repos/o/r/pulls/$PR/ccr/auto_merge -f merge_method=squash",
                        "curl -X PUT https://api.github.com/repos/o/r/pulls/7/ccr/auto_merge"):
            with self.subTest(command=command), mock.patch.object(lib, "_run_impl", fake):
                decision, reason = hook.decide(command, self.repo)
                self.assertEqual(decision, hook.DENY)
                self.assertIn("Auto-Merge", reason)

    def test_mentioning_a_merge_is_no_merge(self):
        for command in ("gh pr view 7 --repo=o/x", "gh pr list -R o/x", "gh api repos/o/r/pulls/7/merges-x",
                        "echo 'repos/<konto>/<name>/pulls/<PR>/merge'", "gh pr -R o/x view 7"):
            with self.subTest(command=command):
                self.assertEqual(hook.find_targets(command), [])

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
