#!/usr/bin/env python3
"""Lokaler HTTP-Dienst für das Lagebild."""
import sys
from pathlib import Path
sys.dont_write_bytecode = True
if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import argparse
import json
import secrets
import signal
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from lagebild import claude, github, links, model, projects, quota, settings
import fabrik_lib as lib
import sessions as records
import usage
import daten
import auswertung

CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
       "img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
HEADERS = {'Content-Security-Policy': CSP, 'X-Content-Type-Options': 'nosniff',
           'Referrer-Policy': 'no-referrer', 'Cache-Control': 'no-store', 'X-Frame-Options': 'DENY'}


def version():
    return (Path(__file__).resolve().parent.parent / 'VERSION').read_text(encoding='utf-8').strip()


class State:
    def __init__(self, config, clock=None, monotonic=None, projects_load=None,
                 sessions_collect=None, github_collect=None, records_load=None, exists=None,
                 cleanup=None, desktop=None, usage_load=None, evaluation_count=None):
        self.config = config
        self.clock = clock or time.time
        self.monotonic = monotonic or time.monotonic
        self.projects_load = projects_load or projects.load
        self.sessions_collect = sessions_collect or self._sessions
        self.source = github.Source(config.zeitlimit_s)
        self.github_collect = github_collect or self.source.fetch
        self.records_load = records_load or records.records
        self.usage_load = usage_load or quota.read
        self.evaluation_count = evaluation_count or self._evaluation_count
        self.exists = exists or claude.exists
        self.cleanup = cleanup or records.cleanup
        self.desktop = desktop or links.Desktop()
        self.secret = secrets.token_bytes(32)
        self.records, self.leads, self.kept, self.live, self.usage = [], {}, set(), {}, []
        self.was_open = {}  # je Projekt die offenen Aufträge der letzten Antwort
        self.lock = threading.RLock()
        self.sessions = {'at': None, 'data': [], 'error': None}
        self.github = {}
        self.evaluation = None
        self.project_names, self.project_error = [], None
        try:
            self.project_names = [entry['repo'] for entry in self.projects_load()]
        except Exception as exc:
            self.project_error = str(exc)[:240]
        self.attempts = {'sessions': None, 'github': None, 'auswertung': None}
        self.threads = {'sessions': None, 'github': None, 'auswertung': None}
        self.last_page = None
        self.started = self.monotonic()

    def _sessions(self):
        found = claude.sessions(self.config.zeitlimit_s)
        with self.lock:  # alle laufenden, auch die außerhalb der Projekte: keine davon zweimal öffnen
            self.live = {x['session']: {'name': x['name'], 'open': x['open']}
                         for x in found if x['session'] and x['running']}
        return claude.locate(found, self.projects_load(), self.records)

    def _read_records(self):
        """Zuordnungen und Leitstände. Ein Fehler hier darf die Abfrage der Sitzungen nie stören."""
        try:
            found, leads = self.records_load()
            ids = {x['sitzung'] for x in found} | {x['sitzung'] for x in leads.values()}
            kept = {x for x in ids if self.exists(x)}
        except Exception:
            return
        with self.lock:
            self.records, self.leads, self.kept = found, leads, kept

    def touch(self, wait=0):
        """A page asked. wait: seconds to give fresh data when the page was closed before."""
        with self.lock:
            now = self.monotonic()
            reopened = self.last_page is not None and now - self.last_page >= self.config.offen_s
            self.last_page = now
        self.tick()
        if reopened and wait:
            until = time.monotonic() + wait
            for thread in (self.threads['sessions'], self.threads['github']):
                if thread:
                    thread.join(max(0, until - time.monotonic()))

    def idle(self):
        with self.lock:
            last = self.last_page if self.last_page is not None else self.started
            return self.monotonic() - last > self.config.leerlauf_min * 60

    def refresh(self):
        with self.lock:
            self.attempts['sessions'] = self.attempts['github'] = None
        self.tick()

    def tick(self):
        with self.lock:
            if self.last_page is None or self.monotonic() - self.last_page >= self.config.offen_s:
                return
            now = self.clock()
            for kind, interval, target in (('sessions', self.config.sitzungen_s, self._get_sessions),
                                           ('github', self.config.github_s, self._get_github),
                                           ('auswertung', self.config.auswertung_s, self._get_evaluation)):
                previous = self.attempts[kind]
                thread = self.threads[kind]
                if (thread is None or not thread.is_alive()) and (previous is None or now - previous >= interval):
                    self.attempts[kind] = now
                    thread = threading.Thread(target=target, daemon=True)
                    self.threads[kind] = thread
                    thread.start()

    def _get_sessions(self):
        try:
            self._read_records()
            try:
                found = self.usage_load(usage.log_path())
                current_usage = quota.halts(found, self.clock())
            except Exception:
                current_usage = []
            with self.lock:
                self.usage = current_usage
            data = self.sessions_collect()
            with self.lock:
                self.sessions = {'at': self.clock(), 'data': data, 'error': None}
        except Exception as exc:
            with self.lock:
                self.sessions['error'] = str(exc)[:240] or 'Sitzungen nicht lesbar.'

    @staticmethod
    def _evaluation_count():
        configured = bool(daten.load_settings())
        return configured, auswertung.closed_jobs_since_last_evaluation() if configured else None

    def _get_evaluation(self):
        try:
            configured, count = self.evaluation_count()
            with self.lock:
                if not configured:
                    self.evaluation = None
                elif count is not None:
                    self.evaluation = {'at': self.clock(), 'count': count}
        except Exception:
            pass

    def _tidy(self, repo, data, asked):
        """Geschlossen ist, was in zwei Antworten nacheinander fehlt: Beim Blättern kann eine etwas übersehen."""
        try:
            now_open = {x['number'] for x in data['issues']}
            before, self.was_open[repo] = self.was_open.get(repo), now_open
            if before is not None:  # Spielraum: Ein eben angelegter Auftrag fehlt vielleicht noch.
                self.cleanup(repo, now_open | before, asked - 60)
        except Exception:
            pass

    def _get_github(self):
        try:
            entries = self.projects_load()
            names = [entry['repo'] for entry in entries]
            with self.lock:
                self.project_names, self.project_error = names, None
                self.github = {repo: self.github.get(repo, {'at': None, 'data': None, 'error': None})
                               for repo in names}
            for repo in names:
                try:
                    asked = self.clock()
                    data = self.github_collect(repo)
                    self._tidy(repo, data, asked)
                    with self.lock:
                        if repo in self.github:
                            self.github[repo] = {'at': self.clock(), 'data': data, 'error': None}
                except Exception as exc:
                    with self.lock:
                        if repo in self.github:
                            self.github[repo]['error'] = str(exc)[:240] or 'GitHub nicht lesbar.'
        except Exception as exc:
            with self.lock:
                self.project_error = str(exc)[:240] or 'Projektliste nicht lesbar.'

    def snapshot(self):
        with self.lock:
            return {'projects': list(self.project_names), 'projects_error': self.project_error,
                    'sessions': {'at': self.sessions['at'], 'data': list(self.sessions['data']),
                                 'error': self.sessions['error']},
                    'github': {key: dict(value) for key, value in self.github.items()},
                    'records': list(self.records), 'leads': dict(self.leads), 'kept': set(self.kept),
                    'live': dict(self.live), 'usage': list(self.usage),
                    'evaluation': dict(self.evaluation) if self.evaluation else None}

    def _build(self):
        """Anzeige für die Seite und getrennt davon die Ziele je Kennung. Ziele verlassen den Server nie."""
        result = model.build(self.snapshot(), self.config, self.clock())
        result['abfrage_s'] = self.config.abfrage_s
        targets = {}
        for group in result['groups']:
            for row in group['rows']:
                repo, target = row.pop('repo', None), row.pop('target', None)
                if repo and target:
                    row['id'] = links.identifier(self.secret, repo, target)
                    targets[row['id']] = (repo, target)
        return result, targets

    def view(self):
        return self._build()[0]

    def follow(self, key):
        """Meldung zum Klick, oder None, wenn die Zeile nicht mehr aktuell ist."""
        found = self._build()[1].get(key)
        if not found:
            return None
        repo, target = found
        folder = (str(Path(__file__).resolve().parent.parent.parent) if target.get('kind') == 'auswertung'
                  else next((x.get('ordner') for x in self.projects_load() if x['repo'] == repo), None))
        return links.follow(repo, target, folder, self.desktop)


