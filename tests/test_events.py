"""Events without free text: format check, local buffer and adoption of usage.jsonl."""

import io
import json
import os
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from helpers import ROOT, RepoCase, git, lib, quota_json
from test_build import BuildCase
from test_codex_guard import GuardCase
import build
import events
import usage

FULL = {
    "schema": 1, "zeit": "2026-01-02T03:04:05.000006+01:00", "ereignis": "lauf_ende",
    "projekt": "probe", "issue": 3, "pr": 7, "scheibe": "1/2", "rolle": "pruefen",
    "hersteller": "codex", "modell": "modell-1.0", "stufe": "tief", "ergebnis": "gruen",
    "dauer_s": 1.5, "zaehler": {"tokens_eingabe": 10, "punkte": 2},
    "kontingent": {"fenster_5h": {"prozent": 10, "reset": 1800000000}, "woche": {"prozent": 1.5}},
    "kit_version": "1.2.3",
}
SECRET = "Geheimer Auftrag"
HUGE = 10**400  # does not fit into a float


class CheckTest(unittest.TestCase):
    def test_accepts_every_documented_field(self):
        events.check(FULL)
        events.check({key: FULL[key] for key in events.REQUIRED})
        self.assertEqual(set(FULL), set(events.FIELDS))

    def test_documentation_lists_every_field_and_value(self):
        text = (ROOT / "docs/datensammlung.md").read_text(encoding="utf-8")
        for value in (*events.FIELDS, *events.EVENTS, *events.ROLES, *events.RESULTS, *events.COUNTERS):
            self.assertIn(f"`{value}`", text)

    def test_rejects_unknown_fields_wrong_types_and_free_text(self):
        bad = {
            "grund": ["x"], "auftrag": ["x"], "repo": ["own/probe"],
            "schema": [2, True, "1"],
            "zeit": ["gestern", "2026-01-02T03:04:05", "2026-13-02T03:04:05+01:00", 5, None],
            "ereignis": ["anderes", None, ["lauf_ende"]],
            "projekt": ["own/probe", SECRET, ""],
            "issue": ["3", 0, True, 1.5, HUGE], "pr": [-1],
            "scheibe": ["3/2", "0/1", "1", "1/2 fertig"],
            "rolle": ["chef"], "stufe": ["T1"], "ergebnis": ["Exitcode 0", SECRET],
            "hersteller": [SECRET, "/tmp/x", "a" * 65, "codex\n"], "modell": ["own/probe", 5],
            "dauer_s": [-1, float("nan"), float("inf"), "1", True, HUGE],
            "zaehler": [{}, {"frei": 1}, {"punkte": "2"}, {"punkte": None}, {"punkte": HUGE}, [1]],
            "kontingent": [{}, {"monat": {"prozent": 1}}, {"woche": {"reset": 1}},
                           {"woche": {"prozent": 101}}, {"woche": {"prozent": 1, "reset": HUGE}}, {"woche": {"prozent": 1, "text": "x"}}],
            "kit_version": ["1.2.3 (abc)"],
        }
        for key, values in bad.items():
            for value in values:
                with self.subTest(key=key, value=value), self.assertRaises(lib.FabrikError) as caught:
                    events.check(dict(FULL, **{key: value}))
                self.assertNotIn(SECRET, str(caught.exception))
        for key in events.REQUIRED:
            with self.subTest(missing=key), self.assertRaises(lib.FabrikError):
                events.check({name: value for name, value in FULL.items() if name != key})
        with self.assertRaises(lib.FabrikError):
            events.check([FULL])


