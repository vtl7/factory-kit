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

class PartTwoCalculationTest(unittest.TestCase):
    def test_revert_does_not_count_as_merge_or_round(self):
        revert = pr(3, revert=True, gemergt='2026-01-03T10:00:00+00:00',
                    urteile=[{'urteil': 'CHANGES', 'zeit': STAMP}])
        [one] = a.orders('probe', {1: issue()}, {3: revert}, [])
        self.assertIsNone(one['merged'])
        self.assertIsNone(one['rounds'])
        self.assertIsNone(one['duration'])

    def test_judgment_words_and_split(self):
        before = [{'rounds': 1}] * 20
        after = [{'rounds': 0}] * 20
        self.assertEqual(a._judgment(before, after, 'runden'), 'besser')
        self.assertEqual(a._judgment(after, before, 'runden'), 'schlechter')
        self.assertEqual(a._judgment([], [], 'runden'), 'nicht zu unterscheiden')
        cut = a.stamp(STAMP)
        rows = [{'project': 'probe', 'number': 1, 'build_start': cut, 'pr_start': cut}]
        self.assertEqual(a._split(rows, cut, ('probe', 1)), ([], [], 0))


class PartTwoStoreTest(DataCase):
    def test_entry_and_issue(self):
        self.set_up()
        proposal = {'kennzahl': 'runden', 'teil': 'bauen', 'ziel': 'kit', 'entscheidung': 'angenommen'}
        with mock.patch.object(a.daten, 'load_settings', return_value=(DATA, 'a' * 12)):
            name = a.add_entry([proposal])
            path = 'auswertungen/' + name + '.json'
            entry = json.loads(self.remote.read(path))
            a.check_entry(entry)
            self.assertEqual(entry['vorschlaege'], [proposal])
            a.add_issue(name, 1, 7)
            a.add_issue(name, 1, 7)
            self.assertEqual(json.loads(self.remote.read(path))['vorschlaege'][0]['issue'], 7)
            with self.assertRaises(a.lib.FabrikError):
                a.add_issue('../bad', 1, 8)

class PartTwoMoreStoreTest(DataCase):
    def test_empty_entry_unknown_target_and_visibility(self):
        self.set_up()
        with mock.patch.object(a.daten, 'load_settings', return_value=(DATA, 'a' * 12)):
            name = a.add_entry([])
            self.assertEqual(json.loads(self.remote.read('auswertungen/' + name + '.json'))['vorschlaege'], [])
            with self.assertRaises(a.lib.FabrikError) as error:
                a.add_entry([{'kennzahl': 'runden', 'teil': 'bauen', 'ziel': 'secret-target',
                              'entscheidung': 'angenommen'}])
            self.assertNotIn('secret-target', str(error.exception))
            before = self.remote.files()
            self.remote.visibility = 'PUBLIC'
            with self.assertRaises(a.lib.FabrikError):
                a.add_entry([])
            self.assertEqual(self.remote.files(), before)

    def test_since_last_and_words(self):
        self.assertIsNone(a.closed_jobs_since_last_evaluation())
        self.set_up()
        with mock.patch.object(a.daten, 'load_settings', return_value=(DATA, 'a' * 12)):
            self.assertEqual(a.closed_jobs_since_last_evaluation(), 0)
            a.add_entry([])
            self.assertEqual(a.closed_jobs_since_last_evaluation(), 0)
        with mock.patch.dict(a.os.environ, {'FABRIK_PRIVATE_WORDS': ''}):
            with self.assertRaises(a.lib.FabrikError):
                a.check_words('Text', self.repo)
            with mock.patch.dict(a.os.environ, {'FABRIK_PRIVATE_WORDS': 'Geheim'}):
                self.assertIn((2, 'Geheim'), a.check_words('frei\ngeheim', self.repo))

    def test_invalid_proposal_and_rejected_issue(self):
        self.set_up()
        with self.assertRaises(a.lib.FabrikError):
            a._proposal('kennzahl=runden,kennzahl=schaden')
        with self.assertRaises(a.lib.FabrikError):
            a._proposal('kennzahl=runden,issue=private-text')
        with mock.patch.object(a.daten, 'load_settings', return_value=(DATA, 'a' * 12)):
            name = a.add_entry([{'kennzahl': 'runden', 'teil': 'bauen', 'ziel': 'kit',
                                 'entscheidung': 'abgelehnt'}])
            with self.assertRaises(a.lib.FabrikError):
                a.add_issue(name, 1, 4)


class PartTwoCliTest(unittest.TestCase):
    def test_cli_errors_and_words(self):
        from argparse import ArgumentParser
        from io import StringIO
        parser = ArgumentParser()
        a.add_commands(parser)
        args = parser.parse_args(['wortpruefung', '-'])
        with mock.patch.object(a.sys, 'stdin', StringIO('Geheim')):
            with mock.patch.dict(a.os.environ, {'FABRIK_PRIVATE_WORDS': 'Geheim'}):
                self.assertEqual(a.execute(args, Path.cwd()), 1)
        with mock.patch.object(a.sys, 'stdin', StringIO('frei')):
            with mock.patch.dict(a.os.environ, {'FABRIK_PRIVATE_WORDS': 'Geheim'}):
                self.assertEqual(a.execute(args, Path.cwd()), 0)
        import tempfile
        with tempfile.TemporaryDirectory() as empty:
            with mock.patch.dict(a.os.environ, {'FABRIK_PRIVATE_WORDS': ''}):
                with mock.patch.object(a.sys, 'stdin', StringIO('frei')):
                    self.assertEqual(a.execute(args, Path(empty)), 2)

