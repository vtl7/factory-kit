"""Data repo: set up, register, send. A bare repo stands in for GitHub."""

import io
import json
import os
import subprocess
import sys
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from helpers import ROOT, FakeGh, RepoCase, git, lib, quota_json
from test_build import BuildCase
from test_codex_guard import GuardCase
from test_init import InitCase
import daten
import events
import review
import usage

DATA = "own/daten"
MISSING = (1, "", "GraphQL: Could not resolve to a Repository with the name 'own/daten'.")
FAKE_GH = """#!/bin/sh
case "$1 $2" in
  "repo view")
    case "$*" in
      *visibility*) echo '{"visibility":"PRIVATE"}';;
      *) echo "own/probe";;
    esac;;
  "repo clone") exec git clone -q "$FAKE_REMOTE" "$4";;
  "issue view") echo '{"title":"Ein Auftrag","body":"Ziel"}';;
esac
"""


class Remote:
    """Answers the gh calls of daten.py for one bare repo."""

    def __init__(self, path):
        self.path, self.visibility = path, "PRIVATE"
        self.view = None

    def attach(self, fake):
        return (fake.on(["repo", "view"], self.show).on(["repo", "create"], self.create)
                .on(["repo", "clone"], self.clone))

    def show(self, args):
        if self.view:
            return self.view
        return (0, json.dumps({"visibility": self.visibility}), "") if self.path.exists() else MISSING

    def create(self, args):
        assert "--private" in args
        self.init()
        return 0, "", ""

    def init(self):
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.path)], check=True)

    def clone(self, args):
        return lib_real(["git", "clone", "-q", str(self.path), args[3]])

    def files(self):
        out = git(self.path, "ls-tree", "-r", "--name-only", "main")
        return out.split()

    def read(self, name):
        return git(self.path, "show", f"main:{name}")

    def events(self):
        rows = []
        for name in self.files():
            if name.startswith("ereignisse/"):
                rows += [json.loads(line) for line in self.read(name).splitlines()]
        for row in rows:
            events.check(row)
        return rows


lib_real = lib._run_impl


