"""Reines Anzeigemodell des Lagebilds."""
import re
import time


def _clock(at, now):
    stamp = time.strftime('%H:%M Uhr', time.localtime(at))
    if time.localtime(at)[:3] != time.localtime(now)[:3]:
        stamp = time.strftime('%d.%m., ', time.localtime(at)) + stamp
    return stamp


def _slice(value):
    match = re.fullmatch(r'([1-9]\d*)/([1-9]\d*)', value or '') if isinstance(value, str) else None
    if not match:
        return None
    n, m = map(int, match.groups())
    return (n, m) if n <= m else None


def _step(pr):
    if not pr:
        return 0, 'baut', []
    if pr['merged']:
        step = 3
        verdict = pr['verdicts'][-1] if pr['verdicts'] else None
    else:
        matching = [v for v in pr['verdicts'] if v.get('sha') == pr['head_sha']]
        verdict = matching[-1] if matching else None
        scope = _slice(verdict.get('slice')) if verdict else None
        step = (1 if verdict is None else 0 if verdict['urteil'] != 'APPROVE' or
                (scope and scope[0] < scope[1]) else 2)
    names = ['baut', 'wird geprüft', 'automatische Tests', 'Abnahme']
    details = []
    latest = pr['verdicts'][-1] if pr['verdicts'] else None  # der Teil steht im letzten Urteil
    scope = _slice(latest.get('slice')) if latest else None
    if scope:
        n, m = scope
        if latest.get('urteil') == 'APPROVE' and n < m:
            n += 1
        details.append('Teil %d von %d' % (n, m))
    if step in (0, 1) and pr['rounds'] >= 1:
        details.append('%d. Runde' % (pr['rounds'] + 1))
    return step, names[step], details


