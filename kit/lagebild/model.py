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


STATE_RANK = {'wartet_freigabe': 0, 'wartet_antwort': 1, 'arbeitet': 2, 'ruht': 3, 'unbekannt': 4}
AGENTS = {'claude': 'Claude', 'codex': 'Codex'}


def _worker(entry):
    agent = entry.get('ausfuehrend') if entry else None
    if not agent:
        return None
    return '%s · %s' % (AGENTS.get(agent, agent), entry.get('modell') or 'Modell unbekannt')


def _elsewhere(sid, live, kept):
    """Ziel einer Sitzung, die nicht in der Liste des Auftrags steht: läuft sie noch, sonst beendet, sonst None."""
    if sid in live:
        return _session_target({**live[sid], 'session': sid}, 'session')
    return {'kind': 'session', 'session': sid, 'name': ''} if sid in kept else None


def _builder(local, records, kept, live):
    """Die Bau-Sitzung eines Auftrags: (Zuordnung, Ziel oder None, wenn sie nicht auf diesem Rechner ist)."""
    newest = sorted(records, key=lambda x: x['zeit'], reverse=True)
    here = {s.get('session'): s for s in local}
    record = next((r for r in newest if r['sitzung'] in here), None)
    session = here[record['sitzung']] if record else (local[0] if local else None)
    if session:
        if record is None:  # nur über den Branch bekannt
            record = next((r for r in newest if r['sitzung'] == session.get('session')), None)
        return record, _session_target(session, 'session')
    for record in newest:
        target = _elsewhere(record['sitzung'], live, kept)
        if target:
            return record, target
    return (newest[0] if newest else None), None


def _session_target(session, kind):
    return {'kind': kind if session.get('open', True) else 'nur_name', 'session': session.get('session'),
            'name': session.get('name') or ''}


def _lead_target(repo, snapshot, everyone, fresh, sentence, number, pr):
    """Leitstand des Projekts, sonst eine neue Sitzung, jeweils mit dem Satz."""
    lead = snapshot.get('leads', {}).get(repo.lower())
    session = next((s for s in everyone if lead and s.get('session') == lead['sitzung']), None)
    other = (_elsewhere(lead['sitzung'], snapshot.get('live', {}), snapshot.get('kept', ()))
             if lead and fresh and not session else None)
    if session:
        target = _session_target(session, 'leitstand')
    elif lead and not fresh:  # ob er im Terminal läuft, ist gerade unbekannt
        target = {'kind': 'unklar'}
    elif other:
        target = {**other, 'kind': 'leitstand' if other['kind'] == 'session' else other['kind']}
    else:
        target = {'kind': 'neu'}
    return {**target, 'sentence': sentence, 'number': number, 'pr': pr}


def _goes(target):
    return {'session': 'Sitzung', 'leitstand': 'Leitstand', 'unklar': 'Leitstand', 'neu': 'neue Sitzung',
            'github': 'GitHub'}.get((target or {}).get('kind'), 'Name der Sitzung' if target else '')


