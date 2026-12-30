"""Tests für den Auswertungshinweis im Lagebild."""
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'kit'))
from lagebild import links, model, server, settings


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patch = mock.patch.dict(os.environ, FABRIK_DATEN_FILE=str(Path(self.tmp.name) / 'daten.yml'))
        patch.start()
        self.addCleanup(patch.stop)
        self.now = [1000]
        self.calls = []
        self.config = SimpleNamespace(**settings.DEFAULTS)
        self.state = server.State(self.config, clock=lambda: self.now[0],
                                  projects_load=lambda: [], sessions_collect=lambda: [],
                                  github_collect=lambda repo: {},
                                  evaluation_count=self.count)

    def count(self):
        self.calls.append(self.now[0])
        return True, 10

    def settle(self):
        for thread in self.state.threads.values():
            if thread:
                thread.join(2)

    def rows(self):
        return next((g['rows'] for g in self.state.view()['groups']
                     if g['key'] == 'naechstes'), [])

    def test_interval_threshold_and_stale_value(self):
        self.state.touch()
        self.settle()
        self.assertEqual(self.calls, [1000])
        self.assertEqual(self.rows()[0]['reason'], '10 Aufträge seit der letzten Auswertung abgeschlossen.')
        self.config.auswertung_auftraege = 11
        self.assertEqual(self.rows(), [])
        self.config.auswertung_auftraege = 10
        self.state.refresh()
        self.settle()
        self.assertEqual(self.calls, [1000])
        self.now[0] += 3599
        self.state.tick()
        self.settle()
        self.assertEqual(self.calls, [1000])
        self.now[0] += 1
        self.state.tick()
        self.settle()
        self.assertEqual(self.calls, [1000, 4600])
        self.now[0] += 7201
        self.assertEqual(self.rows(), [])

    def test_missing_repo_and_errors_preserve_or_clear(self):
        self.state.touch()
        self.settle()
        old = self.state.snapshot()['evaluation']
        self.state.evaluation_count = lambda: (True, None)
        self.now[0] += 3600
        self.state.tick()
        self.settle()
        self.assertEqual(self.state.snapshot()['evaluation'], old)
        self.state.evaluation_count = lambda: (_ for _ in ()).throw(server.lib.FabrikError('Fehler'))
        self.now[0] += 3600
        self.state.tick()
        self.settle()
        self.assertEqual(self.state.snapshot()['evaluation'], old)
        self.state.evaluation_count = lambda: (False, None)
        self.now[0] += 3600
        self.state.tick()
        self.settle()
        self.assertIsNone(self.state.snapshot()['evaluation'])

    def test_hanging_count_never_blocks_page(self):
        release = threading.Event()
        entered = threading.Event()
        def hanging():
            entered.set()
            release.wait(5)
            return True, 10
        self.state.evaluation_count = hanging
        try:
            self.state.touch()
            self.assertTrue(entered.wait(1))
            self.now[0] += 3600
            self.state.refresh()
            self.state.touch(wait=0.01)
            self.assertEqual(self.state.snapshot()['evaluation'], None)
            self.assertTrue(self.state.threads['auswertung'].is_alive())
        finally:
            release.set()
            self.settle()

    def test_click_uses_kit_folder_and_sentence(self):
        class Desktop:
            def __init__(self):
                self.urls = []
                self.copied = []
            def open(self, url):
                self.urls.append(url)
                return False
            def copy(self, text):
                self.copied.append(text)
                return True
        desktop = Desktop()
        self.state.desktop = desktop
        self.state.touch()
        self.settle()
        key = self.state.view()['groups'][0]['rows'][0]['id']
        message = self.state.follow(key)
        sentence = 'Werte die Datensammlung der Fabrik aus'
        self.assertIn(sentence, message)
        self.assertEqual(desktop.copied, [sentence])
        self.assertEqual(desktop.urls, [links.new_session_url(str(ROOT), sentence)])
        self.assertIn(sentence, links.follow('kit', {'kind': 'auswertung'}, None, desktop))
        self.assertEqual(len(desktop.urls), 1)


if __name__ == '__main__':
    unittest.main()