class FromUsageTest(unittest.TestCase):
    def entry(self, **changes):
        return dict({"zeit": FULL["zeit"], "ereignis": "lauf_ende", "rolle": "pruefen"}, **changes)

    def test_outcomes_become_fixed_values_or_are_left_out(self):
        for event, role, decision, expected in (
                ("lauf_ende", "pruefen", "Exitcode 0", "gruen"),
                ("lauf_ende", "pruefen", "Exitcode 8", "rot"),
                ("lauf_ende", "bauen", "Exitcode 8", "ohne_aenderung"),
                ("lauf_ende", "bauen", "Exitcode -9", "rot"),
                ("lauf_ende", "pruefen", "Zeitlimit erreicht", "zeitlimit"),
                ("lauf_ende", "pruefen", "abgebrochen", "abgebrochen"),
                ("lauf_ende", "pruefen", f"verworfen: {SECRET}", "verworfen"),
                ("lauf_ende", "pruefen", SECRET, None),
                ("lauf_start", "pruefen", "starten", None),
                ("bremse", "pruefen", "warten", "warten"),
                ("bremse", "pruefen", "claude", "claude"),
                ("schnappschuss", "budget", "frei", "frei"),
                ("schnappschuss", "budget", None, None)):
            with self.subTest(decision=decision, role=role):
                event = events.from_usage(self.entry(ereignis=event, rolle=role, entscheidung=decision))
                self.assertEqual(event.get("ergebnis"), expected)

    def test_names_and_free_text_never_reach_the_event(self):
        event = events.from_usage(self.entry(
            repo="own/probe", auftrag=SECRET, grund=SECRET, ueberschritten=SECRET, hersteller=SECRET,
            modell="own/probe", tokens={"eingabe": 5, "cache": None, "ausgabe": 1, SECRET: 3},
            punkte=2, punkte_untergrenze=True, sitzungen=1, entscheidung="Exitcode 0"))
        self.assertEqual(event, {
            "schema": 1, "zeit": FULL["zeit"], "ereignis": "lauf_ende", "rolle": "pruefen",
            "ergebnis": "gruen", "zaehler": {"tokens_eingabe": 5, "tokens_ausgabe": 1, "punkte": 2,
                                             "punkte_untergrenze": 1, "sitzungen": 1}})

    def test_oversized_number_is_left_out(self):
        event = events.from_usage(self.entry(punkte=HUGE, sitzungen=1))
        self.assertEqual(event["zaehler"], {"sitzungen": 1})


class BufferCase(RepoCase):
    def setUp(self):
        super().setUp()
        git(self.repo, "remote", "add", "origin", "https://example.com/own/probe.git")
        self.buffer = self.tmp / "puffer" / "own%2Fprobe" / "ereignisse.jsonl"

    def buffered(self):
        if not self.buffer.exists():
            return []
        rows = [json.loads(line) for line in self.buffer.read_text(encoding="utf-8").splitlines()]
        for row in rows:
            events.check(row)
        return rows

    def log(self, event="lauf_ende", **options):
        usage.log(self.repo, event, "codex", "pruefen", lib.parse_quota(quota_json(12)), **options)

    def adopt(self):
        out = io.StringIO()
        with mock.patch.object(lib, "repo_root", return_value=self.repo), redirect_stdout(out):
            self.assertEqual(usage.main(["uebernehmen"]), 0)
        return out.getvalue()


class BufferTest(BufferCase):
    def test_every_usage_entry_is_buffered_per_project(self):
        for event in ("lauf_start", "lauf_ende", "bremse", "schnappschuss", "zuruecksetzen"):
            self.log(event, issue=3, extra={"auftrag": SECRET})
        rows = self.buffered()
        self.assertEqual([(r["zeit"], r["ereignis"]) for r in rows],
                         [(r["zeit"], r["ereignis"]) for r in self.usage()])
        self.assertEqual(rows[0]["kontingent"]["fenster_5h"], {"prozent": 12})
        self.assertEqual(rows[0]["kit_version"], (ROOT / "kit/VERSION").read_text().split()[0])
        text = self.buffer.read_text(encoding="utf-8")
        self.assertNotIn(SECRET, text)
        self.assertNotIn("probe", text)
        git(self.repo, "remote", "set-url", "origin", "https://example.com/own/other.git")
        self.log()
        self.assertEqual(len(self.buffered()), 5)
        self.assertTrue((self.tmp / "puffer/own%2Fother/ereignisse.jsonl").is_file())

    def test_project_folder_stays_inside_the_buffer(self):
        for name in ("..", ".", "../../x"):
            with self.subTest(name=name):
                self.assertEqual(events.buffer_path(self.tmp, name).resolve().parent.parent,
                                 (self.tmp / "puffer").resolve())

    def test_usage_log_keeps_its_fields(self):
        self.log(issue=3, decision="Exitcode 0", duration=4, slice_spec="1/2")
        self.assertEqual(set(self.usage()[0]), {
            "zeit", "ereignis", "hersteller", "modell", "stufe", "rolle", "repo", "issue", "pr",
            "quelle_stand", "entscheidung", "grund", "fenster_5h", "woche"})
        self.assertEqual((self.buffered()[0]["dauer_s"], self.buffered()[0]["scheibe"]), (4, "1/2"))

    def test_buffer_failure_only_warns(self):
        (self.tmp / "puffer").write_text("im Weg")
        err = io.StringIO()
        with redirect_stderr(err):
            self.log()
        self.assertIn("Warnung: Ereignis konnte nicht gepuffert werden", err.getvalue())
        self.assertEqual(len(self.usage()), 1)

    def test_switched_off_project_creates_no_event(self):
        for value in ("aus", "false"):
            with self.subTest(value=value):
                self.write(lib.CONFIG_PATH, f"daten: {value}\n")
                self.log()
                self.assertIn("abgeschaltet", self.adopt())
                self.assertFalse((self.tmp / "puffer").exists())
        self.assertEqual(len(self.usage()), 2)

    def test_unclear_setting_collects_nothing_and_warns(self):
        self.write(lib.CONFIG_PATH, "daten: nein\n")
        err = io.StringIO()
        with redirect_stderr(err):
            self.log()
        self.assertIn("'daten' muss 'an' oder 'aus' sein", err.getvalue())
        self.assertEqual(self.buffered(), [])

    def test_missing_setting_or_config_collects(self):
        self.log()
        (self.repo / lib.CONFIG_PATH).unlink()
        self.log()
        self.assertEqual(len(self.buffered()), 2)


