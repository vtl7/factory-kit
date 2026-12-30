"""Tests für „hinführen“: Nachsehen, Klickziele und der Klick beim Server. Nichts wird wirklich geöffnet."""
import http.client
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from helpers import ROOT, lib
sys.path.insert(0, str(ROOT / 'kit'))
from lagebild import claude, links, model, server, settings

REPO = 'o/beispiel-shop'
BUILD_ID = '11111111-1111-1111-1111-111111111111'
LEAD_ID = '22222222-2222-2222-2222-222222222222'
CONFIG = SimpleNamespace(**settings.DEFAULTS)
NOW = 100000


def issue(labels, number=4, updated=NOW - 10):
    return {'number': number, 'title': 'Auftrag', 'url': 'https://example.com/x', 'labels': labels,
            'updated': updated}


def session(state='arbeitet', sid=BUILD_ID, number=4, **extra):
    return {'repo': REPO, 'issue': number, 'state': state, 'name': 'Bau', 'session': sid, **extra}


def record(sid=BUILD_ID, **extra):
    return {'agent': 'claude-code', 'sitzung': sid, 'projekt': REPO, 'auftrag': 4, 'zeit': NOW - 10, **extra}


def snapshot(issues, sessions=(), records=(), lead=None, kept=(), pulls=(), at=NOW, live=None):
    return {'projects': [REPO], 'sessions': {'at': at, 'data': list(sessions), 'error': None},
            'github': {REPO: {'at': NOW, 'data': {'issues': issues, 'pulls': list(pulls)}, 'error': None}},
            'records': list(records), 'kept': set(kept),
            'leads': {REPO: {'sitzung': lead}} if lead else {}, 'live': live or {}}


def rows(snap):
    return {group['key']: group['rows'] for group in model.build(snap, CONFIG, NOW)['groups']}


def only(snap, key):
    found = rows(snap)
    assert list(found) == [key], found
    return found[key][0]


class LookTest(unittest.TestCase):
    def test_resting_gone_and_quiet_sessions_need_a_look(self):
        work = issue(['In Arbeit'])
        row = only(snapshot([work], [session('ruht')]), 'nachsehen')
        self.assertEqual(row['reason'], 'Sitzung ruht')
        self.assertNotIn('Sitzung ruht', row['details'])
        row = only(snapshot([work], records=[record()]), 'nachsehen')
        self.assertEqual(row['reason'], 'Sitzung ist nicht mehr offen')
        only(snapshot([work], [session()]), 'laeuft')
        old = issue(['In Arbeit'], updated=NOW - 7200)
        row = only(snapshot([old], [session()]), 'nachsehen')
        self.assertEqual(row['reason'], 'seit 2 Stunden ohne Bewegung')
        only(snapshot([old], [session()], [record()]), 'laeuft')  # ein Kit-Aufruf ist Bewegung

    def test_never_known_here(self):
        row = only(snapshot([issue(['In Arbeit'])]), 'laeuft')
        self.assertIn('nicht auf diesem Rechner', row['details'])
        row = only(snapshot([issue(['In Arbeit'], updated=NOW - 8000)]), 'nachsehen')
        self.assertIn('nicht auf diesem Rechner', row['reason'])

    def test_no_look_without_fresh_sessions_and_not_counted(self):
        only(snapshot([issue(['In Arbeit'], updated=1)], at=1), 'laeuft')
        result = model.build(snapshot([issue(['In Arbeit'])], [session('ruht')]), CONFIG, NOW)
        self.assertEqual((result['count'], result['headline']), (0, 'Gerade braucht dich nichts'))

    def test_only_orders_in_work(self):
        only(snapshot([issue(['Stapel'])], [session()]), 'laeuft')
        self.assertEqual(rows(snapshot([issue(['Stapel'])], [session('ruht')])), {})


class WorkerTest(unittest.TestCase):
    def test_doer_model_and_part(self):
        row = only(snapshot([issue(['In Arbeit'])], [session()],
                            [record(ausfuehrend='codex', modell='gpt-test', scheibe='2/3')]), 'laeuft')
        self.assertEqual((row['worker'], row['details'][0]), ('Codex · gpt-test', 'Teil 2 von 3'))
        row = only(snapshot([issue(['In Arbeit'])], [session()], [record(ausfuehrend='claude')]), 'laeuft')
        self.assertEqual(row['worker'], 'Claude · Modell unbekannt')
        self.assertIsNone(only(snapshot([issue(['In Arbeit'])], [session()]), 'laeuft')['worker'])


