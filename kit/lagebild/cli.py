"""Startet das Lagebild im Browser."""
import http.client
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

import fabrik_lib as lib
from . import projects, settings
from .server import version

# Ohne Proxy: Die Abfrage des eigenen Servers darf den Rechner nicht verlassen.
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def add_commands(parser):
    parser.add_argument('--port', type=int, help='Lokaler Port')
    parser.add_argument('--nicht-oeffnen', action='store_true', help='Nur Adresse ausgeben')
    parser.add_argument('--vordergrund', action='store_true', help='Server im Vordergrund starten')


def ping(port):
    request = urllib.request.Request('http://127.0.0.1:%d/api/ping' % port)
    try:
        with OPENER.open(request, timeout=1) as response:
            return json.load(response)
    except urllib.error.HTTPError:
        return {'dienst': 'fremd'}
    except (urllib.error.URLError, TimeoutError, OSError):
        return None
    except (http.client.HTTPException, ValueError, UnicodeError):  # kein HTTP, etwa ein SSH-Banner
        return {'dienst': 'fremd'}


def execute(args):
    config = settings.load()
    port = args.port if args.port is not None else config.port
    if not isinstance(port, int) or not 1 <= port <= 65535:
        raise lib.FabrikError('Port muss zwischen 1 und 65535 liegen.')
    warning = projects.import_data_repo()
    if warning:
        print('Lagebild: ' + warning)
    current = ping(port)
    if current is not None and (not isinstance(current, dict) or current.get('dienst') != 'fabrik-lagebild'):
        raise lib.FabrikError('Auf dem Port läuft ein anderer Dienst. --port oder Lagebild-Einstellungen ändern.')
    if current is None:
        if args.vordergrund:
            from . import server
            print('Lagebild: http://127.0.0.1:%d/ (Ende mit Strg+C)' % port, flush=True)
            return server.main(['--port', str(port)])
        env = {key: value for key, value in os.environ.items()
               if key != 'GH_REPO' and (not key.startswith(('CLAUDE', 'ANTHROPIC')) or
                                        key == 'CLAUDE_CONFIG_DIR')}
        try:
            subprocess.Popen([sys.executable, str(Path(__file__).resolve().parent / 'server.py'),
                              '--port', str(port)], cwd=str(Path.home()), env=env,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
        except OSError as exc:
            raise lib.FabrikError('Server startet nicht. Mit --vordergrund den Fehler ansehen.') from exc
        until = time.monotonic() + 10
        while time.monotonic() < until:
            time.sleep(0.1)
            current = ping(port)
            if current is not None:
                break
        if current is None:
            raise lib.FabrikError('Server startet nicht. Mit --vordergrund den Fehler ansehen.')
        if not isinstance(current, dict) or current.get('dienst') != 'fabrik-lagebild':
            raise lib.FabrikError('Auf dem Port läuft ein anderer Dienst. --port oder Lagebild-Einstellungen ändern.')
    if current.get('version') != version():
        print('Lagebild: Andere Version läuft bereits; ohne offene Seite endet sie nach %s Minuten.' %
              config.leerlauf_min)
    url = 'http://127.0.0.1:%d/' % port
    print('Lagebild: ' + url)
    if not args.nicht_oeffnen:
        webbrowser.open(url)
    return 0
