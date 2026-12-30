"""Tests für Kontingenthalte im Lagebild."""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'kit'))
from lagebild import model, quota, server, settings

NOW = 2000000000


def entry(at, service='codex', event='bremse', decision='warten', issue=12, repo='konto/beispiel-shop',
          five=None, week=None):
    return {'zeit': datetime.fromtimestamp(at, timezone.utc).isoformat(), 'hersteller': service,
            'ereignis': event, 'entscheidung': decision, 'repo': repo, 'issue': issue,
            'fenster_5h': five, 'woche': week}


class HaltTests(unittest.TestCase):
    def test_partner_waiting_and_recovery(self):
        five = {'prozent': 95, 'reset': NOW + 1000}
        rows = [entry(NOW - 90, five=five), entry(NOW - 80, issue=14, five=five),
                entry(NOW - 70, service='claude', event='lauf_start', decision='starten'),
                entry(NOW - 60, service='kit', five=five),
                entry(NOW - 50, service='codex', decision='claude', issue=14, five=five)]
        self.assertEqual(quota.halts(rows, NOW), [{'service': 'codex', 'until': NOW + 1000,
                                                  'at': NOW - 80, 'waiting': []}])
        rows.append(entry(NOW - 40, event='schnappschuss', decision='frei'))
        self.assertEqual(quota.halts(rows, NOW), [])
        rows.append(entry(NOW - 30, issue=18, five=five))
        self.assertEqual(quota.halts(rows, NOW)[0]['waiting'], [('konto/beispiel-shop', 18)])
        self.assertEqual(quota.halts(rows, NOW + 1000), [])

    def test_partner_end_follows_the_window_that_holds(self):
        five = {'prozent': 95, 'reset': NOW + 7200}
        week = {'prozent': 91, 'reset': NOW + 4 * 86400}
        row = entry(NOW - 10, five=five, week=week)
        self.assertEqual(quota.halts([row], NOW)[0]['until'], NOW + 7200)
        row['grund'] = 'Nutzungslimit erreicht'
        self.assertEqual(quota.halts([row], NOW)[0]['until'], NOW + 7200)
        row['woche'] = {'prozent': 100, 'reset': NOW + 4 * 86400}
        self.assertEqual(quota.halts([row], NOW)[0]['until'], NOW + 4 * 86400)
        row.update(fenster_5h={'prozent': 40, 'reset': NOW + 7200}, woche=week)
        self.assertEqual(quota.halts([row], NOW)[0]['until'], NOW + 4 * 86400)

    def test_claude_week_and_unknown(self):
        week = {'prozent': 40, 'reset': NOW + 7 * 86400}
        rows = [entry(NOW - 20, 'claude', decision='gebremst', issue=None, week=week)]
        self.assertEqual(quota.halts(rows, NOW)[0]['until'], NOW + 7 * 86400 * .3)
        rows.append(entry(NOW - 10, 'claude', 'schnappschuss', 'unbekannt', week=week))
        self.assertEqual(len(quota.halts(rows, NOW)), 1)
        rows.append(entry(NOW - 5, 'claude', 'lauf_start', 'starten', week=week))
        self.assertEqual(len(quota.halts(rows, NOW)), 1)
        rows.append(entry(NOW - 2, 'claude', 'schnappschuss', 'frei', week=week))
        self.assertEqual(quota.halts(rows, NOW), [])

    def test_read_tail_and_bad_lines(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'usage.jsonl'
            good = entry(NOW - 1, five={'prozent': 95, 'reset': NOW + 10})
            path.write_text(json.dumps(good) + '\n' + '{kaputt\n' + json.dumps([]) + '\n' +
                            json.dumps({'zeit': 42}) + '\n' + json.dumps(good) + '\n', encoding='utf-8')
            self.assertEqual(quota.read(path), [good, good])
            self.assertEqual(quota.read(path, limit=len(json.dumps(good)) + 2), [good])
            self.assertEqual(quota.read(path.with_name('fehlt')), [])
            open_end = entry(NOW - 1, event='schnappschuss', decision='frei', five={'prozent': 3, 'reset': None})
            path.write_text(json.dumps(open_end) + '\n', encoding='utf-8')
            self.assertEqual(quota.read(path), [open_end])


class IntegrationTests(unittest.TestCase):
    def test_model_note_filters_waiting(self):
        now = NOW
        usage = [{'service': 'codex', 'until': now + 1000, 'at': now - 60,
                  'waiting': [('KONTO/BEISPIEL-SHOP', 12), ('konto/beispiel-shop', 14),
                              ('fremd/anderes', 3)]}]
        snap = {'projects': ['konto/beispiel-shop'], 'sessions': {'at': now, 'data': [], 'error': None},
                'github': {'konto/beispiel-shop': {'at': now, 'data': {'issues': [
                    {'number': 12, 'title': 'Probe', 'labels': [], 'updated': now, 'url': 'https://example.com/12'}],
                    'pulls': []}, 'error': None}}, 'usage': usage}
        view = model.build(snap, SimpleNamespace(**settings.DEFAULTS), now)
        self.assertEqual(view['count'], 0)
        self.assertIn('Es warten: beispiel-shop #12.', view['notes'][-1])
        self.assertNotIn('#14', view['notes'][-1])
        snap['github']['konto/beispiel-shop']['at'] = now - settings.DEFAULTS['github_verfall_s'] - 1
        self.assertIn('#14', model.build(snap, SimpleNamespace(**settings.DEFAULTS), now)['notes'][-1])

    def test_server_replaces_usage_on_error(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.dict(os.environ, {
                'FABRIK_USAGE_LOG': str(Path(directory) / 'usage.jsonl'),
                'FABRIK_DATEN_FILE': str(Path(directory) / 'daten.yml')}):
            calls = [[entry(NOW - 10, five={'prozent': 95, 'reset': NOW + 100})], RuntimeError('Testfehler')]
            def load(path):
                result = calls.pop(0)
                if isinstance(result, Exception):
                    raise result
                return result
            state = server.State(SimpleNamespace(**settings.DEFAULTS),
                                 projects_load=lambda: [], sessions_collect=lambda: [],
                                 records_load=lambda: ([], {}), usage_load=load, clock=lambda: NOW)
            state._get_sessions()
            self.assertEqual(len(state.snapshot()['usage']), 1)
            state._get_sessions()
            self.assertEqual(state.snapshot()['usage'], [])
            self.assertIsNone(state.snapshot()['sessions']['error'])


if __name__ == '__main__':
    unittest.main()
