"""Tests für das lokale Lagebild."""
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import ROOT, git, lib
from test_daten import DataCase
import usage
import sys
sys.path.insert(0, str(ROOT / 'kit'))
from lagebild import settings, projects, claude, model


class LagebildTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        patch = mock.patch.dict(os.environ, FABRIK_LAGEBILD_FILE=str(self.folder / 'lagebild.yml'),
                                FABRIK_PROJECTS_FILE=str(self.folder / 'projekte.json'),
                                FABRIK_DATEN_FILE=str(self.folder / 'daten.yml'))
        patch.start()
        self.addCleanup(patch.stop)

    def test_settings(self):
        self.assertEqual(vars(settings.load()), settings.DEFAULTS)
        path = self.folder / 'lagebild.yml'
        path.write_text('port: 9000\n', encoding='utf-8')
        self.assertEqual(settings.load().port, 9000)
        for value in ('0', 'nein'):
            path.write_text('port: ' + value, encoding='utf-8')
            with self.assertRaises(lib.FabrikError):
                settings.load()
        path.write_text('fremd: 2', encoding='utf-8')
        with self.assertRaises(lib.FabrikError):
            settings.load()

    def test_projects_and_broken_file(self):
        self.assertEqual(projects.repo_of_url('git@' + 'github.com:o/beispiel-shop.git'), 'o/beispiel-shop')
        self.assertEqual(projects.repo_of_url('https://example.com/o/r.git'), 'example.com/o/r')
        self.assertIsNone(projects.repo_of_url('/tmp/repo'))
        self.assertEqual(projects.load(), [])
        path = self.folder / 'projekte.json'
        path.write_text('{', encoding='utf-8')
        with self.assertRaises(lib.FabrikError):
            projects.load()
        self.assertEqual(path.read_text(), '{')

    def test_register_and_locate_worktree(self):
        repo = self.folder / 'repo'
        repo.mkdir()
        git(repo, 'init', '-q', '-b', 'main')
        (repo / 'README').write_text('x')
        git(repo, '-c', 'user.name=t', '-c', 'user.email=t@example.com', 'add', '.')
        git(repo, '-c', 'user.name=t', '-c', 'user.email=t@example.com', 'commit', '-qm', 'start')
        git(repo, 'remote', 'add', 'origin', 'https://github.com/o/beispiel-shop.git')
        work = self.folder / 'work'
        git(repo, 'worktree', 'add', '-qb', 'fabrik/12-test', str(work))
        self.assertEqual(projects.register(str(work)), 'o/beispiel-shop')
        self.assertEqual(Path(projects.load()[0]['ordner']).resolve(), repo.resolve())
        found = claude.locate([{'folder': str(work), 'state': 'arbeitet', 'name': 'A'},
                               {'folder': '/missing', 'state': 'arbeitet'}], projects.load())
        self.assertEqual((len(found), found[0]['issue'], found[0]['repo']), (1, 12, 'o/beispiel-shop'))

    def test_claude_states(self):
        entries = [{'cwd': '/tmp/a', 'status': 'busy'},
                   {'cwd': '/tmp/b', 'status': 'waiting', 'waitingFor': 'permission prompt'},
                   {'cwd': '/tmp/c', 'state': 'blocked'},
                   {'cwd': '/tmp/d', 'status': 'idle'},
                   {'cwd': '/tmp/e', 'state': 'working'},
                   {'cwd': '/tmp/f', 'state': 'done'},
                   {'cwd': '/tmp/g', 'status': 'fremd'}, {'name': 'ohne Ordner'}]
        with mock.patch.object(lib, 'run', return_value=(0, json.dumps(entries), '')):
            self.assertEqual([x['state'] for x in claude.sessions(2)],
                             ['arbeitet', 'wartet_freigabe', 'wartet_antwort', 'ruht',
                              'arbeitet', 'ruht', 'unbekannt'])
        with mock.patch.object(lib, 'run', return_value=(1, '', 'kaputt')):
            with self.assertRaises(lib.FabrikError):
                claude.sessions(2)

    def test_import_failure_does_not_mark(self):
        fake = mock.Mock()
        fake.sync.side_effect = lib.FabrikError('Nicht lesbar')
        lock = mock.MagicMock()
        lock.__enter__.return_value = True
        with mock.patch.object(projects.daten, 'load_settings', return_value=('o/r', 'quelle')), \
             mock.patch.object(projects.daten, 'store_lock', return_value=lock), \
             mock.patch.object(projects.daten, 'Store', return_value=fake):
            self.assertIn('Nicht lesbar', projects.import_data_repo())
        self.assertFalse(projects._read()['uebernommen'])
        self.assertFalse((self.folder / 'projekte.json').exists())

    def test_model_loading_and_expiry(self):
        repo = 'o/beispiel-shop'
        snap = {'projects': [repo], 'sessions': {'at': None, 'data': [], 'error': None},
                'github': {repo: {'at': None, 'data': None, 'error': None}}}
        result = model.build(snap, settings.load(), 100)
        self.assertEqual((result['loading'], result['headline']), (True, 'Wird gelesen …'))
        snap['sessions'] = {'at': 100, 'data': [], 'error': None}
        snap['github'][repo] = {'at': 1, 'data': {'issues': [
            {'number': 1, 'title': 'Alt', 'url': 'https://example.com/i/1',
             'labels': ['Vorfall'], 'updated': 1}], 'pulls': []}, 'error': 'Ausfall'}
        result = model.build(snap, settings.load(), 4000)
        self.assertEqual(result['count'], 0)
        self.assertTrue(any('nur wartende Sitzungen' in note for note in result['notes']))

    def test_import_only_once(self):
        from lagebild import projects
        fake = mock.Mock()
        fake.projects.return_value = {'beispiel-shop': {'repo': 'o/beispiel-shop'}}
        lock = mock.MagicMock()
        lock.__enter__.return_value = True
        with mock.patch.object(projects.daten, 'load_settings', return_value=('o/r', 'quelle')), \
             mock.patch.object(projects.daten, 'store_lock', return_value=lock), \
             mock.patch.object(projects.daten, 'Store', return_value=fake):
            self.assertIsNone(projects.import_data_repo())
            self.assertIsNone(projects.import_data_repo())
        self.assertEqual(len(projects.load()), 1)
        fake.sync.assert_called_once()

    def test_model_failure_keeps_waiting_session(self):
        repo = 'o/beispiel-shop'
        snap = {'projects': [repo], 'sessions': {'at': 100, 'data': [
            {'repo': repo, 'issue': 9, 'state': 'wartet_freigabe', 'name': 'Sitzung'}], 'error': None},
            'github': {repo: {'at': None, 'data': None, 'error': 'nicht lesbar'}}}
        result = model.build(snap, settings.load(), 100)
        self.assertEqual(result['count'], 1)
        self.assertEqual(result['groups'][0]['rows'][0]['title'], 'Sitzung ohne lesbaren Auftrag')
        self.assertIn('GitHub nicht lesbar', result['notes'][0])

    def test_model_urgency_and_working_override(self):
        repo = 'o/beispiel-shop'
        def issue(number, labels):
            return {'number': number, 'title': 'Auftrag', 'url': 'https://example.com/i',
                    'labels': labels, 'updated': number}
        issues = [issue(1, ['Wartet auf dich']), issue(2, ['Dringend', 'Wartet auf dich']),
                  issue(3, ['Vorfall']), issue(4, ['Festgefahren']), issue(5, ['Stapel']),
                  issue(6, ['Dringend'])]
        sessions = [{'repo': repo, 'issue': n, 'state': 'arbeitet', 'name': 'B'} for n in (4, 5)]
        snap = {'projects': [repo], 'sessions': {'at': 20, 'data': sessions, 'error': None},
                'github': {repo: {'at': 20, 'data': {'issues': issues, 'pulls': []}, 'error': None}}}
        groups = model.build(snap, settings.load(), 20)['groups']
        self.assertEqual([r['number'] for r in groups[0]['rows']], [3, 2, 1])
        self.assertEqual([r['number'] for r in groups[1]['rows']], [4, 5])
        self.assertNotIn(6, [r['number'] for group in groups for r in group['rows']])

    def test_model_stale_github_shows_last_success(self):
        repo = 'o/beispiel-shop'
        issue = {'number': 1, 'title': 'Auftrag', 'url': 'https://example.com/i',
                 'labels': ['Vorfall'], 'updated': 1}
        snap = {'projects': [repo], 'sessions': {'at': 400, 'data': [], 'error': None},
                'github': {repo: {'at': 1, 'data': {'issues': [issue], 'pulls': []}, 'error': 'Ausfall'}}}
        result = model.build(snap, settings.load(), 400)
        self.assertEqual(result['count'], 1)
        self.assertTrue(result['headline'].startswith('Mindestens'))
        self.assertEqual(len(result['notes']), 1)
        self.assertIn('GitHub gerade nicht lesbar', result['notes'][0])

    def test_model_steps(self):
        repo = 'o/beispiel-shop'
        issue = {'number': 4, 'title': 'Auftrag', 'url': 'https://example.com/i/4',
                 'labels': ['In Arbeit', 'T2'], 'updated': 10}
        pull = {'number': 8, 'issue': 4, 'url': 'https://example.com/p/8', 'open': True,
                'merged': False, 'head_sha': 'abc', 'labels': [], 'updated': 20,
                'verdicts': [], 'rounds': 1}
        snap = {'projects': [repo], 'sessions': {'at': 30, 'data': [], 'error': None},
                'github': {repo: {'at': 30, 'data': {'issues': [issue], 'pulls': [pull]}, 'error': None}}}
        row = model.build(snap, settings.load(), 30)['groups'][0]['rows'][0]
        self.assertEqual(row['step'], 1)
        self.assertIn('2. Runde', row['details'])
        self.assertIn('keine Sitzung auf diesem Rechner', row['details'])
        pull['verdicts'] = [{'sha': 'abc', 'urteil': 'APPROVE', 'slice': '1/2'}]
        row = model.build(snap, settings.load(), 30)['groups'][0]['rows'][0]
        self.assertEqual((row['step'], row['details'][0]), (0, 'Teil 2 von 2'))
        pull['verdicts'][0]['slice'] = '2/2'
        self.assertEqual(model.build(snap, settings.load(), 30)['groups'][0]['rows'][0]['step'], 2)
        pull['merged'] = True
        self.assertEqual(model.build(snap, settings.load(), 30)['groups'][0]['rows'][0]['step'], 3)

    def test_model_priority_steps_and_stale(self):
        repo = 'o/beispiel-shop'
        issue = lambda n, labels: {'number': n, 'title': 'Auftrag', 'url': 'https://example.com',
                                   'labels': labels, 'updated': 100}
        snap = {'projects': [repo], 'sessions': {'at': 200, 'data': [
            {'repo': repo, 'issue': 2, 'state': 'arbeitet', 'name': 'B'},
            {'repo': repo, 'issue': 3, 'state': 'wartet_antwort', 'name': 'A'}], 'error': None},
            'github': {repo: {'at': 200, 'data': {'issues': [issue(1, ['Vorfall']),
            issue(2, ['Wartet auf dich']), issue(3, ['In Arbeit'])], 'pulls': []}, 'error': None}}}
        result = model.build(snap, settings.load(), 200)
        self.assertEqual([r['number'] for r in result['groups'][0]['rows']], [1, 3])
        self.assertEqual(result['groups'][1]['rows'][0]['number'], 2)
        self.assertEqual(result['count'], 2)
        snap['sessions']['at'] = 1
        snap['github'][repo]['at'] = 1
        result = model.build(snap, settings.load(), 4000)
        self.assertEqual(result['headline'], 'Nicht alles lesbar, sonst braucht dich nichts')
        self.assertEqual(result['count'], 0)

    def test_every_waiting_session_without_order_has_its_own_row(self):
        repo = 'o/beispiel-shop'
        waiting = [{'repo': repo, 'issue': None, 'state': 'wartet_antwort', 'name': n} for n in ('A', 'B')]
        resting = {'repo': repo, 'issue': None, 'state': 'ruht', 'name': 'C'}
        snap = {'projects': [repo], 'sessions': {'at': 10, 'data': waiting + [resting], 'error': None},
                'github': {repo: {'at': 10, 'data': {'issues': [], 'pulls': []}, 'error': None}}}
        result = model.build(snap, settings.load(), 10)
        self.assertEqual(result['headline'], '2 Sachen brauchen dich')
        self.assertEqual([r['sessions'] for r in result['groups'][0]['rows']], [['A'], ['B']])

    def test_part_comes_from_the_last_verdict_after_a_new_push(self):
        repo = 'o/beispiel-shop'
        issue = {'number': 4, 'title': 'Auftrag', 'url': 'https://example.com/i/4',
                 'labels': ['In Arbeit'], 'updated': 10}
        pull = {'number': 8, 'issue': 4, 'url': 'https://example.com/p/8', 'open': True, 'merged': False,
                'head_sha': 'new', 'labels': [], 'updated': 20, 'rounds': 0,
                'verdicts': [{'sha': 'old', 'urteil': 'APPROVE', 'slice': '1/3'}]}
        snap = {'projects': [repo], 'sessions': {'at': 30, 'data': [], 'error': None},
                'github': {repo: {'at': 30, 'data': {'issues': [issue], 'pulls': [pull]}, 'error': None}}}
        row = model.build(snap, settings.load(), 30)['groups'][0]['rows'][0]
        self.assertEqual((row['step'], row['details'][0]), (1, 'Teil 2 von 3'))

    def test_blocked_background_session_needs_you_even_when_idle(self):
        entries = [{'cwd': '/tmp/a', 'status': 'idle', 'state': 'blocked'},
                   {'cwd': '/tmp/b', 'status': 'busy', 'state': 'blocked'},
                   {'cwd': '/tmp/c', 'status': 'idle', 'state': 'done'}]
        with mock.patch.object(lib, 'run', return_value=(0, json.dumps(entries), '')):
            self.assertEqual([x['state'] for x in claude.sessions(2)], ['wartet_antwort', 'arbeitet', 'ruht'])

    def test_headline_with_one_thing_and_stale_data_and_missing_session_at_acceptance(self):
        repo = 'o/beispiel-shop'
        issues = [{'number': 1, 'title': 'A', 'url': 'https://example.com/i/1', 'labels': ['Vorfall'], 'updated': 1},
                  {'number': 2, 'title': 'B', 'url': 'https://example.com/i/2', 'labels': ['In Arbeit'],
                   'updated': 2}]
        pull = {'number': 8, 'issue': 2, 'url': 'https://example.com/p/8', 'open': False, 'merged': True,
                'head_sha': 'a', 'labels': [], 'updated': 2, 'verdicts': [], 'rounds': 0}
        snap = {'projects': [repo], 'sessions': {'at': 400, 'data': [], 'error': None},
                'github': {repo: {'at': 10, 'data': {'issues': issues, 'pulls': [pull]}, 'error': None}}}
        result = model.build(snap, settings.load(), 400)
        self.assertEqual(result['headline'], 'Mindestens 1 Sache braucht dich')
        self.assertEqual(result['groups'][1]['rows'][0]['details'], ['keine Sitzung auf diesem Rechner'])


class ImportFromDataRepoTest(DataCase):
    def test_entries_are_taken_over_once_and_a_failure_is_made_up_for(self):
        self.set_up()
        path = self.tmp / 'projekte.json'
        self.remote.path.rename(self.tmp / 'weg.git')
        shutil.rmtree(usage.log_path().parent / 'daten')  # ohne Klon muss neu geholt werden
        self.assertIsNotNone(projects.import_data_repo())
        self.assertFalse(path.exists())
        (self.tmp / 'weg.git').rename(self.remote.path)
        self.assertIsNone(projects.import_data_repo())
        self.assertEqual([entry['repo'] for entry in projects.load()], ['own/probe'])
        path.write_text(json.dumps({'uebernommen': True, 'projekte': []}), encoding='utf-8')
        self.assertIsNone(projects.import_data_repo())
        self.assertEqual(projects.load(), [])
