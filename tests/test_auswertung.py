import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'kit' / 'auswertung'))
import auswertung as a
from test_daten import DataCase, DATA

STAMP = '2026-01-01T10:00:00+00:00'


def issue(number=1, **extra):
    row = {'nummer': number, 'angelegt': STAMP, 'geschlossen': STAMP}
    row.update(extra)
    a.snapshots.check({'schema': 1, 'projekt': 'probe', 'stand': STAMP, 'issues': [row], 'prs': []})
    return row


def pr(number=2, **extra):
    row = {'nummer': number, 'angelegt': STAMP, 'issues': [1]}
    row.update(extra)
    a.snapshots.check({'schema': 1, 'projekt': 'probe', 'stand': STAMP, 'issues': [], 'prs': [row]})
    return row


def event(kind, **extra):
    row = {'schema': 1, 'zeit': STAMP, 'ereignis': kind, 'projekt': 'probe', 'issue': 1}
    row.update(extra)
    a.events.check(row)
    return row


class CalculationTest(unittest.TestCase):
    def test_empty_and_one(self):
        self.assertEqual(a.wilson(0, 0), (0, 0))
        self.assertEqual(a.share(0, 0), 'unbekannt (0 Fälle)')
        self.assertEqual(a.orders('probe', {}, {}, []), [])
        [one] = a.orders('probe', {1: issue()}, {2: pr()}, [])
        self.assertIsNone(one['rounds'])
        self.assertIsNone(one['points'])
        self.assertEqual(one['kind'], 'unbekannt')

    def test_interval_and_entry(self):
        self.assertIsNone(a.compare(6, 10, 9, 10))
        good = {'schema': 1, 'zeit': STAMP, 'vorschlaege': []}
        a.check_entry(good)
        with self.assertRaises(a.lib.FabrikError) as error:
            a.check_entry({**good, 'secret': 'never-repeat-this'})
        self.assertNotIn('never-repeat-this', str(error.exception))

    def test_report_empty_and_unknown(self):
        data = {'projects': {'probe': {'repo': 'own/probe'}}, 'snapshots': {'probe': []},
                'events': {'probe': []}, 'entries': [], 'invalid': 1}
        text = a.report(data)
        self.assertIn('Noch keine abgeschlossenen Aufträge.', text)
        self.assertIn('kein Abzug', text)
        self.assertIn('1 ungültige', text)
        data['snapshots']['probe'] = [{'schema': 1, 'projekt': 'probe', 'stand': STAMP,
                                       'issues': [issue()], 'prs': [pr()]}]
        text = a.report(data)
        self.assertIn('## Kennzahlen', text)
        self.assertIn('1 abgeschlossene Aufträge', text)

    def test_latest_revert_and_team_kinds(self):
        for builders, reviewers, expected in [(['alpha'], ['alpha'], 'allein'),
                                               (['alpha'], ['beta'], 'über Kreuz'),
                                               (['alpha', 'beta'], ['beta', 'gamma'], 'gemischt')]:
            rows = [event('lauf_start', rolle='bauen', hersteller=name, modell='model', stufe='standard', pr=2)
                    for name in builders]
            rows += [event('lauf_start', rolle='pruefen', hersteller=name, modell='model', stufe='standard', pr=2)
                     for name in reviewers]
            [one] = a.orders('probe', {1: issue()}, {2: pr(urteile=[{'urteil': 'CHANGES', 'zeit': STAMP}]),
                                                     3: pr(3, issues=[], gemergt=STAMP, revert_von=2)}, rows)
            self.assertEqual(one['kind'], expected)
            self.assertIn('Rücknahme', one['damage'])
        self.assertEqual(a.merge_snapshots([{'issues': [issue(groesse='S')], 'prs': []},
                                            {'issues': [issue(groesse='L')], 'prs': []}])[0][1]['groesse'], 'L')


class ReadOnlyTest(DataCase):
    def test_load_does_not_commit(self):
        self.set_up()
        before = self.remote.files()
        with mock.patch.object(a.daten, 'load_settings', return_value=(DATA, 'a' * 12)):
            a.load()
        self.assertEqual(self.remote.files(), before)
