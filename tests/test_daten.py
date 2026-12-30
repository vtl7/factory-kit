"""Data repo: set up, register, send. A bare repo stands in for GitHub."""

import io
import json
import os
import subprocess
import sys
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from email.utils import format_datetime
from unittest import mock

from helpers import ROOT, FakeGh, RepoCase, git, lib, quota_json, verdict_comment
from test_build import BuildCase
from test_codex_guard import GuardCase
from test_init import InitCase
import daten
import events
import review
import snapshots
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
  "api "*/issues/3) echo '{"title":"Ein Auftrag","body":"Ziel"}';;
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


SECRET = "Geheimer Freitext"
NO_ACCESS = (1, "", "GraphQL: Could not resolve to a Repository")


def note(body, login="owner", association="OWNER", at="2026-01-03T10:00:00Z", identifier="C0"):
    return {"id": identifier, "body": body, "createdAt": at, "author": {"login": login}, "authorAssociation": association,
            "url": "https://github.com/own/probe/issues/3#issuecomment-1"}


def node(number, updated="2026-01-04T10:00:00Z", comments=(), commits=None, labels=(), **extra):
    found = {"id": f"N{number}", "number": number, "body": "", "createdAt": "2026-01-02T10:00:00Z",
             "closedAt": None, "updatedAt": updated, "labels": {"nodes": [{"name": name} for name in labels]},
             "comments": list(comments), **extra}
    if commits is not None:
        found.update({"mergedAt": None, "headRefName": "work", **extra},
                     commits=[{"commit": {"message": message}} for message in commits])
    return found


class GitHub:
    """Answers the GraphQL queries of snapshots.py. Lists come in pages of two entries."""

    def __init__(self):
        self.repos = {}
        self.before = None
        self.now = None
        self.deleted, self.delete_fails = [], False

    def clock(self, args):
        now = self.now or datetime.now(timezone.utc)
        return 0, f"HTTP/2.0 200 OK\r\nDate: {format_datetime(now, usegmt=True)}\r\n\r\n{{}}", ""

    def add(self, repo, issues=(), pulls=(), config="daten: an\n"):
        self.repos[repo] = {"issues": list(issues), "pullRequests": list(pulls), "config": config}

    @staticmethod
    def page(entries, after):
        start = int(after or 0)
        return {"nodes": entries[start:start + 2],
                "pageInfo": {"hasNextPage": start + 2 < len(entries), "endCursor": str(start + 2)}}

    def nested(self, entry):
        return {**entry, **{key: self.page(entry[key], None) for key in ("comments", "commits") if key in entry}}

    def delete(self, identifier):
        if self.delete_fails:
            return 1, "", "HTTP 502"
        for repo in self.repos.values():
            for entry in repo["issues"] + repo["pullRequests"]:
                for comment in entry["comments"]:
                    if comment["id"] == identifier:
                        entry["comments"].remove(comment)
                        self.deleted.append(identifier)
                        return 0, "{}", ""
        return 1, "", "Could not resolve to a node with the global id"

    def __call__(self, args):
        values = dict(arg.split("=", 1) for arg in args[2:] if arg != "-f")
        query, after = values["query"], values.get("after")
        if "deleteIssueComment" in query:
            return self.delete(values["id"])
        if "id" in values:
            found = next(entry for repo in self.repos.values() for kind in ("issues", "pullRequests")
                         for entry in repo[kind] if entry["id"] == values["id"])
            name = "commits" if "{commits(" in query else "comments"
            return 0, json.dumps({"data": {"node": {name: self.page(found[name], after)}}}), ""
        repo = self.repos.get(f"{values['owner']}/{values['name']}")
        if repo is None:
            return NO_ACCESS
        if "object(" in query:
            result = {"object": None if repo["config"] is None else {"text": repo["config"]}}
        else:
            if self.before:
                action, self.before = self.before, None
                action()
            kind = "pullRequests" if "pullRequests(" in query else "issues"
            page = self.page(sorted(repo[kind], key=lambda entry: entry["updatedAt"], reverse=True), after)
            result = {kind: {**page, "nodes": [self.nested(entry) for entry in page["nodes"]]}}
        return 0, json.dumps({"data": {"repository": result}}), ""