class AdoptTest(BufferCase):
    def test_adopts_only_this_project_and_never_twice(self):
        self.log(decision="Exitcode 0", duration=9, slice_spec="1/2")  # already buffered, with more detail
        entry = {"ereignis": "lauf_ende", "rolle": "pruefen", "repo": "own/probe", "auftrag": SECRET}
        lines = [json.dumps(dict(entry, zeit="2026-01-02T03:04:05+01:00")),
                 json.dumps(dict(entry, zeit="2026-01-02T03:04:06+01:00")),
                 json.dumps(dict(entry, zeit="2026-01-02T03:04:07+01:00", repo="own/other")),
                 "{kaputt", "[1]", json.dumps(dict(entry, zeit="gestern")), ""]
        with self.usage_log.open("a", encoding="utf-8") as stream:
            stream.write("\n".join(lines))
        before = self.usage_log.read_bytes()
        self.assertIn("Übernommen: 2, schon vorhanden: 1, kaputte Zeilen übersprungen: 3.", self.adopt())
        rows = self.buffered()
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["dauer_s"], 9)
        self.assertNotIn("kit_version", rows[1])
        self.assertIn("Übernommen: 0, schon vorhanden: 3, kaputte Zeilen übersprungen: 3.", self.adopt())
        self.assertEqual(self.buffered(), rows)
        self.assertEqual(self.usage_log.read_bytes(), before)
        self.assertFalse((self.tmp / "puffer/own%2Fother").exists())

    def test_without_usage_log_nothing_happens(self):
        self.assertIn("Übernommen: 0", self.adopt())
        self.assertEqual(self.buffered(), [])


class ReviewRunTest(GuardCase):
    def test_review_end_carries_the_duration(self):
        self.assertEqual(self.call("run", "--pr", "7")[0], 0)
        path, = (self.tmp / "puffer").glob("*/ereignisse.jsonl")
        start, end = [json.loads(line) for line in path.read_text().splitlines()][:2]
        self.assertNotIn("dauer_s", start)
        self.assertEqual((end["ereignis"], end["ergebnis"], end["rolle"]), ("lauf_ende", "gruen", "pruefen"))
        self.assertGreaterEqual(end["dauer_s"], 0)
        self.assertEqual(end["zaehler"]["tokens_eingabe"], 1000)


class BuildRunTest(BuildCase):
    def rows(self):
        path, = (self.tmp / "puffer").glob("*/ereignisse.jsonl")
        return [json.loads(line) for line in path.read_text().splitlines()]

    def test_build_end_carries_duration_and_slice(self):
        self.set_partner("sleep 0.3")
        self.start()
        time.sleep(1.5)  # fetching the result late must not count
        self.finish(8)
        end = self.rows()[-1]
        self.assertEqual((end["ereignis"], end["scheibe"], end["ergebnis"], end["issue"]),
                         ("lauf_ende", "1/2", "ohne_aenderung", 3))
        self.assertTrue(0.2 <= end["dauer_s"] < 1.4, end["dauer_s"])

    def test_build_survives_a_blocked_buffer(self):
        (self.tmp / "puffer").write_text("im Weg")
        self.set_partner("true")
        self.start()
        self.finish(8)
        self.assertEqual(len(self.usage()), 2)

    def test_duration_without_exit_file_or_start_time(self):
        log = self.tmp / "build.log"
        log.write_text("x")
        os.utime(log, (110, 110))
        missing = Path(self.tmp / "build.exit")
        self.assertEqual(build.build_seconds({"beginn": 100.0}, log, missing), 10)
        self.assertIsNone(build.build_seconds({}, log, missing))


if __name__ == "__main__":
    unittest.main()