class PartTwoReportTest(unittest.TestCase):
    def test_missing_issue_is_resolved_after_number(self):
        data = {'projects': {'probe': {'repo': 'own/probe'}},
                'snapshots': {'probe': []}, 'events': {'probe': []}, 'invalid': 0,
                'entries': [('2026-01-01T100000Z', {'schema': 1, 'zeit': STAMP,
                    'vorschlaege': [{'kennzahl': 'runden', 'teil': 'bauen', 'ziel': 'probe',
                                    'entscheidung': 'angenommen'}]})]}
        self.assertIn('Issue-Nummer fehlt', a.report(data))
        self.assertIn('## Offen', a.report(data))
        data['entries'][0][1]['vorschlaege'][0]['issue'] = 7
        self.assertNotIn('Issue-Nummer fehlt', a.report(data))
        self.assertNotIn('## Offen', a.report(data))
        self.assertIn('Umsetzung unbekannt', a.report(data))

    def test_revert_with_refs_keeps_duration_of_original(self):
        early = '2026-01-01T11:00:00+00:00'
        late = '2026-01-03T11:00:00+00:00'
        start = event('lauf_start', rolle='bauen', hersteller='alpha', modell='m1',
                      stufe='standard', zeit=STAMP)
        [one] = a.orders('probe', {1: issue()}, {2: pr(gemergt=early),
                            3: pr(3, revert=True, gemergt=late, urteile=[{'urteil': 'CHANGES', 'zeit': late}])}, [start])
        self.assertEqual(one['merged'], a.stamp(early))
        self.assertEqual(one['duration'], 3600)
        self.assertIsNone(one['rounds'])

class PartTwoWordsTest(DataCase):
    def test_project_words_and_own_project_exception(self):
        self.set_up()
        settings = (DATA, 'a' * 12)
        with mock.patch.object(a.daten, 'load_settings', return_value=settings):
            store = a.daten.Store(DATA, 5)
            store.clone.mkdir(parents=True, exist_ok=True)
            store.write_projects({'probe': {'repo': 'own/probe'},
                                  'fern': {'repo': 'elsewhere/remote-name'}})
            with mock.patch.dict(a.os.environ, {'FABRIK_PRIVATE_WORDS': 'Geheim'}):
                found = a.check_words('fern remote-name elsewhere\nprobe own/probe', self.repo)
                self.assertIn((1, 'fern'), found)
                self.assertIn((1, 'remote-name'), found)
                self.assertNotIn((2, 'probe'), found)
                self.assertNotIn((2, 'own/probe'), found)


class SetupTableTest(unittest.TestCase):
    """Criterion 3: one row per setup with model and stage, not only per kind."""

    def test_rows_per_model_and_no_pipe_inside_a_cell(self):
        issues = [issue(1), issue(3)]
        prs = [pr(2, gemergt=STAMP), pr(4, issues=[3], gemergt=STAMP)]
        rows = []
        for number, model in ((1, 'model-a'), (3, 'model-b')):
            rows += [event('lauf_start', issue=number, rolle='bauen', hersteller='codex', modell=model,
                           stufe='standard'),
                     event('lauf_start', issue=number, rolle='pruefen', hersteller='claude', modell='judge')]
        data = {'projects': {'probe': {'repo': 'own/probe'}}, 'events': {'probe': rows}, 'entries': [],
                'invalid': 0, 'snapshots': {'probe': [{'schema': 1, 'projekt': 'probe', 'stand': STAMP,
                                                       'issues': issues, 'prs': prs}]}}
        text = a.report(data)
        for model in ('model-a', 'model-b'):
            self.assertIn('| baut codex %s standard; prüft claude judge; über Kreuz | 1 |' % model, text)
        for block in text.split('\n\n'):
            table = [line for line in block.splitlines() if line.startswith('|')]
            self.assertEqual(len({line.count('|') for line in table}) <= 1, True, block)


class FormatTest(unittest.TestCase):
    def test_numbers_are_short_and_unknown_halts_are_not_zero(self):
        self.assertEqual(a.number(8 / 19), '0,42')
        self.assertEqual(a.number(4), '4')
        self.assertEqual(a.number(10), '10')
        data = {'projects': {'probe': {'repo': 'own/probe'}}, 'events': {'probe': []}, 'entries': [], 'invalid': 0,
                'snapshots': {'probe': [{'schema': 1, 'projekt': 'probe', 'stand': STAMP, 'issues': [issue()],
                                         'prs': [pr()]}]}}
        self.assertIn('| unbekannt (0 Fälle) | unbekannt | Punkte 1, Tokens 1, Halt 1 |', a.report(data))
