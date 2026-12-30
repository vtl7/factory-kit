"""Tests für den lokalen Lagebild-Dienst."""
import argparse
import http.client
import json
import os
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'kit'))
from lagebild import cli, server, settings

TEST_HOME = tempfile.TemporaryDirectory(prefix='lagebild-test-')
ENV_PATCH = mock.patch.dict(os.environ, {
    'FABRIK_LAGEBILD_FILE': str(Path(TEST_HOME.name) / 'lagebild.yml'),
    'FABRIK_DATEN_FILE': str(Path(TEST_HOME.name) / 'daten.yml'),
    'FABRIK_PROJECTS_FILE': str(Path(TEST_HOME.name) / 'projekte.json'),
    'FABRIK_USAGE_LOG': str(Path(TEST_HOME.name) / 'usage.jsonl'),  # nie die echten Zuordnungen
    'CLAUDE_CONFIG_DIR': str(Path(TEST_HOME.name) / 'claude'),
})


def setUpModule():
    ENV_PATCH.start()


def tearDownModule():
    ENV_PATCH.stop()
    TEST_HOME.cleanup()


class StateTests(unittest.TestCase):
    def setUp(self):
        self.clock = [1000.0, 100.0]
        self.calls = []
        self.config = SimpleNamespace(**settings.DEFAULTS)
        self.config.sitzungen_s = 10
        self.config.github_s = 60
        self.state = server.State(self.config, clock=lambda: self.clock[0],
                                  monotonic=lambda: self.clock[1],
                                  projects_load=lambda: [{'repo': 'o/beispiel-shop'}],
                                  sessions_collect=self.sessions, github_collect=self.github)

    def sessions(self):
        self.calls.append('sessions')
        return [{'repo': 'o/beispiel-shop', 'issue': 3, 'name': 'Test', 'state': 'arbeitet'}]

    def github(self, repo):
        self.calls.append(repo)
        return {'issues': [], 'pulls': []}

    def settle(self):
        for thread in list(self.state.threads.values()):
            if thread:
                thread.join(2)

    def test_tick_requires_page_and_obeys_intervals(self):
        self.state.tick()
        self.assertEqual(self.calls, [])
        self.state.touch()
        self.state.tick()
        self.settle()
        self.assertEqual(len(self.calls), 2)
        self.state.tick()
        self.settle()
        self.assertEqual(len(self.calls), 2)
        self.clock[0] += 11
        self.state.tick()
        self.settle()
        self.assertEqual(self.calls.count('sessions'), 2)
        self.assertEqual(self.calls.count('o/beispiel-shop'), 1)
        self.clock[0] += 61
        self.state.tick()
        self.settle()
        self.assertEqual(self.calls.count('o/beispiel-shop'), 2)

    def test_refresh_and_error_keep_success(self):
        self.state.touch()
        self.state.tick()
        self.settle()
        at = self.state.sessions['at']
        def broken():
            raise RuntimeError('Testfehler')
        self.state.sessions_collect = broken
        self.state.refresh()
        self.state.tick()
        self.settle()
        self.assertEqual(self.state.sessions['at'], at)
        self.assertEqual(len(self.state.sessions['data']), 1)
        self.assertIn('Testfehler', self.state.sessions['error'])

    def test_wall_clock_jump_and_idle(self):
        self.state.touch()
        self.state.tick()
        self.settle()
        self.clock[0] += 120
        self.state.tick()
        self.settle()
        self.assertEqual(self.calls.count('sessions'), 2)
        self.clock[1] += self.config.leerlauf_min * 60 + 1
        self.assertTrue(self.state.idle())


    def test_reopened_page_waits_for_fresh_data(self):
        self.state.touch()
        self.settle()
        self.clock[0] += 600
        self.clock[1] += 600
        self.state.touch(wait=2)
        self.assertEqual(self.state.sessions['at'], self.clock[0])

    def test_broken_project_list_is_not_mistaken_for_no_project(self):
        def broken():
            raise server.lib.FabrikError('Projektliste ist beschädigt.')
        state = server.State(self.config, projects_load=broken, sessions_collect=lambda: [],
                             github_collect=lambda repo: {})
        view = state.view()
        self.assertIn('nicht alles lesbar', view['headline'].lower())
        self.assertIn('projekte.json', view['notes'][0])