def build(snapshot, settings, now):
    projects = snapshot['projects']
    broken = bool(snapshot.get('projects_error'))
    hint = 'Die Projektliste ~/.config/fabrik/projekte.json ist nicht lesbar.'
    if broken and not projects:
        return {'stand': now, 'headline': 'Nicht alles lesbar, sonst braucht dich nichts', 'count': 0,
                'notes': [hint], 'loading': False, 'groups': []}
    if not projects:
        return {'stand': now, 'headline': 'Noch kein Projekt eingetragen', 'count': 0,
                'notes': ["'fabrik init' im Projektordner trägt es ein."], 'loading': False, 'groups': []}
    notes = [hint] if broken else []
    sessions = snapshot['sessions']
    sat = sessions.get('at')
    fresh_sessions = sat is not None and now - sat <= settings.sitzungen_alt_s
    if not fresh_sessions:
        notes.append('Sitzungen nicht lesbar, Stand ' + _clock(sat, now) + '.' if sat is not None
                     else 'Sitzungen noch nicht gelesen.')
    session_data = sessions.get('data', []) if fresh_sessions else []
    rank_state = {'wartet_freigabe': 0, 'wartet_antwort': 1, 'arbeitet': 2, 'ruht': 3, 'unbekannt': 4}
    grouped = {}
    for session in session_data:
        if session.get('repo') in projects:
            grouped.setdefault((session['repo'], session.get('issue')), []).append(session)
    for group in grouped.values():
        group.sort(key=lambda x: rank_state.get(x.get('state'), 4))
    needed, running = [], []
    stale = broken or not fresh_sessions
    loading = sat is None and not sessions.get('error')
    for repo in projects:
        source = snapshot['github'].get(repo, {})
        at, data, error = source.get('at'), source.get('data'), source.get('error')
        age = now - at if at is not None else float('inf')
        expired = age > settings.github_verfall_s or data is None
        name = repo.split('/')[-1]
        if at is None:
            if error:
                notes.append(name + ': GitHub nicht lesbar. Von dort erscheinen nur wartende Sitzungen.')
            else:
                loading = True
        elif age > settings.github_alt_s or error:
            text = (name + ': GitHub gerade nicht lesbar, Stand ' + _clock(at, now) + '.' if error else
                    name + ': Stand von ' + _clock(at, now) + '.')
            notes.append(text[:-1] + ' Von dort erscheinen nur wartende Sitzungen.' if expired else text)
        if age > settings.github_alt_s:
            stale = True
        issues = {x['number']: x for x in data['issues']} if not expired else {}
        pulls = data['pulls'] if not expired else []
        entries = {number: grouped.get((repo, number), []) for number in issues}
        for (r, number), found in grouped.items():
            if r != repo:
                continue
            if number in issues:
                entries[number] = found
            else:  # ohne offenen Auftrag zählt jede Sitzung für sich
                entries.update({(number, n): [session] for n, session in enumerate(found)})
        for key, local in entries.items():
            number = key[0] if isinstance(key, tuple) else key
            issue = issues.get(number)
            related = [p for p in pulls if p['issue'] == number]
            state = local[0]['state'] if local else None
            waiting = state in ('wartet_freigabe', 'wartet_antwort')
            if not issue and not waiting:
                continue
            labels = set(issue['labels']) if issue else set()
            active = next((p for p in sorted(related, key=lambda x: x['number'], reverse=True) if p['open']), None)
            pr = active or next((p for p in sorted(related, key=lambda x: x['updated'], reverse=True)
                                 if p['merged']), None)
            moved = max([issue['updated']] + [p['updated'] for p in related]) if issue else None
            step, step_name, details = _step(pr)
            if 'T2' in labels or 'T3' in labels or (pr and {'T2', 'T3'} & set(pr['labels'])):
                details.append('braucht später deine Freigabe')
            if local and all(s['state'] == 'ruht' for s in local):
                details.append('Sitzung ruht')
            if not local and fresh_sessions and step != 3:
                details.append('keine Sitzung auf diesem Rechner')
            row = {'project': name, 'title': issue['title'] if issue else
                   ('Sitzung ohne lesbaren Auftrag' if expired and number else 'Sitzung ohne Auftrag'),
                   'number': number if issue or (expired and number) else None,
                   'url': issue['url'] if issue else None,
                   'pr': {'number': pr['number'], 'url': pr['url']} if pr else None,
                   'sessions': [s['name'] for s in local], 'moved': moved,
                   'kind': None, 'urgent': 'Dringend' in labels, 'reason': '', 'action': '',
                   'step': step, 'step_name': step_name, 'details': details}
            kind = None
            if issue and 'Vorfall' in labels:
                kind = ('Vorfall', 'Etwas hat sich unerwartet verhalten.', 'Entscheiden', 0)
            elif waiting:
                kind = (('Freigabe', 'Die Sitzung wartet auf deine Freigabe.', 'In der Sitzung freigeben', 2)
                        if state == 'wartet_freigabe' else
                        ('Frage', 'Die Sitzung wartet auf deine Antwort.', 'In der Sitzung antworten', 2))
            elif issue and state != 'arbeitet' and 'Festgefahren' in labels:
                kind = ('Festgefahren', 'Nach drei Prüfrunden geht es ohne dich nicht weiter.',
                        'Im Leitstand entscheiden', 3)
            elif issue and state != 'arbeitet' and 'Wartet auf dich' in labels:
                kind = (('Abnahme', 'Fertig gebaut, es fehlt dein Blick darauf.', 'Ansehen und abnehmen', 4)
                        if pr and pr['merged'] else ('Wartet auf dich', 'Hier braucht es deine Entscheidung.',
                                                     'Bei GitHub nachsehen', 4))
            if kind:
                row.update(kind=kind[0], reason=kind[1], action=kind[2])
                priority = 1 if row['urgent'] and kind[3] >= 2 else kind[3]
                needed.append((priority, moved if moved is not None else float('inf'), row))
            elif issue and ('In Arbeit' in labels or state == 'arbeitet' or
                            (active and not {'Stapel', 'Idee', 'Konzept'} & labels)):
                running.append(row)
    needed.sort(key=lambda x: (x[0], x[1]))
    running.sort(key=lambda x: x['moved'] if x['moved'] is not None else float('inf'))
    count = len(needed)
    headline = ('Mindestens %d %s brauchen dich' % (count, 'Sache' if count == 1 else 'Sachen') if stale and count
                else 'Nicht alles lesbar, sonst braucht dich nichts' if stale else
                '%d %s braucht dich' % (count, 'Sache' if count == 1 else 'Sachen') if count == 1 else
                '%d Sachen brauchen dich' % count if count else 'Gerade braucht dich nichts')
    if loading and count == 0:
        headline = 'Wird gelesen …'
    groups = []
    if needed:
        groups.append({'key': 'gebraucht', 'title': 'Gebraucht', 'rows': [r for _, _, r in needed]})
    if running:
        groups.append({'key': 'laeuft', 'title': 'Läuft', 'rows': running})
    return {'stand': now, 'headline': headline, 'count': count, 'notes': notes,
            'loading': loading, 'groups': groups}
