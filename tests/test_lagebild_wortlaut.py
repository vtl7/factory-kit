"""Wortlaut im Lagebild, ohne Netz."""
import json
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest import mock
from helpers import ROOT, lib

sys.path.insert(0, str(ROOT / 'kit'))
from lagebild.github import Source
from lagebild import model
from lagebild import settings


def response(data):
    return 'HTTP/2.0 200 OK\r\n\r\n' + json.dumps(data)


class WordingTest(unittest.TestCase):
    def test_latest_writer_and_markers(self):
        issue = {'number': 3, 'title': 'Auftrag', 'html_url': 'https://example.com/o/r/issues/3',
                 'labels': [{'name': 'Wartet auf dich'}], 'updated_at': '2026-01-01T00:00:00Z'}
        def comment(login, body):
            return {'user': {'login': login}, 'body': body,
                    'html_url': 'https://example.com/o/r/issues/3#issuecomment-1',
                    'author_association': 'NONE'}
        comments = [comment('writer', 'Frage an dich: **Welche Farbe?**'),
                    comment('guest', 'Frage an dich: Falsch'),
                    comment('writer', 'Ohne Frage'),
                    comment('writer', lib.format_marker(lib.BUFFER_MARK, {}))]
        def fake(args, cwd=None, input_text=None, timeout=None):
            path = args[-1]
            if 'collaborators' in path:
                return 0, json.dumps({'permission': 'write' if 'writer' in path else 'read'}), ''
            if 'issues?state' in path:
                return 0, response([issue]), ''
            if 'pulls?state' in path:
                return 0, response([]), ''
            return 0, response(comments), ''
        with mock.patch.object(lib, 'run', side_effect=fake):
            self.assertEqual(Source().fetch('o/r')['issues'][0]['wording'], {})
        comments.pop(2)
        with mock.patch.object(lib, 'run', side_effect=fake):
            self.assertEqual(Source().fetch('o/r')['issues'][0]['wording'], {'frage': 'Welche Farbe?'})

    def test_timeout_and_marker_name_in_text(self):
        source = Source()
        item = {'number': 3}
        with mock.patch.object(source, '_pages', side_effect=subprocess.TimeoutExpired('gh', 1)):
            self.assertEqual(source._issue_wording('o/r', 'repos/o/r', item, ['Wartet auf dich']), {})
        comments = [{'body': 'Frage an dich: Alt?'}, {'body': 'Der Marker fabrik-urteil fehlt.'}]
        with mock.patch.object(source, '_pages', return_value=comments), \
             mock.patch.object(source, '_can_write', return_value=True):
            self.assertEqual(source._issue_wording('o/r', 'repos/o/r', item, ['Wartet auf dich']), {})

    def test_clean_and_permission_failure(self):
        source = Source()
        self.assertEqual(source._wording('Vorschlag: **A\u200b B**\nVorschlag: C\x00 D', 'Vorschlag:'),
                         'A B; C D')
        self.assertEqual(len(source._wording('Vorschlag: ' + 'x' * 300, 'Vorschlag:')), 240)

    def test_issue_permission_error_is_local(self):
        issue = {'number': 3, 'title': 'Auftrag', 'html_url': 'https://example.com/o/r/issues/3',
                 'body': 'Vorschlag: Ein Schritt', 'user': {'login': 'writer'},
                 'author_association': 'NONE', 'labels': [{'name': 'Vorfall'}],
                 'updated_at': '2026-01-01T00:00:00Z'}
        calls = []
        def fake(args, cwd=None, input_text=None, timeout=None):
            path = args[-1]
            calls.append(path)
            if 'collaborators' in path:
                return 1, '', 'Fehler'
            if 'issues?state' in path:
                return 0, response([issue]), ''
            return 0, response([]), ''
        with mock.patch.object(lib, 'run', side_effect=fake):
            result = Source().fetch('o/r')
        self.assertEqual(result['issues'][0]['wording'], {})
        self.assertIn('repos/o/r/collaborators/writer/permission', calls)

    def test_skill_lines(self):
        for name, line in [('abnahme', 'Zu prüfen:'), ('abnahme', 'Vorschlag:'),
                           ('bauen', 'Frage an dich:'), ('pruefen', 'Frage an dich:')]:
            self.assertIn(line, (ROOT / 'kit' / 'skills' / name / 'SKILL.md').read_text())

    def test_model_uses_wording_and_fallback(self):
        issue = {'number': 3, 'title': 'Auftrag', 'url': 'https://example.com/o/r/issues/3',
                 'labels': ['Vorfall'], 'updated': 100, 'wording': {'vorschlag': 'Ein Schritt'}}
        snapshot = {'projects': ['o/r'], 'sessions': {'at': 100, 'data': []},
                    'github': {'o/r': {'at': 100, 'data': {'issues': [issue], 'pulls': []}}}}
        options = SimpleNamespace(**settings.DEFAULTS)
        row = model.build(snapshot, options, 100)['groups'][0]['rows'][0]
        self.assertEqual(row['reason'], 'Vorschlag: „Ein Schritt“')
        issue['wording'] = {}
        row = model.build(snapshot, options, 100)['groups'][0]['rows'][0]
        self.assertEqual(row['reason'], 'Etwas hat sich unerwartet verhalten.')
