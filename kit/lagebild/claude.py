"""Adapter für Claude-Code-Sitzungen."""
import json
import re
import subprocess
from pathlib import Path
import fabrik_lib as lib
from . import projects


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
                       'name': item.get('name') or '', 'folder': item['cwd'], 'state': state})
    return result


def locate(sessions, known_repos):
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
            result.append({**session, 'repo': repo, 'issue': issue})
    return result
