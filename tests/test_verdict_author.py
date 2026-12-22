"""Verdict, reset and escalation markers count only from accounts with write access."""

import unittest
from unittest import mock

from helpers import lib, FakeGh, RepoCase, comment_json, pr_json, verdict_comment
from test_review import ReviewCase
import build
import merge_audit
import review
import stage_hook as hook

SHA = "a" * 40


def permission(value):
    return {"permission": value}


def not_found(args):
    return 1, "", "gh: x is not a user (HTTP 404)"


class TrustedBodiesTest(unittest.TestCase):
    def bodies(self, comments, fake=None):
        self.fake = fake or FakeGh()
        with mock.patch.object(lib, "_run_impl", self.fake):
            return lib.trusted_bodies(comments)

    def test_owner_counts_without_a_lookup(self):
        mark = verdict_comment("APPROVE")
        self.assertEqual(self.bodies([comment_json(mark)]), [mark])
        self.assertEqual(self.fake.calls, [])

    def test_permission_decides_for_everyone_else(self):
        mark = verdict_comment("APPROVE")
        for value, counts in (("admin", True), ("write", True), ("read", False), ("none", False)):
            for association in ("MEMBER", "COLLABORATOR", "CONTRIBUTOR", "NONE"):
                with self.subTest(value=value, association=association):
                    fake = FakeGh().on(["api"], permission(value))
                    found = self.bodies([comment_json(mark, "someone", association)], fake)
                    self.assertEqual(found, [mark] if counts else [])

    def test_lookup_asks_the_repo_of_the_comment(self):
        comment = comment_json(verdict_comment("APPROVE"), "someone", "NONE")
        comment["url"] = "https://git.example.com/own/other/issues/3#issuecomment-1"
        self.bodies([comment], FakeGh().on(["api"], permission("write")))
        self.assertEqual(self.fake.calls, [["api", "--hostname", "git.example.com",
                                            "repos/own/other/collaborators/someone/permission"]])

    def test_each_author_is_looked_up_once(self):
        comments = [comment_json(verdict_comment("CHANGES"), "someone", "NONE")] * 3
        self.assertEqual(len(self.bodies(comments, FakeGh().on(["api"], permission("write")))), 3)
        self.assertEqual(len(self.fake.calls), 1)

    def test_actions_bot_deleted_and_unknown_accounts_do_not_count(self):
        mark = verdict_comment("APPROVE")
        for login in ("github-actions", "github-actions[bot]", ""):
            with self.subTest(login=login):
                fake = FakeGh().on(["api"], permission("admin"))
                self.assertEqual(self.bodies([comment_json(mark, login, "NONE")], fake), [])
        for comment in ({"body": mark}, {"body": mark, "author": None}):
            self.assertEqual(self.bodies([comment]), [])
        self.assertEqual(self.bodies([comment_json(mark, "some-app", "NONE")],
                                     FakeGh().on(["api"], not_found)), [])

    def test_failed_lookup_is_an_error_not_a_verdict(self):
        fake = FakeGh().on(["api"], lambda args: (1, "", "gh: Server Error (HTTP 500)"))
        with self.assertRaises(lib.FabrikError):
            self.bodies([comment_json(verdict_comment("APPROVE"), "someone", "NONE")], fake)

    def test_comments_without_marker_stay_and_need_no_lookup(self):
        comment = comment_json("Bitte noch den Randfall prüfen.", "someone", "NONE")
        self.assertEqual(self.bodies([comment]), [comment["body"]])
        self.assertEqual(self.fake.calls, [])

    def test_reset_and_escalation_markers_need_write_access(self):
        for mark in (lib.RESET_MARK, lib.DEEP_MARK):
            with self.subTest(mark=mark):
                comment = comment_json(lib.format_marker(mark, {}), "someone", "NONE")
                self.assertEqual(self.bodies([comment], FakeGh().on(["api"], permission("read"))), [])


class HookTest(unittest.TestCase):
    config = lib.load_config(".", "test_paths: [tests/]\n")

    def decide(self, *comments):
        fake = FakeGh().on(["api"], permission("read")).on(
            ["pr", "view"], pr_json(files=["README.md"], comments=comments))
        with mock.patch.object(lib, "_run_impl", fake):
            return hook.decide_merge(lib.pr_info(7), self.config)

    def test_approve_of_a_stranger_does_not_open_the_merge(self):
        decision, reason = self.decide(comment_json(verdict_comment("APPROVE"), "stranger", "NONE"))
        self.assertEqual(decision, hook.DENY)
        self.assertIn("kein Prüfurteil", reason)

    def test_stranger_cannot_override_a_real_verdict(self):
        real, fake = verdict_comment("CHANGES"), comment_json(verdict_comment("APPROVE"), "stranger", "NONE")
        self.assertIn("CHANGES", self.decide(real, fake)[1])
        real, fake = verdict_comment("APPROVE"), comment_json(verdict_comment("CHANGES"), "stranger", "NONE")
        self.assertEqual(self.decide(real, fake)[0], hook.PASS)


class AuditTest(RepoCase):
    def test_approve_of_stranger_or_bot_is_an_incident(self):
        self.write("src/a.py", "x = 1\n")
        sha = self.commit("feature")
        pulls = [{"number": 7, "merge_commit_sha": sha, "head": {"ref": "x"}, "user": {"login": "someone"}}]
        for login in ("stranger", "github-actions"):
            with self.subTest(login=login):
                fake = FakeGh().on(["api"], lambda args: (0, lib.json.dumps(
                    permission("read") if args[-1].endswith("/permission") else pulls), "")).on(
                    ["pr", "view"], pr_json(comments=[comment_json(verdict_comment("APPROVE"), login, "NONE")]))
                with mock.patch.object(lib, "_run_impl", fake):
                    problem, _ = merge_audit.find_problem(self.repo, sha)
                self.assertIn("ohne Prüfurteil", problem)


class ReviewRoundsTest(ReviewCase):
    def test_strangers_neither_reset_nor_use_up_rounds(self):
        self.fake.on(["api"], permission("read"))
        reset = lib.format_marker(lib.RESET_MARK, {"grund": "x"})
        self.issue_comments += [verdict_comment("CHANGES", "s1"), verdict_comment("CHANGES", "s2"),
                                comment_json(reset, "stranger", "NONE"),
                                comment_json(verdict_comment("CHANGES", "s3"), "stranger", "NONE")]
        with mock.patch.object(lib, "_run_impl", self.fake):
            self.assertEqual(review.Context(self.repo, 7).rounds, 2)

    def test_stranger_cannot_use_up_the_escalation(self):
        self.fake.on(["api"], permission("read"))
        mark = lib.format_marker(lib.DEEP_MARK, {"issue": 3})
        self.issue_comments.append(comment_json(mark, "stranger", "NONE"))
        with mock.patch.object(lib, "_run_impl", self.fake):
            self.assertTrue(build.escalation_available(self.repo, 3))
            self.issue_comments.append(mark)
            self.assertFalse(build.escalation_available(self.repo, 3))


del ReviewCase  # sonst liefe die importierte Basisklasse hier mit


if __name__ == "__main__":
    unittest.main()