class TargetTest(unittest.TestCase):
    def target(self, snap, key):
        return rows(snap)[key][0]['target']

    def test_waiting_session_wins(self):
        snap = snapshot([issue(['Wartet auf dich'])], [session('wartet_antwort')], lead=LEAD_ID, kept=[LEAD_ID])
        self.assertEqual(self.target(snap, 'gebraucht'), {'kind': 'session', 'session': BUILD_ID, 'name': 'Bau'})

    def test_leitstand_even_if_the_build_session_is_open(self):
        for label, word in (('Vorfall', 'vorfall'), ('Festgefahren', 'festgefahren'), ('Wartet auf dich', 'wartet')):
            snap = snapshot([issue([label])], [session('ruht')], lead=LEAD_ID, kept=[LEAD_ID])
            target = self.target(snap, 'gebraucht')
            self.assertEqual((target['kind'], target['session'], target['sentence'], target['number']),
                             ('leitstand', LEAD_ID, word, 4))

    def test_new_session_without_a_usable_leitstand(self):
        for lead in (None, LEAD_ID):
            snap = snapshot([issue(['Wartet auf dich'])], lead=lead)
            self.assertEqual(self.target(snap, 'gebraucht')['kind'], 'neu')

    def test_running_goes_to_the_build_session_else_github(self):
        work = issue(['In Arbeit'])
        lead = session('wartet_antwort', LEAD_ID, None)
        self.assertEqual(self.target(snapshot([work], [session()], [record()]), 'laeuft')['session'], BUILD_ID)
        gone = snapshot([work], records=[record()], kept=[BUILD_ID])
        self.assertEqual(self.target(gone, 'nachsehen'), {'kind': 'session', 'session': BUILD_ID, 'name': ''})
        pull = {'number': 8, 'issue': 4, 'url': 'https://example.com/p', 'open': True, 'merged': False,
                'head_sha': 'a', 'labels': [], 'updated': 1, 'verdicts': [], 'rounds': 0}
        away = snapshot([work], [lead], [record()], pulls=[pull])
        self.assertEqual(rows(away)['nachsehen'][0]['target'], {'kind': 'github', 'number': 4, 'pr': 8})

    def test_running_terminal_session_is_never_opened(self):
        snap = snapshot([issue(['In Arbeit'])], [session(open=False)])
        self.assertEqual(self.target(snap, 'laeuft')['kind'], 'nur_name')


class NeverOpenARunningTerminalSessionTest(unittest.TestCase):
    """Auch nicht auf den Umwegen: Die Sitzung läuft, steht aber nicht beim Auftrag oder Projekt."""

    LIVE = {BUILD_ID: {'name': 'Bau', 'open': False}, LEAD_ID: {'name': 'Leit', 'open': False}}

    def test_session_moved_to_another_order(self):
        snap = snapshot([issue(['In Arbeit'])], records=[record()], kept=[BUILD_ID], live=self.LIVE)
        row = rows(snap)['nachsehen'][0]
        self.assertEqual((row['target']['kind'], row['target']['name']), ('nur_name', 'Bau'))
        self.assertEqual(row['reason'], 'Sitzung ist gerade bei etwas anderem')

    def test_leitstand_outside_the_located_sessions(self):
        snap = snapshot([issue(['Wartet auf dich'])], lead=LEAD_ID, kept=[LEAD_ID], live=self.LIVE)
        self.assertEqual(rows(snap)['gebraucht'][0]['target']['kind'], 'nur_name')

    def test_stale_sessions_resume_nothing(self):
        work = snapshot([issue(['In Arbeit'])], records=[record()], kept=[BUILD_ID], at=1)
        self.assertEqual(rows(work)['laeuft'][0]['target']['kind'], 'github')
        for seen, kind in ((True, 'github'), (False, 'nur_name')):  # zuletzt in der App oder im Terminal
            work['live'] = {BUILD_ID: {'name': 'Bau', 'open': seen}}
            self.assertEqual(rows(work)['laeuft'][0]['target']['kind'], kind)
        need = snapshot([issue(['Wartet auf dich'])], lead=LEAD_ID, kept=[LEAD_ID], at=1)
        self.assertEqual(rows(need)['gebraucht'][0]['target']['kind'], 'unklar')
        desktop = Desktop()
        message = links.follow(REPO, rows(need)['gebraucht'][0]['target'], None, desktop)
        self.assertEqual((desktop.opened, len(desktop.copied)), ([], 1))
        self.assertIn('Leitstand', message)