class DataCase(RepoCase):
    def setUp(self):
        super().setUp()
        git(self.repo, "remote", "add", "origin", "https://example.com/own/probe.git")
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.repo)
        self.remote = Remote(self.tmp / "remote.git")
        self.fake = self.remote.attach(FakeGh())
        patcher = mock.patch.object(lib, "_run_impl", self.fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.settings = self.tmp / "daten.yml"

    def call(self, *args, code=0):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(daten.main(list(args)), code, out.getvalue())
        return out.getvalue()

    def set_up(self, *args, code=0):
        return self.call("einrichten", "--repo", DATA, *args, code=code)

    def log(self, count=1, event="lauf_ende", **options):
        for _ in range(count):
            usage.log(self.repo, event, "codex", "pruefen", lib.parse_quota(quota_json(5)), **options)

    def buffer(self, repo="own/probe"):
        path = events.buffer_path(self.tmp, repo)
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    def quietly(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            daten.send_quietly(self.repo)
        self.assertEqual(out.getvalue(), "")
        return err.getvalue()


class SetUpTest(DataCase):
    def test_creates_private_repo_and_registers_the_project(self):
        out = self.set_up()
        self.assertIn("angelegt", out)
        self.assertEqual(self.remote.files(), ["projekte.yml", "schema.md"])
        entry = lib.load_yaml(self.remote.read("projekte.yml"))["probe"]
        self.assertEqual((entry["repo"], entry["kit_version"]),
                         ("own/probe", (ROOT / "kit/VERSION").read_text().split()[0]))
        self.assertRegex(entry["seit"], r"^\d{4}-\d\d-\d\d$")
        self.assertEqual(daten.load_settings()[0], DATA)

    def test_second_call_changes_nothing(self):
        self.set_up()
        head, settings = git(self.remote.path, "rev-parse", "main"), self.settings.read_bytes()
        self.assertNotIn("angelegt", self.set_up())
        self.assertEqual(git(self.remote.path, "rev-parse", "main"), head)
        self.assertEqual(self.settings.read_bytes(), settings)

    def test_empty_private_repo_is_used(self):
        self.remote.init()
        self.set_up()
        self.assertFalse(self.fake.called("repo", "create"))
        self.assertIn("schema.md", self.remote.files())

    def test_refuses_public_foreign_or_unclear_repos(self):
        self.remote.init()
        for visibility in ("PUBLIC", "INTERNAL"):
            with self.subTest(visibility=visibility):
                self.remote.visibility = visibility
                self.assertIn("nicht privat", self.set_up(code=2))
        self.remote.visibility = "PRIVATE"
        self.remote.view = (1, "", "error connecting to api.github.com")
        self.assertIn("nicht feststellen", self.set_up(code=2))
        self.assertFalse(self.fake.called("repo", "create"))
        self.assertFalse(self.fake.called("repo", "clone"))
        self.remote.view = None
        for branch in ("trunk", "main"):
            with self.subTest(branch=branch):
                git(self.repo, "push", "-q", str(self.remote.path), f"work:{branch}")
                before = git(self.remote.path, "for-each-ref")
                self.assertIn("kein Daten-Repo", self.set_up(code=2))
                self.assertEqual(git(self.remote.path, "for-each-ref"), before)
        self.assertFalse(self.settings.exists())
        self.assertIn("Form", self.call("einrichten", "--repo", "ohne-konto", code=2))

    def test_refuses_a_second_data_repo_and_a_newer_format(self):
        self.set_up()
        self.assertIn("schon ein anderes", self.call("einrichten", "--repo", "own/zweites", code=2))
        self.log()
        with mock.patch.object(events, "SCHEMA", 2):
            self.assertIn("Formatversion 1", self.call("senden", code=2))

    def test_switched_off_project_is_not_registered(self):
        self.write(lib.CONFIG_PATH, "daten: aus\n")
        self.assertIn("sammelt nicht", self.set_up())
        self.assertNotIn("probe", self.remote.read("projekte.yml"))
        self.assertIsNone(daten.register(self.repo))

    def test_identifier_is_never_used_twice(self):
        self.set_up()
        git(self.repo, "remote", "set-url", "origin", "https://example.com/other/Probe.git")
        with self.assertRaisesRegex(lib.FabrikError, "--kennung"):
            daten.register(self.repo)
        for bad in ("../x", "a b", "a:b", "-x"):
            with self.subTest(bad=bad), self.assertRaisesRegex(lib.FabrikError, "Ungültige Kennung"):
                daten.register(self.repo, bad)
        self.assertEqual(daten.register(self.repo, "zweite"), "zweite")
        self.assertEqual(daten.register(self.repo), "zweite")
        with self.assertRaisesRegex(lib.FabrikError, "schon als 'zweite'"):
            daten.register(self.repo, "dritte")
        self.assertEqual(set(lib.load_yaml(self.remote.read("projekte.yml"))), {"probe", "zweite"})


class SendTest(DataCase):
    def test_sends_by_project_month_and_source(self):
        self.log(2, issue=3)  # from before the setup
        self.set_up()
        self.assertIn("Gesendet: 2", self.call("senden"))
        rows = self.remote.events()
        source = daten.load_settings()[1]
        self.assertEqual({name for name in self.remote.files() if "ereignisse" in name},
                         {f"ereignisse/probe/{row['zeit'][:7]}/{source}.jsonl" for row in rows})
        self.assertEqual([row["projekt"] for row in rows], ["probe", "probe"])
        self.assertEqual(self.buffer(), [])
        self.assertIn("Puffer ist leer", self.call("senden"))

    def test_other_projects_stay_in_the_buffer(self):
        self.set_up()
        git(self.repo, "remote", "set-url", "origin", "https://example.com/own/fremd.git")
        self.log()
        self.assertIn("Gesendet: 0", self.call("senden"))
        self.assertEqual(len(self.buffer("own/fremd")), 1)
        self.assertEqual(self.remote.events(), [])
        self.assertIn("own/fremd: 1 Ereignisse", self.call("status"))

    def test_nothing_leaves_unless_the_repo_is_private(self):
        self.set_up()
        self.log()
        head = git(self.remote.path, "rev-parse", "main")
        for view in ((0, '{"visibility":"PUBLIC"}', ""), (0, '{"visibility":"INTERNAL"}', ""), (0, "{}", ""),
                     (0, "kaputt", ""), (1, "", "offline"), MISSING):
            with self.subTest(view=view):
                self.remote.view = view
                self.call("senden", code=2)
                self.assertIn("Warnung", self.quietly())
                self.assertEqual(git(self.remote.path, "rev-parse", "main"), head)
                self.assertEqual(len(self.buffer()), 1)

    def test_rejected_lines_stay_local_and_are_counted(self):
        self.set_up()
        self.log()
        path = events.buffer_path(self.tmp, "own/probe")
        good = self.buffer()[0]
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(dict(json.loads(good), grund="Geheimer Text")) + "\n{kaputt\n[1]\n")
        self.assertIn("Gesendet: 1, schon vorhanden: 0, abgelehnt: 3", self.call("senden"))
        self.assertEqual(len(self.remote.events()), 1)
        self.assertEqual(self.buffer(), [])
        self.assertIn("Geheimer Text", (path.parent / "abgelehnt.jsonl").read_text(encoding="utf-8"))
        self.assertIn("3 abgelehnt", self.call("status"))

    def test_oversized_number_does_not_block_the_buffer(self):
        self.set_up()
        self.log()
        path = events.buffer_path(self.tmp, "own/probe")
        bad = json.dumps(dict(json.loads(self.buffer()[0]), zaehler={"punkte": 10**400}))
        path.write_text(bad + "\n" + path.read_text(encoding="utf-8"), encoding="utf-8")
        self.assertIn("Gesendet: 1, schon vorhanden: 0, abgelehnt: 1", self.call("senden"))
        self.assertEqual(self.buffer(), [])
        self.assertEqual((path.parent / "abgelehnt.jsonl").read_text(encoding="utf-8"), bad + "\n")

    def test_abort_before_or_after_the_push_loses_and_doubles_nothing(self):
        self.set_up()
        self.log(2)
        push = daten.Store.git

        def before(store, *args, **options):
            if args[0] == "push":
                raise KeyboardInterrupt
            return push(store, *args, **options)

        with mock.patch.object(daten.Store, "git", before), self.assertRaises(KeyboardInterrupt):
            daten.send()
        self.assertEqual((len(self.buffer()), self.remote.events()), (2, []))
        with mock.patch.object(daten, "_drop", side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            daten.send()
        self.assertEqual((len(self.buffer()), len(self.remote.events())), (2, 2))
        (self.tmp / "daten/own%2Fdaten/repo/.git/index.lock").write_text("")  # left by a killed git
        self.log()
        self.assertIn("Gesendet: 1, schon vorhanden: 2", self.call("senden"))
        self.assertEqual((self.buffer(), len(self.remote.events())), ([], 3))

    def test_events_written_while_sending_stay(self):
        self.set_up()
        self.log()
        real = daten.Store.git

        def slow(store, *args, **options):
            if args[0] == "push":
                writer = threading.Thread(target=self.log)
                writer.start()
                writer.join(10)
                self.assertFalse(writer.is_alive(), "Senden blockiert das Protokoll")
            return real(store, *args, **options)

        with mock.patch.object(daten.Store, "git", slow):
            daten.send()
        self.assertEqual((len(self.buffer()), len(self.remote.events())), (1, 1))
        daten.send()
        self.assertEqual((len(self.buffer()), len(self.remote.events())), (0, 2))

    def test_another_machine_was_faster(self):
        self.set_up()
        self.log()
        real, pushes = daten.Store.git, []
        other = self.tmp / "other"

        def racing(store, *args, **options):
            if args[0] == "push":
                pushes.append(args)
                if len(pushes) == 1:
                    git(self.tmp, "clone", "-q", str(self.remote.path), str(other))
                    (other / "ereignisse/probe/2026-01").mkdir(parents=True)
                    row = {"schema": 1, "zeit": "2026-01-02T03:04:05+01:00", "ereignis": "lauf_ende"}
                    (other / "ereignisse/probe/2026-01/aaaaaaaaaaaa.jsonl").write_text(json.dumps(row) + "\n")
                    git(other, "add", "-A")
                    git(other, "commit", "-q", "-m", "x")
                    git(other, "push", "-q", "origin", "main")
            return real(store, *args, **options)

        with mock.patch.object(daten.Store, "git", racing):
            daten.send()
        self.assertEqual(len(pushes), 2)
        self.assertFalse([arg for args in pushes for arg in args if "force" in arg or arg.startswith("+")])
        self.assertEqual(len(self.remote.events()), 2)
        self.assertEqual(self.buffer(), [])

    def test_no_personal_data_in_files_or_commits(self):
        with mock.patch.dict(os.environ, GIT_AUTHOR_NAME="Erika Beispiel", GIT_AUTHOR_EMAIL="erika@example.com",
                             GIT_COMMITTER_NAME="Erika Beispiel", GIT_COMMITTER_EMAIL="erika@example.com"):
            self.set_up()
            self.log()
            daten.send()
        people = set(git(self.remote.path, "log", "main", "--format=%an <%ae>%n%cn <%ce>").split("\n")) - {""}
        self.assertEqual(people, {"fabrik-daten <fabrik-daten@example.com>"})
        self.assertRegex(daten.load_settings()[1], r"^[0-9a-f]{12}$")

    def test_adopting_again_creates_no_doubles(self):
        self.set_up()
        self.log(2)
        daten.send()
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(usage.main(["uebernehmen"]), 0)
        self.assertIn("Übernommen: 0, schon vorhanden: 2", out.getvalue())
        events.adopt(self.usage_log, "own/probe")  # even if the local clone is unknown
        self.assertEqual(len(self.buffer()), 2)
        daten.send()
        self.assertEqual(len(self.remote.events()), 2)

    def test_status_without_and_with_data_repo(self):
        self.log()
        self.assertIn("nicht eingerichtet", self.call("status"))
        self.assertIn("Erst 'fabrik daten einrichten'", self.call("senden", code=2))
        self.set_up()
        self.assertIn("Letzter Versand: noch keiner", self.call("status"))
        self.call("senden")
        out = self.call("status")
        self.assertRegex(out, r"Letzter Versand: \d{4}-")
        self.assertIn("own/probe: 0 Ereignisse, 0 Bytes", out)
        self.assertIn("probe: own/probe, seit", out)
        self.assertIn(DATA, out)


class QuietSendTest(DataCase):
    def test_silent_without_data_repo_or_when_switched_off(self):
        self.log()
        self.assertEqual(self.quietly(), "")
        self.assertEqual(self.fake.calls, [])
        self.set_up()
        self.write(lib.CONFIG_PATH, "daten: aus\n")
        self.fake.calls.clear()
        self.assertEqual(self.quietly(), "")
        self.assertEqual((self.fake.calls, len(self.buffer())), ([], 1))

    def test_time_limit_ends_a_hanging_call(self):
        self.set_up()
        self.log()

        def hang(args, cwd=None, input_text=None, timeout=None):
            self.assertLessEqual(timeout, daten.AUTO_LIMIT_S)
            raise subprocess.TimeoutExpired(args, timeout)

        with mock.patch.object(lib, "_run_impl", hang):
            self.assertIn("Zeitlimit", self.quietly())
        with mock.patch.object(daten, "AUTO_LIMIT_S", 0):
            self.assertIn("Zeitlimit", self.quietly())
        self.assertEqual(len(self.buffer()), 1)

    def test_busy_clone_is_left_for_the_next_time(self):
        self.set_up()
        self.log()
        with daten.store_lock(True):
            self.assertEqual(self.quietly(), "")
        self.assertEqual(len(self.buffer()), 1)
        self.assertEqual(self.quietly(), "")
        self.assertEqual(len(self.remote.events()), 1)


class ReviewSendTest(GuardCase):
    def test_review_sends_and_keeps_its_result(self):
        git(self.repo, "remote", "add", "origin", "https://example.com/own/probe.git")
        remote = Remote(self.tmp / "remote.git")
        remote.attach(self.fake)
        with mock.patch.object(lib, "_run_impl", self.fake), redirect_stdout(io.StringIO()):
            daten.main(["einrichten", "--repo", DATA])
        self.assertEqual(self.call("run", "--pr", "7")[0], 0)
        self.assertEqual([row["ereignis"] for row in remote.events()], ["lauf_start", "lauf_ende"])
        remote.visibility = "PUBLIC"
        err = io.StringIO()
        with redirect_stderr(err), mock.patch("sys.stdin", io.StringIO("Entwurf")):
            self.assertEqual(self.call("design", "--issue", "3")[0], 0)
        self.assertIn("Warnung: Ereignisse nicht gesendet", err.getvalue())

    def test_failed_review_sends_too_but_ctrl_c_does_not(self):
        for error, expected in ((lib.FabrikError("x"), 1), (KeyboardInterrupt(), 0)):
            with self.subTest(error=error), mock.patch.object(daten, "send_quietly") as send, \
                    mock.patch.object(review, "cmd_design", side_effect=error):
                try:
                    self.assertEqual(self.call("design", "--issue", "3")[0], 2)
                except KeyboardInterrupt:
                    pass
                self.assertEqual(send.call_count, expected)


class CommandTest(InitCase):
    def setUp(self):
        super().setUp()
        git(self.repo, "remote", "add", "origin", "https://example.com/own/probe.git")
        (self.tmp / "bin/gh").write_text(FAKE_GH)
        self.remote = Remote(self.tmp / "remote.git")
        self.remote.init()
        self.env["FAKE_REMOTE"] = str(self.remote.path)

    def test_init_registers_the_project(self):
        self.assertNotIn("Daten-Repo", self.fabrik("init", "--yes")[1])
        (self.repo / lib.CONFIG_PATH).rename(self.tmp / "aside")
        code, out = self.fabrik("daten", "einrichten", "--repo", DATA)
        self.assertEqual(code, 0, out)
        self.assertIn("Kein eingebundenes Projekt", out)
        self.assertNotIn("Daten-Repo", self.fabrik("init", "--yes", "--no-github")[1])
        self.assertNotIn("probe", self.remote.read("projekte.yml"))
        code, out = self.fabrik("init", "--yes", "--kennung", "meins")
        self.assertEqual(code, 0, out)
        self.assertIn("eingetragen als meins", out)
        self.assertIn("meins", lib.load_yaml(self.remote.read("projekte.yml")))
        code, out = self.fabrik("daten", "status")
        self.assertEqual(code, 0, out)
        self.assertIn("meins: own/probe", out)

    def test_init_survives_an_unreachable_data_repo(self):
        self.assertEqual(self.fabrik("daten", "einrichten", "--repo", DATA)[0], 0)
        self.env["FAKE_REMOTE"] = str(self.tmp / "weg.git")
        self.remote.path.rename(self.tmp / "anders.git")
        code, out = self.fabrik("init", "--yes")
        self.assertEqual(code, 0, out)
        self.assertIn("Daten-Repo: FEHLER", out)

    def test_installed_script_works_without_the_kit(self):
        self.fabrik("init", "--yes", "--no-github")
        done = subprocess.run([sys.executable, str(self.repo / ".claude/fabrik/daten.py"), "status"],
                              cwd=self.repo, env=self.env, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("nicht eingerichtet", done.stdout)


class BuildSendTest(BuildCase):
    def test_build_sends_and_a_failure_keeps_the_exit_code(self):
        git(self.repo, "remote", "add", "origin", "https://example.com/own/probe.git")
        remote = Remote(self.tmp / "remote.git")
        remote.init()
        (self.tmp / "gh").write_text(FAKE_GH)
        self.env["FAKE_REMOTE"] = str(remote.path)
        self.call("einrichten", "--repo", DATA, script="daten.py")
        self.set_partner("true")
        self.start()
        self.finish(8)
        self.assertEqual([row["ereignis"] for row in remote.events()], ["lauf_start", "lauf_ende"])
        remote.path.rename(self.tmp / "weg.git")
        self.start()
        self.finish(8)
        self.assertEqual(len(events.buffer_path(self.tmp, "own/probe").read_text().splitlines()), 2)


if __name__ == "__main__":
    unittest.main()
