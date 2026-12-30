#!/usr/bin/env python3
"""Lokaler HTTP-Dienst für das Lagebild."""
import sys
from pathlib import Path
sys.dont_write_bytecode = True
if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import argparse
import json
import signal
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from lagebild import claude, github, model, projects, settings
import fabrik_lib as lib

CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
       "img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
HEADERS = {'Content-Security-Policy': CSP, 'X-Content-Type-Options': 'nosniff',
           'Referrer-Policy': 'no-referrer', 'Cache-Control': 'no-store', 'X-Frame-Options': 'DENY'}


def version():
    return (Path(__file__).resolve().parent.parent / 'VERSION').read_text(encoding='utf-8').strip()


class State:
    def __init__(self, config, clock=None, monotonic=None, projects_load=None,
                 sessions_collect=None, github_collect=None):
        self.config = config
        self.clock = clock or time.time
        self.monotonic = monotonic or time.monotonic
        self.projects_load = projects_load or projects.load
        self.sessions_collect = sessions_collect or self._sessions
        self.source = github.Source(config.zeitlimit_s)
        self.github_collect = github_collect or self.source.fetch
        self.lock = threading.RLock()
        self.sessions = {'at': None, 'data': [], 'error': None}
        self.github = {}
        self.project_names, self.project_error = [], None
        try:
            self.project_names = [entry['repo'] for entry in self.projects_load()]
        except Exception as exc:
            self.project_error = str(exc)[:240]
        self.attempts = {'sessions': None, 'github': None}
        self.threads = {'sessions': None, 'github': None}
        self.last_page = None
        self.started = self.monotonic()

    def _sessions(self):
        return claude.locate(claude.sessions(self.config.zeitlimit_s), self.projects_load())

    def touch(self, wait=0):
        """A page asked. wait: seconds to give fresh data when the page was closed before."""
        with self.lock:
            now = self.monotonic()
            reopened = self.last_page is not None and now - self.last_page >= self.config.offen_s
            self.last_page = now
        self.tick()
        if reopened and wait:
            until = time.monotonic() + wait
            for thread in list(self.threads.values()):
                if thread:
                    thread.join(max(0, until - time.monotonic()))

    def idle(self):
        with self.lock:
            last = self.last_page if self.last_page is not None else self.started
            return self.monotonic() - last > self.config.leerlauf_min * 60

    def refresh(self):
        with self.lock:
            self.attempts = {'sessions': None, 'github': None}
        self.tick()

    def tick(self):
        with self.lock:
            if self.last_page is None or self.monotonic() - self.last_page >= self.config.offen_s:
                return
            now = self.clock()
            for kind, interval, target in (('sessions', self.config.sitzungen_s, self._get_sessions),
                                           ('github', self.config.github_s, self._get_github)):
                previous = self.attempts[kind]
                thread = self.threads[kind]
                if (thread is None or not thread.is_alive()) and (previous is None or now - previous >= interval):
                    self.attempts[kind] = now
                    thread = threading.Thread(target=target, daemon=True)
                    self.threads[kind] = thread
                    thread.start()

    def _get_sessions(self):
        try:
            data = self.sessions_collect()
            with self.lock:
                self.sessions = {'at': self.clock(), 'data': data, 'error': None}
        except Exception as exc:
            with self.lock:
                self.sessions['error'] = str(exc)[:240] or 'Sitzungen nicht lesbar.'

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
                    data = self.github_collect(repo)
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
                    'github': {key: dict(value) for key, value in self.github.items()}}

    def view(self):
        result = model.build(self.snapshot(), self.config, self.clock())
        result['abfrage_s'] = self.config.abfrage_s
        return result


class Handler(BaseHTTPRequestHandler):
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

    def do_POST(self):
        if not self._allowed():
            self._send(403)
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