class Handler(BaseHTTPRequestHandler):
    timeout = 10  # ein zu kurzer Rumpf darf keinen Thread für immer halten

    def log_message(self, format, *args):
        pass

    def _send(self, status, body=b'', content_type='text/plain; charset=utf-8'):
        self.send_response(status)
        for name, value in HEADERS.items():
            self.send_header(name, value)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, value):
        self._send(200, json.dumps(value, ensure_ascii=False).encode('utf-8'), 'application/json; charset=utf-8')

    def _allowed(self):
        port = self.server.server_port
        hosts = {'127.0.0.1:%d' % port, 'localhost:%d' % port}
        host = self.headers.get('Host')
        origin = self.headers.get('Origin')
        site = self.headers.get('Sec-Fetch-Site')
        if host not in hosts or (origin is not None and origin not in {'http://' + h for h in hosts}):
            return False
        # Fremde Seiten dürfen höchstens die Seite selbst ansteuern, nie etwas einbinden.
        navigation = (self.path == '/' and self.headers.get('Sec-Fetch-Mode') == 'navigate'
                      and self.headers.get('Sec-Fetch-Dest') == 'document')
        if site in ('cross-site', 'same-site') and not navigation:
            return False
        if self.command == 'POST' and origin is None and site != 'same-origin':
            return False
        return True

    def do_GET(self):
        if not self._allowed():
            self._send(403)
            return
        if self.path == '/api/ping':
            self._json({'dienst': 'fabrik-lagebild', 'version': version()})
        elif self.path == '/api/lage':
            self.server.state.touch(wait=3)
            self._json(self.server.state.view())
        elif self.path in ('/', '/app.css', '/app.js'):
            name = {'/': 'page.html', '/app.css': 'page.css', '/app.js': 'page.js'}[self.path]
            content_type = {'/': 'text/html', '/app.css': 'text/css', '/app.js': 'text/javascript'}[self.path]
            body = (Path(__file__).resolve().parent / name).read_bytes()
            self._send(200, body, content_type + '; charset=utf-8')
        else:
            self._send(404)

    def _clicked(self):
        """Die Kennung aus genau {"id": "…"}, sonst None."""
        try:
            length = int(self.headers.get('Content-Length', ''))
            if not 0 < length <= 200:
                return None
            data = json.loads(self.rfile.read(length).decode('utf-8'))
        except (ValueError, OSError):
            return None
        if not isinstance(data, dict) or set(data) != {'id'} or not isinstance(data['id'], str):
            return None
        return data['id']

    def do_POST(self):
        if not self._allowed():
            self._send(403)
        elif self.path == '/api/oeffnen':
            key = self._clicked()
            if key is None:
                self._send(400)
                return
            self.server.state.touch()
            try:
                message = self.server.state.follow(key)
            except Exception:
                message = 'Öffnen ist fehlgeschlagen. Der Name der Sitzung steht in der Zeile.'
            if message is None:
                self._send(404)
            else:
                self._json({'message': message})
        elif self.path == '/api/aktualisieren':
            self.server.state.touch()
            self.server.state.refresh()
            self._json({})
        else:
            self._send(404)


def make_server(port, state):
    http = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    http.state = state
    return http


def main(argv=None):
    parser = argparse.ArgumentParser(description='Lokaler Lagebild-Dienst')
    parser.add_argument('--port', type=int)
    args = parser.parse_args(argv)
    config = settings.load()
    port = args.port if args.port is not None else config.port
    state = State(config)
    try:
        http = make_server(port, state)
    except OSError as exc:
        print('Lagebild: Port nicht frei: ' + str(exc), file=sys.stderr)
        return 1
    stopped = threading.Event()

    def stop(*_):
        stopped.set()
        threading.Thread(target=http.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)

    def pulse():
        while not stopped.wait(1):
            if state.idle():
                stop()
                return
            state.tick()

    threading.Thread(target=pulse, daemon=True).start()
    try:
        http.serve_forever()
    except KeyboardInterrupt:
        stop()
    finally:
        stopped.set()
        http.server_close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
