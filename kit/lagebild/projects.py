"""Lokale Projektliste."""
import fcntl
import json
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import urlparse
import fabrik_lib as lib
import daten


def _path():
    return Path(os.environ.get('FABRIK_PROJECTS_FILE') or Path.home() / '.config/fabrik/projekte.json')


def _read():
    path = _path()
    if not path.exists():
        return {'uebernommen': False, 'projekte': []}
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(data, dict) or not isinstance(data.get('uebernommen'), bool):
            raise ValueError()
        entries = data['projekte']
        if not isinstance(entries, list) or any(not isinstance(x, dict) or
                not isinstance(x.get('repo'), str) or not re.fullmatch(r'[^/]+/[^/]+(?:/[^/]+)?', x['repo']) or
                (x.get('ordner') is not None and not isinstance(x['ordner'], str)) for x in entries):
            raise ValueError()
        return data
    except (OSError, ValueError, KeyError) as exc:
        raise lib.FabrikError('Projektliste ist beschädigt.') from exc


def _edit(change):
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with (path.parent / (path.name + '.lock')).open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = _read()
        result = change(data)
        fd, name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + '.')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                json.dump(data, stream, ensure_ascii=False)
            os.replace(name, path)
        finally:
            if os.path.exists(name):
                os.unlink(name)
        return result


def load():
    return _read()['projekte']


def repo_of_url(url, host_args=()):
    if not isinstance(url, str):
        return None
    if re.match(r'^[^/@:]+@[^/:]+:', url):
        host, path = url.split('@', 1)[1].split(':', 1)
    else:
        parsed = urlparse(url)
        if parsed.scheme not in ('http', 'https', 'ssh', 'git') or not parsed.hostname:
            return None
        host, path = parsed.hostname, parsed.path.lstrip('/')
    parts = path.removesuffix('.git').strip('/').split('/')
    if len(parts) != 2 or not all(re.fullmatch(r'[\w.-]+', p) for p in parts):
        return None
    selected = host_args[host_args.index('--hostname') + 1] if '--hostname' in host_args else host
    prefix = '' if host.lower() in ('github.com', 'www.github.com', 'ssh.github.com') else selected.lower() + '/'
    return prefix + '/'.join(parts)


def repo_of_folder(folder):
    code, out, _ = lib.run(['git', '-C', str(folder), 'remote', 'get-url', 'origin'])
    if code != 0:
        return None
    host_args = lib.own_host(folder)
    repo = repo_of_url(out.strip(), host_args)
    return '/'.join(repo.split('/')[-2:]) if repo and not host_args else repo


def register(folder):
    repo = repo_of_folder(folder)
    if not repo:
        return None
    folder = Path(folder).resolve()
    code, out, _ = lib.run(['git', '-C', str(folder), 'rev-parse', '--git-common-dir'])
    if code == 0:
        common = Path(out.strip())
        common = (folder / common).resolve() if not common.is_absolute() else common.resolve()
        if common.name == '.git':
            folder = common.parent
    def change(data):
        entries = data['projekte']
        entry = next((x for x in entries if x['repo'].lower() == repo.lower()), None)
        if entry is None:
            entries.append({'repo': repo, 'ordner': str(folder)})
        else:
            entry['ordner'] = str(folder)
        return repo
    return _edit(change)


def import_data_repo():
    if _read()['uebernommen']:
        return None
    try:
        config = daten.load_settings()
        if config is None:
            return None
        with daten.store_lock(True):
            store = daten.Store(config[0], 30)
            store.sync()
            source = store.projects()
        def change(data):
            existing = {x['repo'].lower() for x in data['projekte']}
            for entry in source.values():
                repo = entry['repo']
                if repo.lower() not in existing:
                    data['projekte'].append({'repo': repo})
                    existing.add(repo.lower())
            data['uebernommen'] = True
        _edit(change)
    except (lib.FabrikError, OSError, ValueError) as exc:
        return str(exc)
    return None