def _duration(seconds):
    hours = int(seconds // 3600)
    if hours >= 1:
        return '%d %s' % (hours, 'Stunde' if hours == 1 else 'Stunden')
    return '%d Minuten' % (seconds // 60)


def _look(issue, local, record, live, moved, settings, now):
    """Warum ein laufender Auftrag vielleicht hängt, sonst None. Nur bei frisch gelesenen Sitzungen."""
    quiet = moved is not None and now - moved >= settings.nachsehen_s
    states = {s['state'] for s in local}
    if not local:
        if record:
            return ('Sitzung ist gerade bei etwas anderem' if record['sitzung'] in live
                    else 'Sitzung ist nicht mehr offen')
        return 'seit %s ohne Bewegung, nicht auf diesem Rechner' % _duration(now - moved) if quiet else None
    if states == {'ruht'}:
        return 'Sitzung ruht'
    if 'arbeitet' in states and quiet:
        return 'seit %s ohne Bewegung' % _duration(now - moved)
    return None


def _quota_notes(snapshot, settings, now):
    notes = []
    projects = {'/'.join(repo.lower().split('/')[-2:]): repo for repo in snapshot['projects']}
    for halt in sorted(snapshot.get('usage', ()), key=lambda row: AGENTS.get(row['service'], row['service'])):
        if halt['until'] <= now:
            continue
        jobs = []
        for repo, number in halt['waiting']:
            key = '/'.join(repo.lower().split('/')[-2:])
            project = projects.get(key)
            if project is None:
                continue
            source = snapshot['github'].get(project, {})
            at, data = source.get('at'), source.get('data')
            if (at is not None and now - at <= settings.github_verfall_s and data is not None and
                    number not in {issue['number'] for issue in data['issues']}):
                continue
            jobs.append((project.split('/')[-1], number))
        jobs.sort(key=lambda job: (job[0].lower(), job[1]))
        named = []
        for project, number in jobs:
            if named and named[-1][0] == project:
                named[-1][1].append(number)
            else:
                named.append((project, [number]))
        waiting = '; '.join(project + ' ' + ', '.join('#%s' % number for number in numbers)
                            for project, numbers in named)
        note = '%s pausiert bis %s (Stand %s).' % (
            AGENTS.get(halt['service'], halt['service']), _clock(halt['until'], now), _clock(halt['at'], now))
        notes.append(note + (' Es warten: ' + waiting + '.' if waiting else ''))
    return notes


def _evaluation_rows(snapshot, settings, now):
    """„Auswertung lohnt sich“, solange die Zählung nicht älter als zwei Abfragen ist."""
    found = snapshot.get('evaluation')
    if (not found or found['count'] < settings.auswertung_auftraege
            or now - found['at'] > 2 * settings.auswertung_s):
        return []
    return [{'project': 'Fabrik-Kit', 'title': 'Auswertung lohnt sich', 'number': None, 'url': None,
             'pr': None, 'sessions': [], 'moved': None, 'kind': 'Auswertung', 'urgent': False,
             'reason': '%d Aufträge seit der letzten Auswertung abgeschlossen.' % found['count'],
             'action': '', 'details': [], 'worker': None, 'repo': 'kit',
             'target': {'kind': 'auswertung'}, 'goes': 'neue Sitzung'}]


def _next_group(rows):
    return [{'key': 'naechstes', 'title': 'Als Nächstes', 'rows': rows}] if rows else []


def build(snapshot, settings, now):
    projects = snapshot['projects']
    broken = bool(snapshot.get('projects_error'))
    hint = 'Die Projektliste ~/.config/fabrik/projekte.json ist nicht lesbar.'
    if broken and not projects:
        return {'stand': now, 'headline': 'Nicht alles lesbar, sonst braucht dich nichts', 'count': 0,
                'notes': [hint] + _quota_notes(snapshot, settings, now), 'loading': False,
                'groups': _next_group(_evaluation_rows(snapshot, settings, now))}
    if not projects:
        return {'stand': now, 'headline': 'Noch kein Projekt eingetragen', 'count': 0,
                'notes': ["'fabrik init' im Projektordner trägt es ein."] + _quota_notes(snapshot, settings, now),
                'loading': False, 'groups': _next_group(_evaluation_rows(snapshot, settings, now))}
    notes = [hint] if broken else []
    sessions = snapshot['sessions']
    sat = sessions.get('at')
    fresh_sessions = sat is not None and now - sat <= settings.sitzungen_alt_s
    if not fresh_sessions:
        notes.append('Sitzungen nicht lesbar, Stand ' + _clock(sat, now) + '.' if sat is not None
                     else 'Sitzungen noch nicht gelesen.')
    session_data = sessions.get('data', []) if fresh_sessions else []
    kept, live = snapshot.get('kept', ()), snapshot.get('live', {})
    # Was die letzte Liste als zu öffnen zeigte, kann inzwischen im Terminal laufen: Veraltet zählt nur „nein“.
    known = live if fresh_sessions else {sid: s for sid, s in live.items() if not s.get('open', True)}
    grouped, ordered = {}, {}
    for entry in snapshot.get('records', ()):
        ordered.setdefault((entry['projekt'].lower(), entry['auftrag']), []).append(entry)
    for session in session_data:
        if session.get('repo') in projects:
            grouped.setdefault((session['repo'], session.get('issue')), []).append(session)
    for group in grouped.values():
        group.sort(key=lambda x: STATE_RANK.get(x.get('state'), 4))
    needed, looking, running, next_up, lying = [], [], [], [], []
    stale = broken or not fresh_sessions
    loading = sat is None and not sessions.get('error')
    for repo in projects:
        project_busy = False
        possible = []
        old = []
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
            records = ordered.get((repo.lower(), number), []) if number else []
            moved = max([issue['updated']] + [p['updated'] for p in related] +
                        [r['zeit'] for r in records]) if issue else None
            step, step_name, details = _step(pr)
            # Ohne frische Liste ist unbekannt, ob eine Sitzung im Terminal läuft: keine wird fortgesetzt.
            record, build_target = _builder(local, records, kept if fresh_sessions else (), known)
            part = _slice(record.get('scheibe')) if record else None
            if part and not (pr and pr['verdicts']):
                details.insert(0, 'Teil %d von %d' % part)
            if 'T2' in labels or 'T3' in labels or (pr and {'T2', 'T3'} & set(pr['labels'])):
                details.append('braucht später deine Freigabe')
            if local and all(s['state'] == 'ruht' for s in local):
                details.append('Sitzung ruht')
            if not local and fresh_sessions:
                details.append(('Sitzung ist gerade bei etwas anderem' if record['sitzung'] in live
                                else 'Sitzung ist nicht mehr offen') if record else 'nicht auf diesem Rechner')
            row = {'project': name, 'title': issue['title'] if issue else
                   ('Sitzung ohne lesbaren Auftrag' if expired and number else 'Sitzung ohne Auftrag'),
                   'number': number if issue or (expired and number) else None,
                   'url': issue['url'] if issue else None,
                   'pr': {'number': pr['number'], 'url': pr['url']} if pr else None,
                   'sessions': [s['name'] for s in local], 'moved': moved,
                   'kind': None, 'urgent': 'Dringend' in labels, 'reason': '', 'action': '',
                   'step': step, 'step_name': step_name, 'details': details,
                   'worker': _worker(record), 'repo': repo}
            linked = issue['number'] if issue else None
            pull = pr['number'] if pr else None
            github_target = {'kind': 'github', 'number': linked, 'pr': pull} if linked else None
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
                                                     'Im Leitstand entscheiden', 4))
            if kind:
                project_busy = True
                row.update(kind=kind[0], reason=kind[1], action=kind[2])
                wording = issue.get('wording', {}) if issue else {}
                if kind[0] == 'Vorfall':
                    value, label = wording.get('vorschlag'), 'Vorschlag'
                elif kind[0] == 'Abnahme':
                    value, label = (wording.get('pruefen'), 'Zu prüfen') if wording.get('pruefen') else (
                        wording.get('frage'), 'Frage')
                elif kind[0] in ('Festgefahren', 'Wartet auf dich'):
                    value, label = (wording.get('frage'), 'Frage') if wording.get('frage') else (
                        wording.get('pruefen'), 'Zu prüfen')
                else:
                    value, label = None, ''
                if value:
                    row['reason'] = '%s: „%s“' % (label, value)
                if waiting:
                    row['target'] = _session_target(local[0], 'session')
                else:
                    word = {'Vorfall': 'vorfall', 'Festgefahren': 'festgefahren',
                            'Abnahme': 'abnahme'}.get(kind[0], 'wartet')
                    row['target'] = _lead_target(repo, snapshot, session_data, fresh_sessions, word, linked, pull)
                row['goes'] = _goes(row['target'])
                priority = 1 if row['urgent'] and kind[3] >= 2 else kind[3]
                needed.append((priority, moved if moved is not None else float('inf'), row))
            elif issue and ('In Arbeit' in labels or state == 'arbeitet' or
                            (active and not {'Stapel', 'Idee', 'Konzept'} & labels)):
                project_busy = True
                row['target'] = build_target or github_target
                row['goes'] = _goes(row['target'])
                reason = (_look(issue, local, record, live, moved, settings, now)
                          if 'In Arbeit' in labels and fresh_sessions else None)
                if reason:
                    row['reason'] = reason
                    row['details'] = [d for d in details if d != 'nicht auf diesem Rechner'
                                      and not d.startswith('Sitzung ')]
                    looking.append(row)
                else:
                    running.append(row)
            elif issue and not local and not {'Vorfall', 'Wartet auf dich', 'Festgefahren',
                                               'In Arbeit'} & labels:
                category = next((label for label in ('Stapel', 'Konzept', 'Idee') if label in labels), None)
                if category:
                    if not any(p['open'] or p['merged'] for p in related):
                        possible.append((category, issue, moved))
                    days = getattr(settings, {'Stapel': 'stapel_liegt_tage',
                                              'Konzept': 'konzept_liegt_tage',
                                              'Idee': 'idee_liegt_tage'}[category])
                    if moved is not None and now - moved > days * 86400:
                        old.append((issue, moved))
        if not project_busy and not broken and fresh_sessions and not error and age <= settings.github_alt_s:
            rank = {'Stapel': 0, 'Konzept': 1, 'Idee': 2}
            possible.sort(key=lambda x: (rank[x[0]], 0 if x[0] == 'Stapel' and
                                         'Dringend' in x[1]['labels'] else 1, x[1]['number']))
            if possible:
                category, issue, moved = possible[0]
                word = {'Stapel': 'start', 'Konzept': 'konzept', 'Idee': 'idee'}[category]
                target = _lead_target(repo, snapshot, session_data, fresh_sessions, word, issue['number'], None)
                next_up.append({'project': name, 'title': issue['title'], 'number': issue['number'],
                                'url': issue['url'], 'pr': None, 'sessions': [], 'moved': moved,
                                'urgent': 'Dringend' in issue['labels'],
                                'kind': {'Stapel': 'Auftrag', 'Konzept': 'Konzept', 'Idee': 'Idee'}[category],
                                'reason': {'Stapel': 'Nächster im Stapel.',
                                           'Konzept': 'Ältestes Konzept, noch nicht geklärt.',
                                           'Idee': 'Älteste Idee.'}[category],
                                'action': '', 'details': [], 'worker': None,
                                'repo': repo, 'target': target, 'goes': _goes(target)})
        if old:
            issue, moved = min(old, key=lambda x: x[1])
            count_old = len(old)
            days = int((now - moved) // 86400)
            reason = ('1 Eintrag liegt lange, seit %d Tagen.' % days if count_old == 1 else
                      '%d Einträge liegen lange, der älteste seit %d Tagen.' % (count_old, days))
            lying.append({'project': name, 'title': issue['title'], 'number': issue['number'],
                          'url': issue['url'], 'pr': None, 'sessions': [], 'moved': moved,
                          'kind': None, 'urgent': False, 'reason': reason, 'action': '',
                          'details': [], 'worker': None})
    needed.sort(key=lambda x: (x[0], x[1]))
    for rows in (looking, running, next_up, lying):
        rows.sort(key=lambda x: x['moved'] if x['moved'] is not None else float('inf'))
    count = len(needed)
    needing = '%d %s dich' % (count, 'Sache braucht' if count == 1 else 'Sachen brauchen')
    if stale:
        headline = 'Mindestens ' + needing if count else 'Nicht alles lesbar, sonst braucht dich nichts'
    else:
        headline = needing if count else 'Gerade braucht dich nichts'
    if loading and count == 0:
        headline = 'Wird gelesen …'
    groups = []
    if needed:
        groups.append({'key': 'gebraucht', 'title': 'Gebraucht', 'rows': [r for _, _, r in needed]})
    if looking:
        groups.append({'key': 'nachsehen', 'title': 'Nachsehen', 'rows': looking})
    if running:
        groups.append({'key': 'laeuft', 'title': 'Läuft', 'rows': running})
    groups.extend(_next_group(next_up + _evaluation_rows(snapshot, settings, now)))
    if lying:
        groups.append({'key': 'liegt', 'title': 'Liegt lange', 'rows': lying})
    notes.extend(_quota_notes(snapshot, settings, now))
    return {'stand': now, 'headline': headline, 'count': count, 'notes': notes,
            'loading': loading, 'groups': groups}