class HttpTests(unittest.TestCase):
    def setUp(self):
        config = SimpleNamespace(**settings.DEFAULTS)
        self.state = server.State(config, projects_load=lambda: [], sessions_collect=lambda: [],
                                  github_collect=lambda repo: {})
        self.http = server.make_server(0, self.state)
        self.thread = server.threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)

    def request(self, method, path, headers=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.http.server_port, timeout=2)
        conn.request(method, path, headers=headers or {})
        response = conn.getresponse()
        result = response.status, dict(response.getheaders()), response.read()
        conn.close()
        return result

    def test_headers_routes_and_first_request(self):
        status, headers, body = self.request('GET', '/api/ping')
        self.assertEqual(status, 200)
        self.assertIsNone(self.state.last_page)
        self.assertEqual(json.loads(body)['dienst'], 'fabrik-lagebild')
        self.assertEqual(headers['Cache-Control'], 'no-store')
        self.assertIn("default-src 'none'", headers['Content-Security-Policy'])
        self.assertEqual(headers['X-Frame-Options'], 'DENY')
        status, _, body = self.request('GET', '/api/lage')
        self.assertEqual(status, 200)
        self.assertIsNotNone(self.state.last_page)
        self.assertIn('abfrage_s', json.loads(body))
        self.assertEqual(self.request('GET', '/missing')[0], 404)

    def test_request_guards(self):
        port = self.http.server_port
        self.assertEqual(self.request('GET', '/api/ping', {'Host': 'example.com'})[0], 403)
        self.assertEqual(self.request('GET', '/api/lage', {'Origin': 'http://example.com'})[0], 403)
        self.assertEqual(self.request('GET', '/api/lage', {'Sec-Fetch-Site': 'same-site'})[0], 403)
        for path in ('/', '/app.js', '/app.css'):
            self.assertEqual(self.request('GET', path, {'Sec-Fetch-Site': 'cross-site'})[0], 403, path)
            self.assertEqual(self.request('GET', path)[0], 200, path)
        self.assertIsNone(self.state.last_page)  # die Dateien allein sind keine offene Seite
        navigation = {'Sec-Fetch-Site': 'cross-site', 'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Dest': 'document'}
        self.assertEqual(self.request('GET', '/', navigation)[0], 200)
        self.assertEqual(self.request('GET', '/app.js', navigation)[0], 403)
        self.assertEqual(self.request('POST', '/api/aktualisieren')[0], 403)
        origin = 'http://127.0.0.1:%d' % port
        self.assertEqual(self.request('POST', '/api/aktualisieren', {'Origin': origin})[0], 200)
        self.assertEqual(self.request('POST', '/api/aktualisieren', {'Sec-Fetch-Site': 'same-origin'})[0], 200)


class CliTests(unittest.TestCase):
    def test_existing_and_foreign_server(self):
        args = argparse.Namespace(port=None, nicht_oeffnen=True, vordergrund=False)
        with mock.patch.object(cli.settings, 'load', return_value=SimpleNamespace(port=8737, leerlauf_min=30)), \
             mock.patch.object(cli.projects, 'import_data_repo', return_value=None), \
             mock.patch.object(cli, 'ping', return_value={'dienst': 'fabrik-lagebild', 'version': cli.version()}), \
             mock.patch.object(cli.webbrowser, 'open') as browser:
            self.assertEqual(cli.execute(args), 0)
            browser.assert_not_called()
        with mock.patch.object(cli.settings, 'load', return_value=SimpleNamespace(port=8737, leerlauf_min=30)), \
             mock.patch.object(cli.projects, 'import_data_repo', return_value=None), \
             mock.patch.object(cli, 'ping', return_value={'dienst': 'fremd'}):
            with self.assertRaises(cli.lib.FabrikError):
                cli.execute(args)

    def test_ping_ignores_proxies(self):
        handlers = [h for h in cli.OPENER.handlers if isinstance(h, cli.urllib.request.ProxyHandler)]
        self.assertEqual([h.proxies for h in handlers if h.proxies], [])

    def test_service_without_http_is_foreign(self):
        with mock.patch.object(cli.OPENER, 'open', side_effect=cli.http.client.BadStatusLine('SSH-2.0')):
            self.assertEqual(cli.ping(8737), {'dienst': 'fremd'})

    def test_launch_environment(self):
        args = argparse.Namespace(port=None, nicht_oeffnen=True, vordergrund=False)
        config = SimpleNamespace(port=8737, leerlauf_min=30)
        with mock.patch.object(cli.settings, 'load', return_value=config), \
             mock.patch.object(cli.projects, 'import_data_repo', return_value=None), \
             mock.patch.object(cli, 'ping', side_effect=[None, {'dienst': 'fabrik-lagebild'}]), \
             mock.patch.object(cli.subprocess, 'Popen') as popen, \
             mock.patch.object(cli.Path, 'home', return_value=Path(TEST_HOME.name)), \
             mock.patch.dict(os.environ, {'GH_REPO': 'o/r', 'CLAUDE_TEST': 'x',
                                          'CLAUDE_CONFIG_DIR': '/tmp/example', 'ANTHROPIC_TEST': 'x'}):
            self.assertEqual(cli.execute(args), 0)
            self.assertTrue(popen.call_args.kwargs['start_new_session'])
            env = popen.call_args.kwargs['env']
            self.assertNotIn('GH_REPO', env)
            self.assertNotIn('CLAUDE_TEST', env)
            self.assertNotIn('ANTHROPIC_TEST', env)
            self.assertIn('CLAUDE_CONFIG_DIR', env)

    def test_assets_and_help(self):
        page = (ROOT / 'kit/lagebild/page.html').read_text()
        script = (ROOT / 'kit/lagebild/page.js').read_text()
        self.assertNotIn('innerHTML', script)
        self.assertNotIn('https://', page)
        result = __import__('subprocess').run([sys.executable, str(ROOT / 'bin/fabrik'), 'lagebild', '--help'],
                                              capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('--nicht-oeffnen', result.stdout)


class MainTests(unittest.TestCase):
    def test_server_ends_by_itself_without_a_page(self):
        config = SimpleNamespace(**settings.DEFAULTS)
        config.leerlauf_min = 0.001
        done = []
        with mock.patch.object(server.settings, 'load', return_value=config), \
             mock.patch.object(server.signal, 'signal'):
            thread = server.threading.Thread(target=lambda: done.append(server.main(['--port', '0'])), daemon=True)
            thread.start()
            thread.join(8)
        self.assertEqual(done, [0])

    def test_taken_port_ends_with_one(self):
        taken = socket.socket()
        self.addCleanup(taken.close)
        taken.bind(('127.0.0.1', 0))
        taken.listen()
        with mock.patch.object(server.sys, 'stderr'):
            self.assertEqual(server.main(['--port', str(taken.getsockname()[1])]), 1)