class CollectTest(DataCase):
    def setUp(self):
        super().setUp()
        self.github = GitHub()
        self.fake.on(["api", "graphql"], self.github)
        self.fake.on(["api", "--include", "rate_limit"], self.github.clock)
        self.fake.on(["api", "--hostname", "github.com", "repos/own/probe/collaborators/reader/permission"], {"permission": "read"})
        self.fake.on(["api", "--hostname", "github.com", "repos/own/probe/collaborators/writer/permission"], {"permission": "write"})
        self.set_up()

    def snapshots(self, project="probe"):
        found = [json.loads(self.remote.read(name)) for name in self.remote.files()
                 if name.startswith(f"github/{project}/")]
        for snapshot in found:
            snapshots.check(snapshot)
        return found

    def commits(self):
        return int(git(self.remote.path, "rev-list", "--count", "main"))

    def at(self, moment):
        self.github.now = datetime.fromisoformat(moment)

    def test_wrong_clock_of_this_machine_loses_nothing(self):
        ahead = mock.patch.object(snapshots, "datetime", wraps=datetime)
        ahead.start().now.return_value = datetime.fromisoformat("2026-02-01T10:20:00+00:00")
        self.addCleanup(ahead.stop)
        self.github.add("own/probe", [node(3)])
        self.at("2026-02-01T10:00:00+00:00")
        self.call("sammeln")
        self.assertEqual(self.snapshots()[0]["stand"], "2026-02-01T10:00:00+00:00")
        self.github.add("own/probe", [node(3, "2026-02-01T10:10:00Z", comments=[self.cloud("C1", 1)])])
        self.at("2026-02-01T10:15:00+00:00")
        self.assertIn("1 Ereignisse", self.call("sammeln"))
        self.assertEqual(self.github.deleted, ["C1"])

    def test_missing_time_of_github_is_an_error(self):
        self.github.add("own/probe", [node(3)])
        for answer in ("HTTP/2.0 200 OK\r\n\r\n{}", "HTTP/2.0 200 OK\r\nDate: gestern\r\n\r\n{}"):
            self.fake.on(["api", "--include", "rate_limit"], answer)
            self.assertIn("NICHT gesammelt. GitHub nennt keine Uhrzeit", self.call("sammeln", code=1))
        self.assertEqual(self.snapshots(), [])

    def test_every_request_has_a_time_limit(self):
        self.github.add("own/probe", [node(3, comments=[note("Eingriff: Neustart", "writer", "MEMBER")])])
        real, limits = lib._run_impl, []

        def spy(args, cwd=None, input_text=None, timeout=None):
            if args[:2] == ["gh", "api"]:
                limits.append(timeout)
            return real(args, cwd=cwd, input_text=input_text, timeout=timeout)
        with mock.patch.object(lib, "_run_impl", spy):
            self.call("sammeln")
        self.assertGreater(len(limits), 3)
        self.assertNotIn(None, limits)

    def test_issue_fields(self):
        self.github.add("own/probe", [
            node(3, body="**Größe:** M, gebaut in zwei Schritten", labels=["Stapel", "T1", "T2", "Eigenes Label"],
                 closedAt="2026-01-05T10:00:00Z",
                 comments=[note("Eingriff: Rechner neu gestartet"), note("kein Eingriff: nur Text"),
                           note("Eingriff: zweiter", "writer", "MEMBER", "2026-01-04T10:00:00Z")]),
            node(4, body="Größe: S, M oder L"), node(5)])
        self.assertIn("probe: 3 Issues und 0 PRs", self.call("sammeln"))
        [snapshot] = self.snapshots()
        self.assertEqual(snapshot["issues"], [
            {"nummer": 3, "angelegt": "2026-01-02T10:00:00+00:00", "geschlossen": "2026-01-05T10:00:00+00:00",
             "groesse": "M", "stufe": "T2", "labels": ["Stapel"],
             "eingriffe": ["2026-01-03T10:00:00+00:00", "2026-01-04T10:00:00+00:00"]},
            {"nummer": 4, "angelegt": "2026-01-02T10:00:00+00:00"},
            {"nummer": 5, "angelegt": "2026-01-02T10:00:00+00:00"}])

    def test_pull_fields_with_verdicts_beyond_the_first_page(self):
        marker = {"pruefer": "codex", "stufe": "tief", "slice": "1/2", "runde": 1}
        self.github.add("own/probe", pulls=[node(
            7, body="Refs #3 und Refs #4", labels=["T2"], mergedAt="2026-01-05T10:00:00Z",
            commits=["Eins\n\nGebaut-von: codex", "Zwei", "Drei\n\nGebaut-von: anderer"],
            comments=[note(verdict_comment("CHANGES", **marker)), note("Text"),
                      note(verdict_comment("APPROVE", pruefer="claude", stufe="tief", runde=1))])])
        self.call("sammeln")
        zeit = "2026-01-03T10:00:00+00:00"
        self.assertEqual(self.snapshots()[0]["prs"], [
            {"nummer": 7, "angelegt": "2026-01-02T10:00:00+00:00", "stufe": "T2", "issues": [3, 4],
             "gemergt": "2026-01-05T10:00:00+00:00", "gebaut_von": ["anderer", "codex"], "urteile": [
                 {"urteil": "CHANGES", "scheibe": "1/2", "zeit": zeit, "pruefer": "codex", "runde": 1, "stufe": "tief"},
                 {"urteil": "APPROVE", "zeit": zeit, "pruefer": "claude", "runde": 1, "stufe": "tief"}]}])

    def test_size_comes_only_from_its_own_line(self):
        texts = {1: "Ein Subagent prüft bei Größe L genauer.", 2: "| `tief` | Design bei Größe L, PR-Prüfung |",
                 3: "Bei Größe L mehr.\n\n- **Größe:** S", 4: "## Größe\n\nM", 5: "**Größe: L**", 6: "Größe M"}
        self.github.add("own/probe", [node(number, body=text) for number, text in texts.items()])
        self.call("sammeln")
        self.assertEqual([issue.get("groesse") for issue in self.snapshots()[0]["issues"]],
                         [None, None, "S", "M", "L", "M"])

    def test_fixed_size_line_wins_over_older_forms(self):
        texts = {1: "**Größe:** L wäre zu viel.\r\n\r\nGröße: S\r\n", 2: "Größe (geschätzt):\n\nGröße: M",
                 3: "Größe: S, M oder L", 4: "Zeile `Größe: L` im Kriterium.\n\n**Größe:** M"}
        self.github.add("own/probe", [node(number, body=text) for number, text in texts.items()])
        self.call("sammeln")
        self.assertEqual([issue.get("groesse") for issue in self.snapshots()[0]["issues"]],
                         ["S", "M", None, "M"])

    def test_strangers_cannot_stop_the_collection(self):
        deep = f'<!-- {lib.BUFFER_MARK} {{"a":{"[" * 30000}{"]" * 30000}}} -->'
        self.github.add("own/probe", [node(3, comments=[note(deep, "reader", "NONE")])],
                        [node(7, commits=["x"], body=f"Refs #{'9' * 5000}, Refs #0 und Refs #4")])
        self.assertIn("1 Issues und 1 PRs", self.call("sammeln"))
        self.assertEqual(self.snapshots()[0]["prs"][0]["issues"], [4])

    def test_reverts_name_the_pull_request_if_known(self):
        sha = "abc1234" + "0" * 33
        self.fake.on(["api", "repos/own/probe/commits/abc1234/pulls"], [{"number": 7, "merge_commit_sha": sha}])
        self.fake.on(["api", f"repos/own/probe/commits/{sha}/pulls"], [{"number": 7, "merge_commit_sha": sha}])
        self.fake.on(["api", "repos/own/probe/commits/fff0000/pulls"], lambda args: (1, "", "HTTP 422"))
        self.github.add("own/probe", pulls=[
            node(8, commits=["x"], headRefName="fabrik/revert-abc1234"),
            node(9, commits=["x"], headRefName="revert-6-fix/etwas", body="Reverts own/probe#6"),
            node(10, commits=[f'Revert "x"\n\nThis reverts commit {sha}.']),
            node(11, commits=["x"], headRefName="fabrik/revert-fff0000"),
            node(12, commits=["x\n\nThis reverts commit fff0000."]), node(13, commits=["x"]),
            node(14, commits=["x"], headRefName="revert-2024-layout", body="Neues Layout, siehe own/probe#20")])
        self.call("sammeln")
        self.assertEqual([(pull.get("revert"), pull.get("revert_von")) for pull in self.snapshots()[0]["prs"]],
                         [(True, 7), (True, 6), (True, 7), (True, None), (None, None), (None, None), (None, None)])

    def test_only_changes_after_the_first_snapshot(self):
        self.github.add("own/probe", [node(number) for number in (1, 2, 3)])
        self.at("2026-02-01T10:00:00+00:00")
        self.call("sammeln")
        before = self.commits()
        self.assertIn("0 Issues und 0 PRs", self.call("sammeln"))
        self.assertEqual(self.commits(), before)
        self.github.repos["own/probe"]["issues"][1] = node(2, "2026-02-01T11:00:00Z", labels=["Stapel"])
        self.at("2026-02-01T12:00:00+00:00")
        self.assertIn("1 Issues und 0 PRs", self.call("sammeln"))
        [snapshot] = self.snapshots()
        self.assertEqual([entry["nummer"] for entry in snapshot["issues"]], [1, 2, 3])
        self.assertEqual(snapshot["issues"][1]["labels"], ["Stapel"])
        self.github.repos["own/probe"]["issues"].append(node(4, "2026-02-02T11:00:00Z"))
        self.at("2026-02-03T10:00:00+00:00")
        self.call("sammeln")
        self.assertEqual([[entry["nummer"] for entry in found["issues"]] for found in self.snapshots()],
                         [[1, 2, 3], [4]])
        self.assertIn("github/probe/2026-02-03.json", self.remote.files())

    def test_free_text_never_reaches_the_data_repo(self):
        marker = verdict_comment("CHANGES", pruefer=SECRET, stufe=SECRET, slice=SECRET, runde=SECRET, grund=SECRET)
        shared = {"body": SECRET, "title": SECRET, "labels": [SECRET], "comments": [
            note(f"Eingriff: {SECRET}"), note(f"{marker}\n{SECRET}"), note(SECRET, login="owner")]}
        self.github.add("own/probe", [node(3, **shared)], [node(
            7, commits=[f"{SECRET}\n\nGebaut-von: {SECRET}"], headRefName=SECRET, **shared)])
        self.call("sammeln")
        content = "".join(self.remote.read(name) for name in self.remote.files())
        for word in (*SECRET.split(), "owner"):
            self.assertNotIn(word, content)
        self.assertEqual(self.snapshots()[0]["prs"][0]["urteile"],
                         [{"urteil": "CHANGES", "zeit": "2026-01-03T10:00:00+00:00"}])

    def test_checker_refuses_unknown_fields_and_values(self):
        good = {"schema": 1, "projekt": "probe", "stand": "2026-01-02T10:00:00+00:00", "prs": [],
                "issues": [{"nummer": 1, "angelegt": "2026-01-02T10:00:00+00:00"}]}
        snapshots.check(good)
        issue = good["issues"][0]
        for bad in ({**good, "titel": SECRET}, {**good, "issues": [{**issue, "titel": SECRET}]},
                    {**good, "issues": [{**issue, "labels": [SECRET]}]}, {**good, "stand": SECRET},
                    {**good, "issues": [{"nummer": 1}]}, {**good, "prs": None}, [], None):
            with self.subTest(bad=bad), self.assertRaises(lib.FabrikError) as caught:
                snapshots.check(bad)
            self.assertNotIn(SECRET, str(caught.exception))

    def test_only_accounts_with_write_access_count(self):
        for login, association in (("reader", "CONTRIBUTOR"), ("github-actions", "NONE")):
            with self.subTest(login=login):
                foreign = [note("Eingriff: x", login, association),
                           note(verdict_comment("APPROVE", pruefer="codex"), login, association)]
                self.github.add("own/probe", [node(3, comments=foreign)], [node(7, comments=foreign, commits=["x"])])
                self.call("sammeln")
                [snapshot] = self.snapshots()
                self.assertNotIn("eingriffe", snapshot["issues"][0])
                self.assertNotIn("urteile", snapshot["prs"][0])

    def test_switched_off_and_unreachable_projects(self):
        for name in ("aus", "weg", "unklar", "ohne"):
            git(self.repo, "remote", "set-url", "origin", f"https://example.com/own/{name}.git")
            self.set_up()
        self.github.add("own/probe", [node(1)])
        self.github.add("own/aus", [node(1)], config="daten: aus\n")
        self.github.add("own/unklar", [node(1)], config="daten: vielleicht\n")
        self.github.add("own/ohne", [node(1)], config=None)
        out = self.call("sammeln", code=1)
        self.assertIn("aus: übersprungen", out)
        for name in ("weg", "unklar"):
            self.assertIn(f"{name}: NICHT gesammelt", out)
        self.assertEqual({name.split("/")[1] for name in self.remote.files() if name.startswith("github/")},
                         {"probe", "ohne"})

    def test_nothing_leaves_unless_the_repo_is_private(self):
        self.github.add("own/probe", [node(1)])
        for visibility in ("PUBLIC", "INTERNAL"):
            self.remote.visibility = visibility
            self.assertIn("nicht privat", self.call("sammeln", code=2))
        self.assertEqual(self.snapshots(), [])
        self.assertEqual([call for call in self.fake.called("api", "graphql")], [])

    def test_another_machine_was_faster(self):
        self.github.add("own/probe", [node(1)])

        def other():
            clone = self.tmp / "anderer"
            git(self.tmp, "clone", "-q", str(self.remote.path), str(clone))
            (clone / "fremd.txt").write_text("x")
            git(clone, "add", "-A")
            git(clone, "commit", "-q", "-m", "x")
            git(clone, "push", "-q", "origin", "HEAD:main")
        self.github.before = other
        self.call("sammeln")
        self.assertIn("fremd.txt", self.remote.files())
        self.assertEqual(len(self.snapshots()), 1)

    def test_older_data_repo_gets_the_new_description(self):
        self.github.add("own/probe", [node(1)])
        old = daten.schema_text().replace(snapshots.schema_text(), "")
        with mock.patch.object(daten, "schema_text", return_value=old):
            self.call("sammeln")
        self.assertNotIn("Abzüge", self.remote.read("schema.md"))
        self.github.repos["own/probe"]["issues"].append(node(2, "2999-01-01T10:00:00Z"))
        self.call("sammeln")
        self.assertEqual(self.remote.read("schema.md"), daten.schema_text())

    # Puffer aus Cloud-Sitzungen

    def cloud(self, identifier, *stamps, source="a" * 12, extra=(), **options):
        batch = [{"schema": 1, "zeit": f"2026-01-0{day}T10:00:00.000001+00:00", "ereignis": "lauf_ende", "issue": 3}
                 for day in stamps]
        marker = lib.format_marker(lib.BUFFER_MARK, {"schema": 1, "quelle": source, "ereignisse": [*batch, *extra]})
        return note(f"{marker}\nZählwerte", identifier=identifier, **options)

    def test_buffers_are_transferred_and_their_comments_deleted(self):
        other = note("Zählwerte, aber von Hand", identifier="C9")
        self.github.add("own/probe", [node(3, comments=[self.cloud("C1", 1, 2), other, self.cloud("C2", 3)])],
                        [node(7, commits=["x"], comments=[self.cloud("C3", 4, source="b" * 12)])])
        self.assertIn("4 Ereignisse aus Cloud-Sitzungen", self.call("sammeln"))
        self.assertEqual([row["projekt"] for row in self.remote.events()], ["probe"] * 4)
        self.assertEqual({name for name in self.remote.files() if name.startswith("ereignisse/")},
                         {f"ereignisse/probe/2026-01/{source * 12}.jsonl" for source in "ab"})
        self.assertEqual(sorted(self.github.deleted), ["C1", "C2", "C3"])
        self.assertEqual(self.github.repos["own/probe"]["issues"][0]["comments"], [other])
        self.assertNotIn("Cloud", self.call("sammeln"))
        self.assertEqual(len(self.remote.events()), 4)

    def test_abort_before_the_push_deletes_nothing(self):
        self.github.add("own/probe", [node(3, comments=[self.cloud("C1", 1, 2)])])
        hook = self.remote.path / "hooks/pre-receive"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        self.call("sammeln", code=2)
        self.assertEqual((self.github.deleted, self.remote.events()), ([], []))
        hook.unlink()
        self.assertIn("2 Ereignisse", self.call("sammeln"))
        self.assertEqual((self.github.deleted, len(self.remote.events())), (["C1"], 2))

    def test_abort_between_push_and_deletion_is_cleaned_up(self):
        self.github.add("own/probe", [node(3, comments=[self.cloud("C1", 1, 2)])])
        with mock.patch.object(daten, "_delete_transferred", side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            daten.collect()
        self.assertEqual((self.github.deleted, len(self.remote.events())), ([], 2))
        self.call("sammeln")
        self.assertEqual((self.github.deleted, len(self.remote.events())), (["C1"], 2))

    def test_failed_transfer_leaves_no_snapshot_behind(self):
        git(self.repo, "remote", "set-url", "origin", "https://example.com/own/zwei.git")
        self.set_up()
        self.github.add("own/probe", [node(3)])
        self.github.add("own/zwei", [node(3)])
        self.at("2026-02-01T10:00:00+00:00")
        self.call("sammeln")
        self.github.add("own/probe", [node(3, "2026-02-01T11:00:00Z", labels=["Stapel"], comments=[self.cloud("C1", 1, 2)])])
        self.github.add("own/zwei", [node(3, "2026-02-01T11:00:00Z", labels=["Stapel"])])
        self.at("2026-02-02T10:00:00+00:00")
        real = events.append

        def full(path, batch):
            real(path, batch[:1])
            raise OSError("Datenträger voll")
        with mock.patch.object(events, "append", full):
            out = self.call("sammeln", code=1)
        self.assertIn("probe: NICHT gesammelt", out)
        self.assertIn("zwei: 1 Issues", out)
        self.assertEqual((self.github.deleted, self.remote.events(), len(self.snapshots())), ([], [], 1))
        self.assertIn("2 Ereignisse", self.call("sammeln"))
        self.assertEqual((self.github.deleted, len(self.remote.events())), (["C1"], 2))

    def test_failed_deletion_is_repeated_and_a_missing_comment_is_fine(self):
        self.github.add("own/probe", [node(3, comments=[self.cloud("C1", 1), self.cloud("C2", 2)])])
        self.github.delete_fails = True
        self.assertIn("2 übertragene Kommentare ließen sich nicht löschen", self.call("sammeln"))
        self.github.delete_fails = False
        self.github.repos["own/probe"]["issues"][0]["comments"].pop()
        self.assertNotIn("nicht löschen", self.call("sammeln"))
        self.assertEqual((self.github.deleted, len(self.remote.events())), (["C1"], 2))

    def test_double_events_are_stored_once(self):
        self.github.add("own/probe", [node(3, comments=[self.cloud("C1", 1, 2), self.cloud("C2", 2, 3)])])
        self.assertIn("3 Ereignisse", self.call("sammeln"))
        self.assertEqual((sorted(self.github.deleted), len(self.remote.events())), (["C1", "C2"], 3))

    def test_buffers_of_strangers_are_ignored(self):
        self.github.add("own/probe", [node(3, comments=[self.cloud("C1", 1, login="reader", association="NONE")])])
        self.call("sammeln")
        self.assertEqual((self.github.deleted, self.remote.events()), ([], []))

    def test_refused_events_stay_at_github(self):
        bad = {"schema": 1, "zeit": "2026-01-05T10:00:00+00:00", "ereignis": "lauf_ende", "grund": SECRET}
        self.github.add("own/probe", [node(3, comments=[
            self.cloud("C1", 1, extra=[bad, SECRET]), self.cloud("C2", 2, source="../../weg"), self.cloud("C3", 3)])])
        out = self.call("sammeln")
        self.assertEqual(out.count("an #3 enthält ungültige Ereignisse"), 2)
        self.assertNotIn(SECRET, out)
        self.assertEqual((self.github.deleted, len(self.remote.events())), (["C3"], 2))
        self.assertNotIn(SECRET, "".join(self.remote.read(name) for name in self.remote.files()))

    def test_buffers_in_a_newer_format_wait_for_a_newer_kit(self):
        comment = self.cloud("C1", 1)
        newer = {**comment, "body": comment["body"].replace('"schema": 1}', '"schema": 2}')}
        self.assertNotEqual(newer, comment)
        self.github.add("own/probe", [node(3, comments=[newer])])
        self.assertIn("Erst das Kit aktualisieren", self.call("sammeln", code=1))
        self.assertEqual((self.github.deleted, self.snapshots()), ([], []))
        self.github.add("own/probe", [node(3, comments=[comment])])
        self.assertIn("1 Ereignisse", self.call("sammeln"))

    def test_what_the_cloud_writes_can_be_collected(self):
        batch = [{"schema": 1, "zeit": "2026-01-01T10:00:00+00:00", "ereignis": "lauf_ende", "issue": 3}]
        [body] = daten._comment_bodies("c" * 12, batch)
        self.github.add("own/probe", [node(3, comments=[note(body, identifier="C1")])])
        self.call("sammeln")
        self.assertEqual((self.github.deleted, self.remote.events()), (["C1"], [{**batch[0], "projekt": "probe"}]))

    def test_without_setup_or_projects(self):
        self.settings.unlink()
        self.assertIn("Kein Daten-Repo", self.call("sammeln", code=2))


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


class CloudTest(DataCase):
    """A cloud session: no data repo set up, only the REST API of its own repo."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.dict(os.environ, CLAUDE_CODE_REMOTE="true")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.allow("an")
        self.posted, self.refused = [], set()
        self.fake.on(["api", "repos/own/probe"], {"visibility": "private"})
        patcher = mock.patch.object(lib, "_run_impl", self.run_command)
        patcher.start()
        self.addCleanup(patcher.stop)

    def allow(self, value):
        self.write(lib.CONFIG_PATH, f"daten: an\ncloud_kommentare: {value}\n")

    def run_command(self, args, cwd=None, input_text=None, timeout=None):
        if args[:4] == ["gh", "api", "--method", "POST"]:
            number = int(args[4].split("/")[-2])
            self.assertEqual(args[4], f"repos/own/probe/issues/{number}/comments")
            if number in self.refused:
                return 1, "", "HTTP 403"
            self.posted.append((number, json.loads(input_text)["body"]))
            return 0, "{}", ""
        return self.fake(args, cwd=cwd, input_text=input_text, timeout=timeout)

    def quietly(self):
        err = io.StringIO()
        with redirect_stderr(err):
            daten.send_quietly(self.repo)
        return err.getvalue()

    def comments(self):
        """(number, payload) of every comment. Each must be readable by its marker."""
        found = []
        for number, body in self.posted:
            [payload] = lib._markers([body], lib.BUFFER_MARK)
            for event in payload["ereignisse"]:
                events.check(event)
            found.append((number, payload))
        return found

    def test_events_go_to_the_issue_or_the_pull_request(self):
        self.log(2, issue=3, pr=7)
        self.log(pr=8)
        self.assertEqual(self.quietly(), "")
        found = self.comments()
        self.assertEqual([(number, len(payload["ereignisse"])) for number, payload in found], [(3, 2), (8, 1)])
        self.assertRegex(found[0][1]["quelle"], daten.SOURCE)
        self.assertEqual(found[0][1]["quelle"], found[1][1]["quelle"])
        self.assertEqual(self.buffer(), [])
        self.assertEqual(self.quietly(), "")
        self.assertEqual(len(self.posted), 2)
        # GraphQL ist in der Cloud gesperrt: nur 'gh api', und nie 'graphql'.
        self.assertTrue(all(call[0] == "api" and call[1] != "graphql" for call in self.fake.calls))

    def test_events_without_issue_and_pr_are_dropped_and_counted(self):
        self.log(2)
        self.assertIn("2 Ereignisse ohne Issue und PR verworfen", self.quietly())
        self.assertEqual((self.posted, self.buffer()), ([], []))

    def test_nothing_is_written_without_permission(self):
        for value in ("aus", ""):
            with self.subTest(value=value):
                self.allow(value)
                self.log(issue=3)
                self.fake.calls.clear()
                self.assertEqual(self.quietly(), "")
                self.assertEqual((self.posted, self.buffer(), self.fake.calls), ([], [], []))
        self.allow("vielleicht")
        self.log(issue=3)
        self.assertIn("Warnung", self.quietly())
        self.assertEqual((self.posted, len(self.buffer())), ([], 1))

    def test_only_a_repo_known_to_be_private_gets_a_comment(self):
        for visibility in ("public", "internal"):
            with self.subTest(visibility=visibility):
                self.log(issue=3)
                self.fake.on(["api", "repos/own/probe"], {"visibility": visibility})
                self.assertIn("nicht privat", self.quietly())
                self.assertEqual((self.posted, self.buffer()), ([], []))
        self.log(issue=3)
        for answer in ({}, lambda args: (1, "", "offline"), "kaputt"):
            self.fake.on(["api", "repos/own/probe"], answer)
            self.assertIn("Warnung", self.quietly())
            self.assertEqual((self.posted, len(self.buffer())), ([], 1))

    def test_never_outside_the_cloud(self):
        for value in ("", "false"):
            with mock.patch.dict(os.environ, CLAUDE_CODE_REMOTE=value):
                self.log(issue=3)
                self.assertEqual(self.quietly(), "")
        self.assertEqual((self.posted, len(self.buffer())), ([], 2))

    def test_rejected_lines_never_leave(self):
        self.log(issue=3)
        path = events.buffer_path(self.tmp, "own/probe")
        with path.open("a") as stream:
            stream.write(json.dumps({"schema": 1, "issue": 3, "grund": SECRET}) + "\nkaputt\n")
        self.assertIn("2 Ereignisse vom Formatprüfer abgelehnt", self.quietly())
        self.assertEqual(len(self.comments()), 1)
        self.assertNotIn(SECRET, self.posted[0][1])
        self.assertIn(SECRET, (path.parent / "abgelehnt.jsonl").read_text())

    def test_broken_source_file_is_replaced(self):
        (self.tmp / "cloud-quelle").write_text("")
        self.log(issue=3)
        self.quietly()
        self.log(issue=3)
        self.quietly()
        first, second = (payload["quelle"] for _, payload in self.comments())
        self.assertRegex(first, daten.SOURCE)
        self.assertEqual(first, second)

    def test_failed_comment_keeps_only_its_own_events(self):
        self.log(issue=3)
        self.log(issue=4)
        self.refused = {4}
        self.assertIn("1 Ereignisse nicht angehängt", self.quietly())
        self.assertEqual([json.loads(line)["issue"] for line in self.buffer()], [4])
        self.refused = set()
        self.assertEqual(self.quietly(), "")
        self.assertEqual([number for number, _ in self.posted], [3, 4])

    def test_many_events_are_split_below_the_limit(self):
        self.log(12, issue=3)
        with mock.patch.object(daten, "COMMENT_CHARS", 1500):
            self.quietly()
        self.assertGreater(len(self.posted), 1)
        self.assertTrue(all(len(body) <= 1500 for _, body in self.posted))
        self.assertEqual(sum(len(payload["ereignisse"]) for _, payload in self.comments()), 12)

    def test_repo_behind_the_proxy_address(self):
        git(self.repo, "remote", "set-url", "origin", "http://127.0.0.1:1234/git/own/probe")
        self.log(issue=3)
        self.assertEqual(self.quietly(), "")
        self.assertEqual(len(self.posted), 1)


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

    def test_review_in_the_cloud_keeps_its_result(self):
        git(self.repo, "remote", "add", "origin", "https://example.com/own/probe.git")
        self.write(lib.CONFIG_PATH, "cloud_kommentare: an\n")
        self.fake.on(["api", "repos/own/probe"], {"visibility": "private"})
        self.fake.on(["api", "--method", "POST"], lambda args: (1, "", "HTTP 403"))
        path, err = events.buffer_path(self.tmp, "own/probe"), io.StringIO()
        with mock.patch.dict(os.environ, CLAUDE_CODE_REMOTE="true"):
            with redirect_stderr(err), mock.patch("sys.stdin", io.StringIO("Entwurf")):
                self.assertEqual(self.call("design", "--issue", "3")[0], 0)
            self.assertIn("2 Ereignisse nicht angehängt", err.getvalue())
            self.assertEqual(len(path.read_text().splitlines()), 2)
            self.fake.on(["api", "--method", "POST"], {})
            with mock.patch("sys.stdin", io.StringIO("Entwurf zwei")):
                self.assertEqual(self.call("design", "--issue", "3")[0], 0)
        self.assertEqual(path.read_text(), "")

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
