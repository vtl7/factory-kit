"""GitHub-Daten für das Lagebild."""
import json
import re
import subprocess
import time
import unicodedata
from datetime import datetime
import fabrik_lib as lib


# Was beim Wortlaut schiefgehen darf, ohne dass das Projekt als nicht lesbar gilt.
UNREADABLE = (lib.FabrikError, OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError)
# Kommentare der Skripte, erkannt wie in lib._markers am Anfang.
MACHINE = re.compile(r'\s*<!--\s*(?:%s)\b' % '|'.join(
    (lib.BUFFER_MARK, lib.VERDICT_MARK, lib.RESET_MARK, lib.DEEP_MARK)))


def _list(value, name):
    if not isinstance(value, list) or any(not isinstance(x, dict) for x in value):
        raise lib.FabrikError(name + ' ist nicht lesbar.')
    return value


def _labels(item):
    return [x['name'] for x in _list(item.get('labels', []), 'Labels') if isinstance(x.get('name'), str)]


def _stamp(value):
    try:
        return datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()
    except (AttributeError, ValueError):
        raise lib.FabrikError('Zeitangabe von GitHub ist ungültig.')


class Source:
    def __init__(self, timeout=30):
        self.timeout = timeout
        self.cache = {}
        self.permissions = {}

    def _run(self, args, cwd=None):
        return lib.run(args, cwd=cwd, timeout=self.timeout)

    def _page(self, repo, path):
        parts = repo.split('/')
        host = ['--hostname', parts[0]] if len(parts) == 3 else []
        args = ['gh', 'api', '-i', *host]
        old = self.cache.get((repo, path))
        if old:
            args += ['-H', 'If-None-Match: ' + old[0]]
        code, out, err = self._run([*args, path])
        split = re.split(r'\r?\n\r?\n', out, maxsplit=1)
        header, body = split[0], split[1] if len(split) == 2 else ''
        if re.match(r'^HTTP/\S+ 304\b', header) and old:
            return old[1], old[2]
        if code or not re.match(r'^HTTP/\S+ 2\d\d\b', header):
            raise lib.FabrikError('GitHub-Abfrage fehlgeschlagen: ' + (err.strip() or out.strip()))
        headers = dict((k.lower(), v.strip()) for k, _, v in
                       (line.partition(':') for line in header.splitlines()[1:]) if k)
        try:
            data = json.loads(body)
        except ValueError as exc:
            raise lib.FabrikError('GitHub-Antwort ist kein JSON.') from exc
        link = next((m.group(1) for m in re.finditer(r'<(https://[^>]+)>;\s*rel="next"',
                                                      headers.get('link', ''))), None)
        self.cache[(repo, path)] = (headers.get('etag', ''), data, link)
        return data, link

    def _pages(self, repo, path, first_only=False):
        result = []
        while path:
            page, link = self._page(repo, path)
            result.extend(_list(page, 'GitHub-Liste'))
            path = None if first_only else link
        return result

    def _can_write(self, repo, comment):
        login = (comment.get('author') or {}).get('login')
        if not login:
            return False
        key = (repo.lower(), login)
        now = time.monotonic()
        cached = self.permissions.get(key)
        if cached and now - cached[0] < 600:
            return cached[1]
        allowed = lib.can_write(comment, call=self._run)
        self.permissions[key] = (now, allowed)
        return allowed

    def _trusted(self, repo, root, number):
        """Comment texts of an issue or PR, markers only from accounts that may write."""
        bodies = []
        for comment in self._pages(repo, root + '/issues/' + str(number) + '/comments?per_page=100'):
            author = comment.get('user') if isinstance(comment.get('user'), dict) else {}
            body = comment.get('body') or ''
            if not isinstance(body, str):
                raise lib.FabrikError('Kommentar von GitHub ist ungültig.')
            if any(lib._markers([body], mark) for mark in (lib.VERDICT_MARK, lib.RESET_MARK, lib.DEEP_MARK)):
                record = {'body': body, 'url': comment.get('html_url'), 'author': author,
                          'authorAssociation': comment.get('author_association')}
                if not self._can_write(repo, record):
                    continue
            bodies.append(body)
        return bodies

    @staticmethod
    def _wording(body, prefix):
        parts = []
        for line in body.splitlines():
            if line.startswith(prefix):
                value = re.sub(r'\s+', ' ', line[len(prefix):])
                value = ''.join(c for c in value if not unicodedata.category(c).startswith('C'))
                value = value.strip().lstrip('*').strip().rstrip('*').strip()
                if value:
                    parts.append(value)
        value = '; '.join(parts)
        return value[:239] + '…' if len(value) > 240 else value

    def _issue_wording(self, repo, root, item, labels):
        wording = {}
        if 'Vorfall' in labels:
            body = item.get('body') or ''
            try:
                record = {'body': body, 'url': item.get('html_url'), 'author': item.get('user'),
                          'authorAssociation': item.get('author_association')}
                if isinstance(body, str) and self._can_write(repo, record):
                    value = self._wording(body, 'Vorschlag:')
                    if value:
                        wording['vorschlag'] = value
            except UNREADABLE:
                pass
        if not {'Wartet auf dich', 'Festgefahren'} & set(labels):
            return wording
        try:
            comments = self._pages(repo, root + '/issues/' + str(item['number']) + '/comments?per_page=100')
            for comment in reversed(comments):
                body = comment.get('body') or ''
                if not isinstance(body, str):
                    continue
                if MACHINE.match(body):
                    continue
                record = {'body': body, 'url': comment.get('html_url'), 'author': comment.get('user'),
                          'authorAssociation': comment.get('author_association')}
                if not self._can_write(repo, record):
                    continue
                for key, prefix in (('pruefen', 'Zu prüfen:'), ('frage', 'Frage an dich:')):
                    value = self._wording(body, prefix)
                    if value:
                        wording[key] = value
                break
        except UNREADABLE:
            pass
        return wording

    def fetch(self, repo):
        parts = repo.split('/')
        if len(parts) not in (2, 3):
            raise lib.FabrikError('Repo ist ungültig.')
        root = 'repos/' + '/'.join(parts[-2:])
        issues = []
        for item in self._pages(repo, root + '/issues?state=open&per_page=100'):
            if 'pull_request' in item:
                continue
            try:
                labels = _labels(item)
                issues.append({'number': int(item['number']), 'title': str(item['title']),
                               'url': str(item['html_url']), 'labels': labels,
                               'updated': _stamp(item['updated_at']),
                               'wording': self._issue_wording(repo, root, item, labels)})
            except (KeyError, TypeError, ValueError) as exc:
                raise lib.FabrikError('Issue von GitHub ist ungültig.') from exc
        open_numbers = {x['number'] for x in issues}
        pulls, rounds = [], {}
        for item in self._pages(repo, root + '/pulls?state=all&sort=updated&direction=desc&per_page=100', True):
            try:
                base = item['base']['repo']['full_name']
                head = (item['head']['repo'] or {}).get('full_name')  # null: the fork is gone
                if not head or head.lower() != base.lower():
                    continue
                branch = item['head']['ref']
                match = re.match(r'^fabrik/(\d+)(?:-|$)', branch)
                refs = lib.referenced_issues(item.get('body'))
                issue = int(match[1]) if match else (refs[0] if refs else None)
                merged = bool(item.get('merged_at'))
                opened = item['state'] == 'open'
                if issue not in open_numbers or not (opened or merged):
                    continue
                number = int(item['number'])
                bodies = self._trusted(repo, root, number)
                if issue not in rounds:  # wie review.py: a reset is recorded at the issue only
                    rounds[issue] = lib.rounds_used(self._trusted(repo, root, issue))
                pulls.append({'number': number, 'issue': issue, 'url': str(item['html_url']),
                              'open': opened, 'merged': merged, 'head_sha': str(item['head']['sha']),
                              'labels': _labels(item), 'updated': _stamp(item['updated_at']),
                              'verdicts': lib.verdicts(bodies), 'rounds': rounds[issue]})
            except (KeyError, TypeError, ValueError) as exc:
                raise lib.FabrikError('Pull-Request von GitHub ist ungültig.') from exc
        return {'issues': issues, 'pulls': pulls}