class AdapterTest(unittest.TestCase):
    def test_openable_only_without_terminal(self):
        entries = [{'cwd': '/tmp/a', 'status': 'idle', 'pid': 1, 'kind': 'interactive'},
                   {'cwd': '/tmp/b', 'status': 'idle', 'pid': 2, 'kind': 'interactive'},
                   {'cwd': '/tmp/c', 'status': 'idle', 'pid': 3, 'kind': 'background'},
                   {'cwd': '/tmp/d', 'state': 'done', 'kind': 'background'},
                   {'cwd': '/tmp/e', 'status': 'idle', 'pid': 4}]
        ttys = {'1': (0, '??\n', ''), '2': (0, 'ttys003\n', ''), '4': (1, '', '')}

        def run(args, **_):
            return ttys[args[-1]] if args[0] == 'ps' else (0, json.dumps(entries), '')

        with mock.patch.object(lib, 'run', run):
            self.assertEqual([x['open'] for x in claude.sessions(2)], [True, False, False, True, False])

    def test_assignment_wins_over_branch(self):
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(claude.projects, 'repo_of_folder', return_value=REPO), \
                mock.patch.object(lib, 'run', return_value=(0, 'fabrik/7-x\n', '')):
            sessions = [{'folder': folder, 'session': BUILD_ID}, {'folder': folder, 'session': LEAD_ID}]
            found = claude.locate(sessions, [{'repo': REPO}],
                                  [record(auftrag=3, zeit=1), record(auftrag=9, zeit=2)])
        self.assertEqual([x['issue'] for x in found], [9, 7])

    def test_exists(self):
        with tempfile.TemporaryDirectory() as base, mock.patch.dict(os.environ, CLAUDE_CONFIG_DIR=base):
            self.assertFalse(claude.exists(BUILD_ID))
            (Path(base) / 'projects' / 'p').mkdir(parents=True)
            (Path(base) / 'projects' / 'p' / (BUILD_ID + '.jsonl')).write_text('x')
            self.assertTrue(claude.exists(BUILD_ID))
            self.assertFalse(claude.exists('../' + BUILD_ID))
            self.assertFalse(claude.exists('*'))


class Desktop:
    def __init__(self, ok=True):
        self.opened, self.copied, self.ok = [], [], ok

    def open(self, url):
        self.opened.append(url)
        return self.ok

    def copy(self, text):
        self.copied.append(text)
        return self.ok


class FollowTest(unittest.TestCase):
    def follow(self, target, folder=None, ok=True, repo=REPO):
        desktop = Desktop(ok)
        return links.follow(repo, target, folder, desktop), desktop

    def test_session_and_leitstand(self):
        message, desktop = self.follow({'kind': 'session', 'session': BUILD_ID, 'name': 'Bau'})
        self.assertEqual((desktop.opened, desktop.copied), (['claude://resume?session=' + BUILD_ID], []))
        message, desktop = self.follow({'kind': 'leitstand', 'session': LEAD_ID, 'sentence': 'abnahme',
                                        'number': 4})
        self.assertEqual(desktop.copied, ['Auftrag #4 wartet auf meine Abnahme'])
        self.assertIn('Zwischenablage', message)

    def test_new_session_in_the_project_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            target = {'kind': 'neu', 'sentence': 'wartet', 'number': 4, 'pr': None}
            message, desktop = self.follow(target, folder)
            self.assertEqual(len(desktop.opened), 1)
            self.assertTrue(desktop.opened[0].startswith('claude://code/new?folder=%2F'))
            self.assertIn('&q=Auftrag%20%234%20', desktop.opened[0])
        message, desktop = self.follow(target, None)
        self.assertEqual(desktop.opened, ['https://github.com/o/beispiel-shop/issues/4'])
        self.assertEqual(len(desktop.copied), 1)

    def test_nothing_unchecked_is_opened(self):
        for target in ({'kind': 'session', 'session': 'x&q=1'}, {'kind': 'session', 'session': None},
                       {'kind': 'github', 'number': '4', 'pr': None}, {'kind': 'fremd', 'url': 'https://example.com'},
                       {'kind': 'nur_name', 'session': BUILD_ID, 'name': 'Bau'}):
            self.assertEqual(self.follow(target)[1].opened, [], target)
        self.assertEqual(self.follow({'kind': 'github', 'number': 4, 'pr': None}, repo='../x')[1].opened, [])
        self.assertEqual(self.follow({'kind': 'github', 'number': 4, 'pr': 8}, repo='example.com/o/r')[1].opened,
                         ['https://example.com/o/r/pull/8'])

    def test_failures_name_the_session(self):
        message, _ = self.follow({'kind': 'session', 'session': BUILD_ID, 'name': 'Bau'}, ok=False)
        self.assertIn('Bau', message)

    def test_runner_uses_argument_lists(self):
        with mock.patch.object(links.subprocess, 'run') as run:
            run.return_value.returncode = 0
            links.Desktop().open('claude://resume?session=' + BUILD_ID)
        self.assertIsInstance(run.call_args.args[0], list)
        self.assertNotIn('shell', run.call_args.kwargs)


class ClickTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patch = mock.patch.dict(os.environ, FABRIK_DATEN_FILE=str(Path(self.tmp.name) / 'daten.yml'))
        patch.start()
        self.addCleanup(patch.stop)
        self.desktop, self.cleaned = Desktop(), []
        self.state = server.State(
            SimpleNamespace(**settings.DEFAULTS),
            projects_load=lambda: [{'repo': REPO, 'ordner': self.tmp.name}],
            sessions_collect=lambda: [session()], records_load=lambda: ([record()], {}),
            exists=lambda sid: True, cleanup=lambda *args: self.cleaned.append(args),
            github_collect=lambda repo: {'issues': [issue(['In Arbeit'])], 'pulls': []},
            desktop=self.desktop, clock=lambda: NOW)
        self.http = server.make_server(0, self.state)
        thread = server.threading.Thread(target=self.http.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        self.state.touch()
        for worker in list(self.state.threads.values()):
            worker.join(2)

    def post(self, body, headers=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.http.server_port, timeout=2)
        if headers is None:
            headers = {'Origin': 'http://127.0.0.1:%d' % self.http.server_port}
        conn.request('POST', '/api/oeffnen', body=body, headers=headers)
        response = conn.getresponse()
        result = response.status, response.read()
        conn.close()
        return result

    def row(self):
        return self.state.view()['groups'][0]['rows'][0]

    def test_page_gets_only_an_id(self):
        text = json.dumps(self.state.view())
        for secret in (BUILD_ID, self.tmp.name, 'claude://', 'target'):
            self.assertNotIn(secret, text)
        self.assertEqual(self.row()['goes'], 'Sitzung')
        self.assertEqual(self.row()['id'], self.row()['id'])

    def test_click_opens_the_session(self):
        status, body = self.post(json.dumps({'id': self.row()['id']}))
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['message'], 'Sitzung geöffnet.')
        self.assertEqual(self.desktop.opened, ['claude://resume?session=' + BUILD_ID])

    def test_foreign_and_malformed_requests_open_nothing(self):
        key = self.row()['id']
        body = json.dumps({'id': key})
        origin = 'http://127.0.0.1:%d' % self.http.server_port
        for headers in ({}, {'Origin': 'http://example.com'}, {'Sec-Fetch-Site': 'cross-site', 'Origin': origin},
                        {'Sec-Fetch-Site': 'same-site'}, {'Host': 'example.com', 'Origin': origin}):
            self.assertEqual(self.post(body, headers)[0], 403, headers)
        for bad in ('', 'x', '[]', json.dumps({'id': key, 'url': 'https://example.com'}),
                    json.dumps({'url': 'https://example.com'}), json.dumps({'id': 1}),
                    json.dumps({'id': 'x' * 300})):
            self.assertEqual(self.post(bad)[0], 400, bad)
        self.assertEqual(self.post(json.dumps({'id': '0' * 16}))[0], 404)
        self.assertEqual(self.desktop.opened, [])

    def test_an_order_must_be_missing_twice_before_it_is_cleaned(self):
        self.assertEqual(self.cleaned, [])  # eine Antwort allein reicht nicht: Seiten können verrutschen
        for found in ({'issues': [], 'pulls': []}, {'issues': [], 'pulls': []}):
            self.state.github_collect = lambda repo, found=found: found
            self.state.refresh()
            for worker in list(self.state.threads.values()):
                worker.join(2)
        self.assertEqual(self.cleaned, [(REPO, {4}, NOW - 60), (REPO, set(), NOW - 60)])

    def test_a_short_body_does_not_hang_for_ever(self):
        self.assertEqual(server.Handler.timeout, 10)

    def test_only_running_sessions_count_as_live(self):
        found = [{'session': BUILD_ID, 'name': 'A', 'open': True, 'running': False},
                 {'session': LEAD_ID, 'name': 'B', 'open': False, 'running': True}]
        with mock.patch.object(server.claude, 'sessions', return_value=found), \
                mock.patch.object(server.claude, 'locate', return_value=[]):
            self.state._sessions()
        self.assertEqual(list(self.state.live), [LEAD_ID])

    def test_broken_records_do_not_break_sessions(self):
        def broken():
            raise RuntimeError('kaputt')
        self.state.records_load = broken
        self.state.refresh()
        for worker in list(self.state.threads.values()):
            worker.join(2)
        self.assertIsNone(self.state.sessions['error'])


if __name__ == '__main__':
    unittest.main()
