"""Tests für Vorschläge und lange liegende Einträge im Lagebild."""
import sys
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from helpers import ROOT

sys.path.insert(0, str(ROOT / 'kit'))
from lagebild import links, model, settings

NOW = 50 * 86400
REPO = 'example.com/gruppe/projekt'


def issue(number, labels, days=40):
    return {'number': number, 'title': 'Beispiel %d' % number,
            'url': 'https://example.com/issues/%d' % number,
            'labels': labels, 'updated': NOW - days * 86400}


def snapshot(issues, sessions=None, pulls=None):
    return {'projects': [REPO], 'sessions': {'at': NOW, 'data': sessions or [], 'error': None},
            'github': {REPO: {'at': NOW, 'data': {'issues': issues, 'pulls': pulls or []}, 'error': None}}}


def group(result, key):
    return next((g['rows'] for g in result['groups'] if g['key'] == key), [])


class VorausTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        folder = Path(temporary.name)
        patch = mock.patch.dict(os.environ, FABRIK_LAGEBILD_FILE=str(folder / 'lagebild.yml'),
                                FABRIK_PROJECTS_FILE=str(folder / 'projekte.json'),
                                FABRIK_DATEN_FILE=str(folder / 'daten.yml'))
        patch.start()
        self.addCleanup(patch.stop)

    def test_urgent_stapel_precedes_oldest_and_has_click_sentence(self):
        snap = snapshot([issue(1, ['Stapel']), issue(7, ['Stapel', 'Dringend'], 20),
                         issue(2, ['Konzept']), issue(3, ['Idee'])])
        result = model.build(snap, settings.load(), NOW)
        row = group(result, 'naechstes')[0]
        self.assertEqual((row['number'], row['kind'], row['reason'], row['urgent']),
                         (7, 'Auftrag', 'Nächster im Stapel.', True))
        self.assertEqual((row['target']['sentence'], row['target']['number'], row['goes']),
                         ('start', 7, 'neue Sitzung'))
        self.assertEqual(links.sentence('start', 7), 'Starte Auftrag #7')
        self.assertEqual(result['count'], 0)
        self.assertNotIn('step', row)
        self.assertNotIn('step_name', row)

    def test_rank_and_exclusions(self):
        snap = snapshot([issue(3, ['Stapel']), issue(4, ['Konzept']), issue(5, ['Idee'])])
        self.assertEqual(group(model.build(snap, settings.load(), NOW), 'naechstes')[0]['number'], 3)
        snap['github'][REPO]['data']['issues'][0]['labels'] = ['Wartet auf dich']
        self.assertEqual(group(model.build(snap, settings.load(), NOW), 'naechstes'), [])
        snap['github'][REPO]['data']['issues'] = [issue(4, ['Konzept']), issue(5, ['Idee'])]
        row = group(model.build(snap, settings.load(), NOW), 'naechstes')[0]
        self.assertEqual((row['number'], row['target']['sentence'], row['reason']),
                         (4, 'konzept', 'Ältestes Konzept, noch nicht geklärt.'))
        self.assertEqual(links.sentence('konzept', 4), 'Lass uns das Konzept #4 klären')
        snap['github'][REPO]['data']['issues'] = [issue(5, ['Idee'])]
        row = group(model.build(snap, settings.load(), NOW), 'naechstes')[0]
        self.assertEqual((row['number'], row['target']['sentence'], row['reason']),
                         (5, 'idee', 'Älteste Idee.'))
        self.assertEqual(links.sentence('idee', 5), 'Lass uns über die Idee #5 sprechen')

    def test_no_proposal_for_active_project_or_old_sources(self):
        snap = snapshot([issue(1, ['Stapel']), issue(2, ['In Arbeit'])])
        self.assertFalse(group(model.build(snap, settings.load(), NOW), 'naechstes'))
        snap['github'][REPO]['data']['issues'] = [issue(1, ['Stapel'])]
        snap['sessions']['at'] = NOW - 61
        self.assertFalse(group(model.build(snap, settings.load(), NOW), 'naechstes'))
        snap['sessions']['at'] = NOW
        snap['projects_error'] = 'Fehler'
        self.assertFalse(group(model.build(snap, settings.load(), NOW), 'naechstes'))
        snap.pop('projects_error')
        snap['github'][REPO]['at'] = NOW - 301
        self.assertFalse(group(model.build(snap, settings.load(), NOW), 'naechstes'))
        snap['github'][REPO]['at'] = NOW
        snap['github'][REPO]['error'] = 'Fehler'
        self.assertFalse(group(model.build(snap, settings.load(), NOW), 'naechstes'))

    def test_pr_and_session_exclude_proposal(self):
        snap = snapshot([issue(1, ['Stapel']), issue(2, ['Konzept'])],
                        pulls=[{'issue': 1, 'number': 9, 'open': True, 'merged': False, 'updated': NOW,
                                'verdicts': [], 'head_sha': 'abc', 'rounds': 0, 'labels': [],
                                'url': 'https://example.com/pulls/9'}])
        self.assertEqual(group(model.build(snap, settings.load(), NOW), 'naechstes')[0]['number'], 2)
        snap['github'][REPO]['data']['pulls'][0].update(open=False, merged=True)
        self.assertEqual(group(model.build(snap, settings.load(), NOW), 'naechstes')[0]['number'], 2)
        snap['github'][REPO]['data']['pulls'] = []
        snap['sessions']['data'] = [{'repo': REPO, 'issue': 1, 'state': 'ruht', 'name': 'Beispiel'}]
        self.assertEqual(group(model.build(snap, settings.load(), NOW), 'naechstes')[0]['number'], 2)

    def test_liegezeiten_and_thresholds(self):
        snap = snapshot([issue(1, ['Stapel'], 20), issue(2, ['Konzept'], 40),
                         issue(3, ['Idee'], 30), issue(4, ['Stapel'], 14)])
        row = group(model.build(snap, settings.load(), NOW), 'liegt')[0]
        self.assertEqual((row['number'], row['moved'], row['reason']),
                         (2, NOW - 40 * 86400, '2 Einträge liegen lange, der älteste seit 40 Tagen.'))
        self.assertNotIn('target', row)
        self.assertNotIn('repo', row)
        self.assertNotIn('step', row)
        tuned = SimpleNamespace(**{**settings.DEFAULTS, 'stapel_liegt_tage': 25,
                                   'konzept_liegt_tage': 50, 'idee_liegt_tage': 29})
        row = group(model.build(snap, tuned, NOW), 'liegt')[0]
        self.assertEqual((row['number'], row['reason']), (3, '1 Eintrag liegt lange, seit 30 Tagen.'))
