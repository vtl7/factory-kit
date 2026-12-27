import os
import shutil
import subprocess
import sys
import unittest
from unittest import mock

from helpers import RepoCase, CONFIG, KIT_SCRIPTS, git
import gate

FAILING_TEST = "import sys\nsys.path.insert(0, '.')\nfrom src.calc import double\nassert double(2) == 4\n"


class GateTest(RepoCase):
    def test_green_with_passing_check(self):
        self.write("src/a.py", "x = 1\n")
        self.commit("code")
        result = gate.run_gate(self.repo, "origin/main")
        self.assertTrue(result["green"], result["report"])
        self.assertIn("GATE: GRÜN", result["report"])
        self.assertIn("Stufe: T1", result["report"])

    def test_red_when_check_fails(self):
        git(self.repo, "checkout", "-q", "main")
        self.write(".fabrik/fabrik.yml", CONFIG.replace("sys.exit(0)", "sys.exit(3)"))
        self.commit("strict check")
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(self.repo, "checkout", "-q", "-b", "work2")
        self.write("src/a.py", "x = 1\n")
        self.commit("code")
        result = gate.run_gate(self.repo, "origin/main")
        self.assertFalse(result["green"])
        self.assertIn("Exitcode 3", result["report"])

    def test_check_command_comes_from_base(self):
        # The branch tries to replace a failing check with a passing one: the base wins.
        git(self.repo, "checkout", "-q", "main")
        self.write(".fabrik/fabrik.yml", CONFIG.replace("sys.exit(0)", "sys.exit(5)"))
        base_sha = self.commit("strict")
        git(self.repo, "checkout", "-q", "-b", "cheat")
        self.write(".fabrik/fabrik.yml", CONFIG)
        self.commit("weaken check")
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        result = subprocess.run([sys.executable, KIT_SCRIPTS / "gate.py", "--base", base_sha],
                                cwd=self.repo, capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("Exitcode 5, Konfiguration aus Basis", result.stdout)

    def test_report_uses_risk_mapping_from_base(self):
        self.write(".fabrik/fabrik.yml", CONFIG + "risk:\n  daten_loeschen: [src/cleanup/]\n")
        base = self.commit("map cleanup to T3")
        self.write(".fabrik/fabrik.yml", CONFIG)
        self.write("src/cleanup/purge.py", "limit = 1\n")
        self.commit("change cleanup and remove mapping")
        result = gate.run_gate(self.repo, base)
        self.assertIn("Stufe: T3 (daten_loeschen)", result["report"])

    def test_missing_check_is_red(self):
        git(self.repo, "checkout", "-q", "main")
        self.write(".fabrik/fabrik.yml", "main_branch: main\n")
        self.commit("no check")
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        result = gate.run_gate(self.repo, "origin/main")
        self.assertFalse(result["green"])
        self.assertIn("Prüfbefehl fehlt", result["report"])

    def test_protected_path_change_is_red_but_new_file_is_fine(self):
        git(self.repo, "checkout", "-q", "main")
        self.write("locked/schema.sql", "create table a;\n")
        self.commit("locked")
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(self.repo, "checkout", "-q", "-b", "w")
        self.write("locked/new.sql", "create table b;\n")
        self.commit("add")
        self.assertTrue(gate.run_gate(self.repo, "origin/main")["green"])
        self.write("locked/schema.sql", "drop table a;\n")
        self.commit("change")
        result = gate.run_gate(self.repo, "origin/main")
        self.assertFalse(result["green"])
        self.assertIn("- locked/schema.sql", result["report"])

    def test_red_green_probe_green(self):
        self.write("src/__init__.py", "")
        self.write("src/calc.py", "def double(x):\n    return x * 2\n")
        self.write("tests/test_calc.py", FAILING_TEST)
        self.commit("feature with test")
        result = gate.run_gate(self.repo, "origin/main", behavior_change=True)
        self.assertTrue(result["green"], result["report"])
        self.assertIn("Rot-Grün-Probe grün", result["report"])

    def test_red_green_probe_red_when_test_passes_on_old_code(self):
        git(self.repo, "checkout", "-q", "main")
        self.write("src/__init__.py", "")
        self.write("src/calc.py", "def double(x):\n    return x * 2\n")
        self.commit("feature exists")
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(self.repo, "checkout", "-q", "-b", "w")
        self.write("tests/test_calc.py", FAILING_TEST)
        self.commit("test only")
        result = gate.run_gate(self.repo, "origin/main", behavior_change=True)
        self.assertFalse(result["green"])
        self.assertIn("Tests auf altem Stand grün", result["report"])

    def test_behavior_change_without_tests_is_red(self):
        self.write("src/a.py", "x = 2\n")
        self.commit("code")
        result = gate.run_gate(self.repo, "origin/main", behavior_change=True)
        self.assertFalse(result["green"])
        self.assertIn("ohne neue oder geänderte Tests", result["report"])

    def test_large_slice_warns(self):
        self.write("src/big.py", "".join(f"x{i} = {i}\n" for i in range(200)))
        self.commit("big")
        report = gate.run_gate(self.repo, "origin/main")["report"]
        self.assertIn("Warnung: Scheibe mit 200", report)

    def test_slice_base_limits_probe_to_current_slice(self):
        self.write("src/__init__.py", "")
        self.write("src/calc.py", "def double(x):\n    return x * 2\n")
        self.write("tests/test_calc.py", FAILING_TEST)
        first = self.commit("slice 1")
        self.write("src/other.py", "y = 1\n")
        self.commit("slice 2 without test")
        result = gate.run_gate(self.repo, "origin/main", slice_base=first, behavior_change=True)
        self.assertFalse(result["green"])


EQUIVALENCE_CONFIG = CONFIG + 'equivalence: "python3 show.py"\n'
SHOW = "import sys\nsys.path.insert(0, '.')\nfrom src.calc import double\nprint(double(2), double(5))\n"


class EquivalenceTest(RepoCase):
    config = EQUIVALENCE_CONFIG

    def setUp(self):
        super().setUp()
        git(self.repo, "checkout", "-q", "main")
        self.write("src/__init__.py", "")
        self.write("src/calc.py", "def double(x):\n    return x * 2\n")
        self.write("show.py", SHOW)
        self.commit("feature")
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(self.repo, "checkout", "-q", "-b", "refactor")

    def test_green_when_output_stays_the_same(self):
        self.write("src/calc.py", "def double(x):\n    return x + x\n")
        self.commit("refactor")
        result = gate.run_gate(self.repo, "origin/main")
        self.assertTrue(result["green"], result["report"])
        self.assertIn("Gleichheitsprobe grün", result["report"])

    def test_red_with_diff_when_output_changes(self):
        self.write("src/calc.py", "def double(x):\n    return x * 3\n")
        self.commit("broken refactor")
        result = gate.run_gate(self.repo, "origin/main")
        self.assertFalse(result["green"])
        self.assertIn("Gleichheitsprobe rot", result["report"])
        self.assertIn("-4 10", result["report"])
        self.assertIn("+6 15", result["report"])
        self.assertIn("Gleichheitsprobe rot", result["review_report"])

    def test_compares_whole_change_against_merge_base(self):
        self.write("src/calc.py", "def double(x):\n    return x * 3\n")
        first = self.commit("slice 1 changes output")
        self.write("src/other.py", "y = 1\n")
        self.commit("slice 2")
        result = gate.run_gate(self.repo, "origin/main", slice_base=first)
        self.assertFalse(result["green"], result["report"])

    def test_red_when_command_fails_on_new_state(self):
        self.write("src/calc.py", "def double(x):\n    raise ValueError(x)\n")
        self.commit("crash")
        result = gate.run_gate(self.repo, "origin/main")
        self.assertFalse(result["green"])
        self.assertIn("auf neuem Stand nicht auswertbar", result["report"])

    def test_red_when_command_fails_on_old_state(self):
        git(self.repo, "checkout", "-q", "main")
        self.write("show.py", "raise SystemExit(4)\n")
        self.commit("broken show")
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(self.repo, "checkout", "-q", "-b", "w")
        self.write("show.py", SHOW)
        self.commit("fix show")
        result = gate.run_gate(self.repo, "origin/main")
        self.assertFalse(result["green"])
        self.assertIn("auf altem Stand nicht auswertbar", result["report"])

    def probe(self, command, old=None, new=None):
        """Run only the probe, with show.txt committed as given on the old and the new state."""
        if old is not None:
            (self.repo / "show.txt").write_bytes(old)
            self.commit("old output")
            git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
            (self.repo / "show.txt").write_bytes(new)
        self.write("marker", "x")
        self.commit("new output")
        return gate.equivalence(self.repo, "origin/main", {"equivalence": command}, 60)

    def test_line_endings_and_undecodable_bytes_count(self):
        for old, new, green in ((b"a\r\n", b"a\n", False), (b"\xff\n", b"\xfe\n", False), (b"\xff\r\n", b"\xff\r\n", True)):
            with self.subTest(old=old, new=new):
                ok, message, diff = self.probe("cat show.txt", old, new)
                self.assertEqual(ok, green, message)
                self.assertEqual(bool(diff), not green)
                self.write("marker", repr(old))
                self.commit("next")

    def test_same_failure_on_both_states_is_red(self):
        ok, message, _ = self.probe("echo gleich; exit 1")
        self.assertFalse(ok)
        self.assertIn("nicht auswertbar", message)

    def test_command_cannot_change_the_work_tree(self):
        self.write("src/calc.py", "uncommitted\n")
        ok, message, _ = gate.equivalence(self.repo, "origin/main", {
            "equivalence": "python3 show.py && echo kaputt > src/calc.py"}, 60)
        self.assertTrue(ok, message)
        self.assertEqual((self.repo / "src/calc.py").read_text(), "uncommitted\n")

    def test_locked_worktree_is_removed(self):
        ok, message, _ = self.probe('git worktree lock "$PWD" && echo gleich')
        self.assertTrue(ok, message)
        self.assertEqual(len(git(self.repo, "worktree", "list").splitlines()), 1)

    def changed_behavior(self):
        self.write("show2.py", "from src.calc import double\nprint(double(2))\n")
        self.write(".gitignore", ".venv\n__pycache__\n")
        self.commit("show2")
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        self.write("src/calc.py", "def double(x):\n    return x * 3\n")
        self.commit("changed")

    def test_variables_into_the_work_tree_do_not_hide_a_change(self):
        self.changed_behavior()
        link = self.repo.parent / "link"
        link.symlink_to(self.repo)
        for path in (self.repo / "src", link / "src", f"/opt/lib://opt/extra:{self.repo}/src"):
            with self.subTest(path=path), mock.patch.dict(os.environ, PYTHONPATH=str(path)):
                ok, message, _ = gate.equivalence(self.repo, "origin/main", {
                    "equivalence": f"'{sys.executable}' -c 'import calc; print(calc.double(2))'"}, 60)
                self.assertFalse(ok)
                self.assertIn("nicht auswertbar", message)
                ok, message, diff = gate.equivalence(self.repo, "origin/main", {
                    "equivalence": f"PYTHONPATH=src '{sys.executable}' -c 'import calc; print(calc.double(2))'"}, 60)
                self.assertFalse(ok)
                self.assertIn("+6", diff)

    def test_activated_environment_does_not_hide_a_change(self):
        self.changed_behavior()
        python = self.repo / ".venv/bin/python3"
        python.parent.mkdir(parents=True)
        # Like an editable install: this python always sees the sources of the work tree.
        python.write_text(f"#!/bin/sh\ncd '{self.repo}' && exec '{sys.executable}' -\n")
        python.chmod(0o755)
        path = f"{python.parent}{os.pathsep}{os.environ['PATH']}"
        with mock.patch.dict(os.environ, PATH=path, VIRTUAL_ENV=str(self.repo / ".venv")):
            ok, message, _ = gate.equivalence(self.repo, "origin/main", {"equivalence": "python3 - < show2.py"}, 60)
        self.assertFalse(ok)
        self.assertIn("andere Ausgabe", message)

    def test_command_cannot_change_installed_dependencies(self):
        (self.repo / ".venv").mkdir()
        (self.repo / ".venv/version").write_text("neu")
        (self.repo / ".git/info/exclude").write_text(".venv\n")
        ok, message, _ = self.probe("mkdir .venv && echo alt > .venv/version && echo gleich")
        self.assertTrue(ok, message)
        self.assertEqual((self.repo / ".venv/version").read_text(), "neu")

    def test_probe_environment_is_small_and_fixed(self):
        outside = self.repo.parent / "outside"
        (outside / "bin").mkdir(parents=True)
        (self.repo / ".venv").symlink_to(outside)
        link = self.repo.parent / "link"
        link.symlink_to(self.repo)
        keep = ["/usr/bin", "node_modules/.bin", f"{self.repo}-other/bin"]
        path = os.pathsep.join([f"{self.repo}/bin", keep[0], f"{link}/bin", keep[1], f"{outside}/bin", keep[2]])
        with mock.patch.dict(os.environ, {"PATH": path, "HOME": "/h", "LC_ALL": "C", "HTTPS_PROXY": "p",
                                          "CC": f"cc -I{self.repo}", "VIRTUAL_ENV": "/v", "GH_TOKEN": "t"}, clear=True):
            env = gate.probe_env(self.repo)
        self.assertEqual(env, {"PATH": os.pathsep.join(keep), "HOME": "/h", "LC_ALL": "C", "HTTPS_PROXY": "p"})

    def test_skipped_with_behavior_change(self):
        self.write("src/calc.py", "def double(x):\n    return x * 3\n")
        self.write("tests/test_calc.py", "import sys\nsys.path.insert(0, '.')\n"
                   "from src.calc import double\nassert double(2) == 6\n")
        self.commit("intended change with test")
        result = gate.run_gate(self.repo, "origin/main", behavior_change=True)
        self.assertTrue(result["green"], result["report"])
        self.assertNotIn("Gleichheitsprobe", result["report"])

    def test_command_comes_from_base(self):
        self.write(".fabrik/fabrik.yml", CONFIG + 'equivalence: "true"\n')
        self.write("src/calc.py", "def double(x):\n    return x * 3\n")
        self.commit("weaken probe")
        result = gate.run_gate(self.repo, "origin/main")
        self.assertFalse(result["green"])
        self.assertIn("`python3 show.py`", result["report"])

    def test_no_probe_without_command(self):
        git(self.repo, "checkout", "-q", "main")
        self.write(".fabrik/fabrik.yml", CONFIG)
        self.commit("no probe")
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(self.repo, "checkout", "-q", "-b", "w")
        self.write("src/calc.py", "def double(x):\n    return x * 3\n")
        self.commit("change")
        result = gate.run_gate(self.repo, "origin/main")
        self.assertTrue(result["green"], result["report"])
        self.assertNotIn("Gleichheitsprobe", result["report"])


class SelfTestTest(RepoCase):
    def install(self):
        shutil.copytree(KIT_SCRIPTS, self.repo / ".claude/fabrik", ignore=shutil.ignore_patterns("__pycache__"))
        self.commit("kit")

    def as_base(self):
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")

    def test_kit_change_runs_the_self_test(self):
        self.install()
        result = gate.run_gate(self.repo, "origin/main")
        self.assertTrue(result["green"], result["report"])
        self.assertIn("Selbsttest des Kits: grün", result["report"])
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")

    def test_broken_promise_makes_the_gate_red(self):
        self.install()
        self.as_base()
        path = ".claude/fabrik/daten.py"
        text = (self.repo / path).read_text(encoding="utf-8")
        self.assertEqual(text.count('!= "PRIVATE"'), 1)
        self.write(path, text.replace('!= "PRIVATE"', '== "NIE"'))
        self.commit("send anywhere")
        result = gate.run_gate(self.repo, "origin/main")
        self.assertFalse(result["green"])
        for report in (result["report"], result["review_report"]):
            self.assertIn("Selbsttest des Kits: rot (Exitcode 1)", report)
            self.assertIn("test_nothing_goes_to_public_or_unverifiable_targets", report)

    def test_other_changes_do_not_run_it(self):
        self.install()
        self.as_base()
        self.write("src/a.py", "x = 1\n")
        self.commit("code")
        self.assertNotIn("Selbsttest", gate.run_gate(self.repo, "origin/main")["report"])

    def test_missing_self_test_warns_so_a_kit_update_can_be_reverted(self):
        self.install()
        self.as_base()
        (self.repo / gate.SELF_TEST).unlink()
        self.commit("older kit")
        result = gate.run_gate(self.repo, "origin/main")
        self.assertTrue(result["green"], result["report"])
        self.assertIn("Selbsttest nicht gelaufen", result["review_report"])


if __name__ == "__main__":
    unittest.main()
