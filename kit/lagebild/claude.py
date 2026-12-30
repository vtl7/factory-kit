"""Adapter für Claude-Code-Sitzungen."""
import json
import os
import re
import subprocess
from pathlib import Path
import fabrik_lib as lib
from . import links, projects


def _openable(item):
    """Nein, solange die Sitzung im Terminal oder im Hintergrund läuft: Zwei Prozesse schrieben sonst mit."""
    pid = item.get('pid')
    if type(pid) is not int or pid <= 0:
        return True
    if item.get('kind') == 'background':
        return False
    try:
        code, out, _ = lib.run(['ps', '-o', 'tty=', '-p', str(pid)], timeout=5)
    except (OSError, subprocess.SubprocessError):
        return False
    return code == 0 and out.strip() in ('', '?', '??')


def exists(session):
    """Liegt der Verlauf dieser Sitzung auf diesem Rechner? Er wird nie gelesen."""
    if not isinstance(session, str) or not links.SESSION.fullmatch(session):
        return False
    base = Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude')
    return any(base.glob('projects/*/' + session + '.jsonl'))


def sessions(timeout):
    try:
        code, out, err = lib.run(['claude', 'agents', '--json', '--all'], timeout=timeout)
        if code:
            raise lib.FabrikError('Sitzungen nicht lesbar: ' + (err.strip() or out.strip()))
        data = json.loads(out)
        if not isinstance(data, list):
            raise ValueError()
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        raise lib.FabrikError('Sitzungen nicht lesbar.') from exc
    result = []
    for item in data:
        if not isinstance(item, dict) or not isinstance(item.get('cwd'), str) or not item['cwd']:
            continue
        status = item.get('status')
        if status == 'waiting':
            state = ('wartet_freigabe' if item.get('waitingFor') in
                     ('permission prompt', 'sandbox request', 'worker request') else 'wartet_antwort')
        elif status == 'busy' or (not status and item.get('state') == 'working'):
            state = 'arbeitet'
        elif item.get('state') == 'blocked':  # Hintergrundsitzung: braucht dich, auch wenn sie 'idle' meldet
            state = 'wartet_antwort'
        elif status == 'idle' or (not status and item.get('state') in ('done', 'failed', 'stopped')):
            state = 'ruht'
        else:
            state = 'unbekannt'
        result.append({'agent': 'claude-code', 'session': item.get('sessionId') or item.get('id') or '',
                       'name': item.get('name') or '', 'folder': item['cwd'], 'state': state,
                       'open': _openable(item), 'running': type(item.get('pid')) is int})
    return result


def locate(sessions, known_repos, assignments=()):
    """Projekt je Sitzung aus ihrem Ordner. Auftrag aus der Zuordnung, ohne sie aus dem Branch."""
    newest = {}
    for entry in sorted(assignments, key=lambda x: x['zeit']):
        newest[(entry['sitzung'], entry['projekt'].lower())] = entry
    known = {x['repo'].lower(): x['repo'] for x in known_repos}
    cache = {}
    result = []
    for session in sessions:
        folder = session['folder']
        if not Path(folder).is_dir():
            continue
        if folder not in cache:
            repo = projects.repo_of_folder(folder)
            code, branch, _ = lib.run(['git', '-C', folder, 'branch', '--show-current'])
            match = re.match(r'^fabrik/(\d+)(?:-|$)', branch.strip()) if code == 0 else None
            cache[folder] = (known.get((repo or '').lower()), int(match[1]) if match else None)
        repo, issue = cache[folder]
        if repo:
            entry = newest.get((session.get('session'), repo.lower()))
            result.append({**session, 'repo': repo, 'issue': entry['auftrag'] if entry else issue})
    return result
