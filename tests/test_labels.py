"""labels.py removes column labels of the kit and nothing else."""

import contextlib
import io
import unittest
from unittest import mock

from helpers import FakeGh, RepoCase, lib
import labels


class LabelsTest(RepoCase):
    def call(self, fake, *argv):
        out = io.StringIO()
        with mock.patch.object(lib, "_run_impl", fake), mock.patch.object(lib, "repo_root", return_value=self.repo), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                code = labels.main(list(argv))
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue()

    def test_column_labels_are_removed(self):
        fake = FakeGh()
        code, _ = self.call(fake, "remove", "3", "In Arbeit", "Stapel")
        self.assertEqual(code, 0)
        self.assertEqual(fake.labelled(3), [("-", "In Arbeit"), ("-", "Stapel")])

    def test_label_that_is_not_set_is_no_error(self):
        fake = FakeGh().write("DELETE ", lambda data, number: (1, "", "gh: Label does not exist (HTTP 404)"))
        self.assertEqual(self.call(fake, "remove", "3", "Stapel")[0], 0)

    def test_protected_labels_stay(self):
        for name in ("T3", lib.LABEL_INCIDENT, lib.LABEL_CLAUDE_ONLY, lib.LABEL_STUCK, lib.LABEL_URGENT):
            with self.subTest(label=name):
                fake = FakeGh()
                self.assertEqual(self.call(fake, "remove", "3", "Stapel", name)[0], 2)
                self.assertEqual(fake.writes, [])

    def test_refusal_of_github_is_reported(self):
        fake = FakeGh().write("DELETE ", lambda data, number: (1, "", "HTTP 403"))
        code, out = self.call(fake, "remove", "3", "Stapel")
        self.assertEqual(code, 1)
        self.assertIn("403", out)


if __name__ == "__main__":
    unittest.main()
