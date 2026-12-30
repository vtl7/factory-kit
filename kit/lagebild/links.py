"""Was ein Klick öffnet. Links und Sätze baut nur dieser Code, aus geprüften Werten.

Die Seite schickt allein die Kennung einer Zeile. Geöffnet wird mit Argumentliste, ohne Shell.
"""
import hashlib
import hmac
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

SESSION = re.compile(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}')
PART = r'(?!\.{1,2}(?:/|$))[A-Za-z0-9_.-]{1,100}'
REPO = re.compile(r'(?:[A-Za-z0-9][A-Za-z0-9.-]{0,99}/)?' + PART + '/' + PART)
SENTENCES = {
    'vorfall': 'Besprich den Vorfall #%d mit mir',
    'festgefahren': 'Auftrag #%d ist festgefahren. Was soll ich entscheiden?',
    'abnahme': 'Auftrag #%d wartet auf meine Abnahme',
    'wartet': 'Auftrag #%d wartet auf mich. Was brauchst du von mir?',
    'start': 'Starte Auftrag #%d',
    'konzept': 'Lass uns das Konzept #%d klären',
    'idee': 'Lass uns über die Idee #%d sprechen',
}
FAILED = 'Öffnen ist fehlgeschlagen. '
EVALUATION_SENTENCE = 'Werte die Datensammlung der Fabrik aus'


def identifier(secret, repo, target):
    """Kennung einer Zeile: gleich, solange sich Ziel nicht ändert, ohne den Zustand zu verraten."""
    text = json.dumps([repo, target], sort_keys=True)
    return hmac.new(secret, text.encode('utf-8'), hashlib.sha256).hexdigest()[:16]


def sentence(kind, number):
    if kind in SENTENCES and type(number) is int and number > 0:
        return SENTENCES[kind] % number
    return None


def github_url(repo, page, number):
    if (not isinstance(repo, str) or not REPO.fullmatch(repo) or page not in ('issues', 'pull')
            or type(number) is not int or number <= 0):
        return None
    parts = repo.split('/')
    host = parts.pop(0) if len(parts) == 3 else 'github.com'
    return 'https://%s/%s/%s/%d' % (host, '/'.join(parts), page, number)


def session_url(session):
    if not isinstance(session, str) or not SESSION.fullmatch(session):
        return None
    return 'claude://resume?session=' + session


def new_session_url(folder, text):
    if not isinstance(folder, str) or not os.path.isabs(folder) or not Path(folder).is_dir():
        return None
    url = 'claude://code/new?folder=' + quote(folder, safe='')
    return url + ('&q=' + quote(text, safe='') if text else '')


def _run(args, text=None):
    env = dict(os.environ, LC_CTYPE='UTF-8')
    try:
        return subprocess.run(args, input=None if text is None else text.encode('utf-8'), env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


class Desktop:
    """Die zwei Dinge, die der Server auf dem Rechner tut."""

    def open(self, url):
        return _run(['open' if sys.platform == 'darwin' else 'xdg-open', url])

    def copy(self, text):
        return sys.platform == 'darwin' and _run(['pbcopy'], text)


def _copied(desktop, text):
    if desktop.copy(text):
        return 'Der Satz liegt in der Zwischenablage.'
    return 'Kopieren ging nicht, der Satz lautet: „%s“' % text


def _github(target, repo, desktop):
    for page, number in (('pull', target.get('pr')), ('issues', target.get('number'))):
        url = github_url(repo, page, number)
        if url:
            return 'GitHub geöffnet.' if desktop.open(url) else FAILED + url
    return 'Dafür gibt es kein Ziel.'


def follow(repo, target, folder, desktop):
    """Führt ein Ziel aus und sagt in einem Satz, was passiert ist. 'repo' und 'folder' stammen vom Server."""
    kind = target.get('kind')
    name = target.get('name') or 'ohne Namen'
    text = sentence(target.get('sentence'), target.get('number'))
    if kind == 'auswertung':
        note = _copied(desktop, EVALUATION_SENTENCE)
        url = new_session_url(folder, EVALUATION_SENTENCE)
        if url and desktop.open(url):
            return 'Neue Sitzung geöffnet. ' + note
        return FAILED + 'Bitte im Kit-Ordner eine neue Sitzung öffnen: „%s“. %s' % (EVALUATION_SENTENCE, note)
    if kind == 'github':
        return _github(target, repo, desktop)
    if kind == 'nur_name':
        note = 'Die Sitzung „%s“ läuft im Terminal oder im Hintergrund. Bitte dort weitermachen.' % name
        return note + (' ' + _copied(desktop, text) if text else '')
    if kind == 'unklar':
        note = 'Die Sitzungen sind gerade nicht lesbar. Bitte den Leitstand selbst öffnen.'
        return note + (' ' + _copied(desktop, text) if text else '')
    if kind in ('session', 'leitstand'):
        url = session_url(target.get('session'))
        if not url:
            return 'Die Sitzung „%s“ lässt sich nicht öffnen.' % name
        note = _copied(desktop, text) if kind == 'leitstand' and text else ''
        if not desktop.open(url):
            return (FAILED + 'Die Sitzung heißt „%s“. %s' % (name, note)).strip()
        if kind == 'session':
            return 'Sitzung geöffnet.'
        return ('Leitstand geöffnet. ' + note + (' Einfügen und abschicken.' if note else '')).strip()
    if kind == 'neu':
        url = new_session_url(folder, text)
        note = _copied(desktop, text) if text else ''
        if url and desktop.open(url):
            return 'Neue Sitzung geöffnet. ' + note
        return (_github(target, repo, desktop) + ' ' + note).strip()
    return 'Dafür gibt es kein Ziel.'
