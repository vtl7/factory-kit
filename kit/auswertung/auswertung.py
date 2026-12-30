"""Lesende Auswertung des privaten Daten-Repos."""
import json
import math
import os
import re
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'fabrik'))
import daten
import events
import snapshots
import fabrik_lib as lib
import usage

WORTHWHILE_JOBS = 10

METRICS = ('runden', 'eingriffe', 'schaden', 'dauer', 'verbrauch')
PARTS = ('auftrag', 'bauen', 'pruefen', 'abnahme', 'gate', 'risiko', 'stufen_hook',
         'ci', 'daten', 'lagebild', 'auswertung', 'partner', 'projektregeln', 'projekteinstellung')


def check_entry(data):
    valid = (isinstance(data, dict) and set(data) == {'schema', 'zeit', 'vorschlaege'}
             and type(data['schema']) is int and data['schema'] == 1
             and events._timestamp(data['zeit']) and isinstance(data['vorschlaege'], list)
             and len(data['vorschlaege']) <= 3)
    if valid:
        for row in data['vorschlaege']:
            if not isinstance(row, dict) or not {'kennzahl', 'teil', 'ziel', 'entscheidung'} <= set(row) <= {'kennzahl', 'teil', 'ziel', 'entscheidung', 'issue'}:
                valid = False
                break
            if (not isinstance(row['kennzahl'], str) or row['kennzahl'] not in METRICS or not isinstance(row['teil'], str) or row['teil'] not in PARTS
                    or not (events._identifier(row['ziel']) or row['ziel'] in ('kit', 'rechner'))
                    or not isinstance(row['entscheidung'], str) or row['entscheidung'] not in ('angenommen', 'abgelehnt')
                    or ('issue' in row and not events._positive(row['issue']))):
                valid = False
                break
    if not valid:
        raise lib.FabrikError('Auswertungseintrag mit unbekanntem Feld oder ungültigem Wert.')


def stamp(value):
    return datetime.fromisoformat(value)


def merge_snapshots(rows):
    issues, prs = {}, {}
    for row in rows:
        issues.update((item['nummer'], item) for item in row['issues'])
        prs.update((item['nummer'], item) for item in row['prs'])
    return issues, prs


def load(limit=daten.MANUAL_LIMIT_S, wait=True):
    settings = daten.load_settings()
    if not settings:
        raise lib.FabrikError('Kein Daten-Repo eingerichtet. Erst fabrik daten einrichten ausführen.')
    store = daten.Store(settings[0], limit)
    with daten.store_lock(wait) as locked:
        if not locked:
            return None
        if not store.sync():
            raise lib.FabrikError('Das Daten-Repo ist leer. Erst fabrik daten einrichten ausführen.')
        store.check_schema()
        projects = store.projects()
        data = {'projects': projects, 'snapshots': {}, 'events': {}, 'entries': [], 'invalid': 0}
        for project in projects:
            rows = []
            for path in sorted((store.clone / 'github' / project).glob('*.json')):
                try:
                    row = json.loads(path.read_text(encoding='utf-8'))
                    snapshots.check(row)
                    if row['projekt'] != project:
                        raise lib.FabrikError('Abzug gehört zu einem anderen Projekt.')
                    rows.append(row)
                except (ValueError, OSError, RecursionError, lib.FabrikError):
                    data['invalid'] += 1
            data['snapshots'][project] = rows
            seen, gathered = set(), []
            for path in sorted((store.clone / 'ereignisse' / project).glob('*/*.jsonl')):
                try:
                    lines = path.read_text(encoding='utf-8').splitlines()
                except (ValueError, OSError):
                    data['invalid'] += 1
                    continue
                for line in lines:
                    try:
                        row = json.loads(line)
                        events.check(row)
                        if row.get('projekt') != project:
                            raise lib.FabrikError('Ereignis gehört zu einem anderen Projekt.')
                        key = events.key(row)
                        if key not in seen:
                            gathered.append(row)
                            seen.add(key)
                    except (ValueError, RecursionError, lib.FabrikError):
                        data['invalid'] += 1
            data['events'][project] = gathered
        for path in sorted((store.clone / 'auswertungen').glob('*.json')):
            try:
                row = json.loads(path.read_text(encoding='utf-8'))
                check_entry(row)
                data['entries'].append((path.stem, row))
            except (ValueError, OSError, RecursionError, lib.FabrikError):
                data['invalid'] += 1
    return data


def _team(rows, role, extras):
    found = {(r['hersteller'], r.get('modell'), r.get('stufe')) for r in rows
             if r.get('rolle') == role and r.get('ereignis') in ('lauf_start', 'lauf_ende') and 'hersteller' in r}
    found.update((name, None, None) for name in extras if not any(item[0] == name for item in found))
    # Ohne Modell zählt ein Lauf nicht extra, wenn ein Lauf derselben Stufe (oder ohne Stufe) das Modell nennt.
    found = {item for item in found if item[1] or not any(
        other[1] and other[0] == item[0] and (other[2] == item[2] or not item[2] or not other[2]) for other in found)}
    names = sorted(' '.join(filter(None, (maker, model if model else '(Modell unbekannt)', stage)))
                   for maker, model, stage in found)
    return names, {item[0] for item in found}


def orders(project, issues, prs, rows):
    result = []
    for number, issue in issues.items():
        related = [pr for pr in prs.values() if number in pr.get('issues', [])]
        if not issue.get('geschlossen') or not related:
            continue
        numbers = {pr['nummer'] for pr in related}
        own = [r for r in rows if r.get('issue') == number or r.get('pr') in numbers]
        active = [pr for pr in related if not pr.get('revert')]
        verdicts = [v for pr in active for v in pr.get('urteile', [])]
        rounds = sum(v['urteil'] in ('CHANGES', 'ESCALATE') for v in verdicts) if verdicts else None
        reasons = []
        labels = issue.get('labels', [])
        if lib.LABEL_STUCK in labels or rounds is not None and rounds >= 3:
            reasons.append('Festgefahren')
        if lib.LABEL_INCIDENT in labels:
            reasons.append('Vorfall')
        if any(pr.get('gemergt') and pr.get('revert_von') in numbers for pr in prs.values()):
            reasons.append('Rücknahme')
        starts = [stamp(r['zeit']) for r in own if r.get('ereignis') == 'lauf_start' and r.get('rolle') == 'bauen' and r.get('issue') == number]
        build_start = min(starts) if starts else None
        merges = [stamp(pr['gemergt']) for pr in active if pr.get('gemergt')]
        merged = max(merges) if merges else None
        duration = (merged - build_start).total_seconds() if build_start and merged and merged >= build_start else None
        builders, build_names = _team(own, 'bauen', [name for pr in related for name in pr.get('gebaut_von', [])])
        reviewers, review_names = _team(own, 'pruefen', [v['pruefer'] for v in verdicts if 'pruefer' in v])
        if lib.LABEL_CLAUDE_ONLY in labels:
            kind = 'allein'
        elif not build_names or not review_names:
            kind = 'unbekannt'
        elif review_names <= build_names:
            kind = 'allein'
        elif review_names.isdisjoint(build_names):
            kind = 'über Kreuz'
        else:
            kind = 'gemischt'
        captured = any(r['ereignis'] in ('lauf_start', 'lauf_ende', 'bremse') for r in own)
        partner = lambda r: r.get('hersteller') not in ('claude', 'kit')
        pstarts = sum(r['ereignis'] == 'lauf_start' and partner(r) for r in own)
        ends = [r for r in own if r['ereignis'] == 'lauf_ende' and partner(r)]
        # Was GitHub über den Partner weiß, muss in den Läufen vorkommen, sonst ist der Verbrauch unbekannt.
        built = {r.get('hersteller') for r in ends if r.get('rolle') == 'bauen'}
        missing = any(name not in built and name != 'claude' for pr in related for name in pr.get('gebaut_von', []))
        judged = sum(v.get('pruefer', 'claude') != 'claude' for v in verdicts)
        reviewed = sum(r.get('rolle') == 'pruefen' for r in ends)
        ran = any(r['ereignis'] in ('lauf_start', 'lauf_ende') for r in own)
        complete = ran and not missing and judged <= reviewed and pstarts <= len(ends)
        def total(key):
            return sum(r['zaehler'][key] for r in ends) if complete and all(key in r.get('zaehler', {}) for r in ends) else None
        result.append({'project': project, 'number': number, 'issue': issue, 'prs': related,
                       'rounds': rounds, 'intervention': bool(issue.get('eingriffe')), 'damage': reasons,
                       'build_start': build_start, 'merged': merged, 'duration': duration,
                       'size': issue.get('groesse', '?'), 'stage': lib.stage_max(issue.get('stufe'), *(p.get('stufe') for p in related)) or '?',
                       'kind': kind, 'team': 'baut %s; prüft %s; %s' % (' + '.join(builders) or 'unbekannt', ' + '.join(reviewers) or 'unbekannt', kind),
                       'points': total('punkte'), 'tokens_out': total('tokens_ausgabe'),
                       'lower': any(r.get('zaehler', {}).get('punkte_untergrenze') for r in ends),
                       'halts': sum(r['ereignis'] == 'bremse' for r in own) if captured else None,
                       'pr_start': min((stamp(p['angelegt']) for p in related), default=None), 'events': own})
    return result


def wilson(k, n):
    if not n:
        return 0, 0
    z2 = 1.96 ** 2
    center = (k / n + z2 / (2 * n)) / (1 + z2 / n)
    half = 1.96 * math.sqrt((k / n) * (1 - k / n) / n + z2 / (4 * n * n)) / (1 + z2 / n)
    return max(0, center - half), min(1, center + half)


def compare(k1, n1, k2, n2):
    if min(n1, n2) < 5:
        return None
    a, b = wilson(k1, n1), wilson(k2, n2)
    d = k2 / n2 - k1 / n1
    lo = d - math.sqrt((a[1] - k1 / n1) ** 2 + (k2 / n2 - b[0]) ** 2)
    hi = d + math.sqrt((k1 / n1 - a[0]) ** 2 + (b[1] - k2 / n2) ** 2)
    return 'höher' if lo > 0 else 'niedriger' if hi < 0 else None


def share(k, n):
    if not n:
        return 'unbekannt (0 Fälle)'
    lo, hi = wilson(k, n)
    return '%d/%d = %d %% (%d–%d %%)' % (k, n, round(100 * k / n), round(100 * lo), round(100 * hi))


def number(value):
    """German decimal comma, at most two decimals."""
    return ('%.2f' % value).rstrip('0').rstrip('.').replace('.', ',')


def median(values, unit=''):
    if not values:
        return 'unbekannt (0 Fälle)'
    value = statistics.median(values)
    return 'Median %s%s (n=%d)' % (number(value), (' ' + unit) if unit else '', len(values))


def _points(group):
    known = [o for o in group if o['points'] is not None]
    lower = sum(o['lower'] for o in known)
    return median([o['points'] for o in known], 'Punkte') + ('; davon %d nur Untergrenze' % lower if lower else '')


def _duration(values):
    values = [o['duration'] for o in values if o['duration'] is not None]
    if not values:
        return median([])
    unit, divisor = ('Stunden', 3600) if statistics.median(values) < 48 * 3600 else ('Tage', 86400)
    return median([v / divisor for v in values], unit)


def _metric(values, name):
    if name == 'runden':
        known = [o for o in values if o['rounds'] is not None]
        text = share(sum(o['rounds'] == 0 for o in known), len(known))
        avg = statistics.mean(o['rounds'] for o in known) if known else None
        return text + ('; %d unbekannt' % (len(values)-len(known)) if len(values) != len(known) else '') + ('; Ø %s Runden (n=%d)' % (number(avg), len(known)) if known else '')
    if name == 'eingriffe':
        return share(sum(not o['intervention'] for o in values), len(values))
    if name == 'schaden':
        return share(sum(bool(o['damage']) for o in values), len(values))
    if name == 'dauer':
        return _duration(values) + ('; %d unbekannt' % sum(o['duration'] is None for o in values) if any(o['duration'] is None for o in values) else '')
    known = [o for o in values if o['halts'] is not None]
    points_unknown = sum(o['points'] is None for o in values)
    return (_points(values) + ('; %d Punkte unbekannt' % points_unknown if points_unknown else '')
            + '; Halt: ' + share(sum(o['halts'] > 0 for o in known), len(known))
            + ('; %d Halt unbekannt' % (len(values) - len(known)) if len(known) != len(values) else ''))


def _judgment(before, after, name):
    if name in ('dauer', 'verbrauch'):
        return 'nur Median' if name == 'dauer' else 'nur Werte'
    def counts(rows):
        if name == 'runden':
            rows = [o for o in rows if o['rounds'] is not None]
            return sum(o['rounds'] == 0 for o in rows), len(rows)
        if name == 'eingriffe':
            return sum(not o['intervention'] for o in rows), len(rows)
        return sum(bool(o['damage']) for o in rows), len(rows)
    direction = compare(*counts(before), *counts(after))
    if direction is None:
        return 'nicht zu unterscheiden'
    return 'besser' if (direction == 'höher') == (name != 'schaden') else 'schlechter'


def _mix(values):
    sizes = ', '.join('%s:%d' % (s, sum(o['size'] == s for o in values)) for s in ('S', 'M', 'L', '?'))
    stages = ', '.join('%s:%d' % (s, sum(o['stage'] == s for o in values)) for s in (*lib.STAGES, '?'))
    return sizes + '; ' + stages


def _table(headers, rows):
    return '\n'.join(['| ' + ' | '.join(headers) + ' |', '| ' + ' | '.join('---' for _ in headers) + ' |']
                     + ['| ' + ' | '.join(map(str, row)) + ' |' for row in rows])


def _split(values, cut, exclude=None):
    before, after, unknown = [], [], 0
    for order in values:
        if exclude == (order['project'], order['number']):
            continue
        at = order['build_start']
        if at is None:
            if order['pr_start'] and order['pr_start'] < cut:
                before.append(order)
            else:
                unknown += 1
        elif at < cut:
            before.append(order)
        else:
            after.append(order)
    return before, after, unknown


def _all_orders(data):
    all_orders, issues_by_project = [], {}
    for project in data['projects']:
        issues, prs = merge_snapshots(data['snapshots'].get(project, []))
        issues_by_project[project] = issues
        all_orders.extend(orders(project, issues, prs, data['events'].get(project, [])))
    return all_orders, issues_by_project


def _recent_orders(data, all_orders=None):
    if all_orders is None:
        all_orders, _ = _all_orders(data)
    last = max((stamp(row['zeit']) for _, row in data['entries']), default=None)
    return [o for o in all_orders if last is None or stamp(o['issue']['geschlossen']) > last], last


def closed_jobs_since_last_evaluation(limit=daten.AUTO_LIMIT_S):
    if not daten.load_settings():
        return None
    try:
        data = load(limit, wait=False)
    except lib.FabrikError as exc:
        if 'leer' in str(exc):
            return None
        raise
    return len(_recent_orders(data)[0]) if data is not None else None


def report(data, kit_repo=None):
    projects = data['projects']
    snapshots_by_project = data['snapshots']
    entries = sorted(data['entries'], key=lambda item: stamp(item[1]['zeit']))
    all_orders, issues_by_project = _all_orders(data)
    recent, last = _recent_orders(data, all_orders)
    lines = ['# Auswertung', '', '%d abgeschlossene Aufträge; seit der letzten Auswertung (%s): %d.' % (
        len(all_orders), last.date().isoformat() if last else 'noch keine Auswertung', len(recent))]
    for project in projects:
        rows = snapshots_by_project.get(project, [])
        lines.append('%s: Stand %s.' % (project, rows[-1]['stand'] if rows else 'kein Abzug'))
    if data['invalid']:
        lines.append('%d ungültige Dateien oder Zeilen übersprungen.' % data['invalid'])
    lines += ['', '## Frühere Vorschläge', '']
    proposal_rows = []
    open_rows = []
    for name, entry in entries:
        for index, proposal in enumerate(entry['vorschlaege'], 1):
            target = proposal['ziel']
            issue_number = proposal.get('issue')
            if proposal['entscheidung'] == 'angenommen' and target != 'rechner' and issue_number is None:
                open_rows.append((name, index, 'fabrik auswertung nachtragen %s --vorschlag %d --issue N' % (name, index)))
            status, cut = None, None
            if proposal['entscheidung'] == 'abgelehnt':
                status = 'abgelehnt'
            elif target == 'rechner':
                cut = stamp(entry['zeit'])
            elif issue_number is None:
                status = 'Issue-Nummer fehlt'
            else:
                project = target if target != 'kit' else next((p for p, row in projects.items() if row.get('repo') == kit_repo), None)
                found = issues_by_project.get(project, {}).get(issue_number)
                if found is None:
                    status = 'Umsetzung unbekannt'
                elif not found.get('geschlossen'):
                    status = 'noch nicht umgesetzt'
                else:
                    cut = stamp(found['geschlossen'])
            before = after = []
            unknown = 0
            if cut:
                scope = [o for o in all_orders if target in ('kit', 'rechner') or o['project'] == target]
                before, after, unknown = _split(scope, cut, (project, issue_number) if target != 'rechner' else None)
                judgment = _judgment(before, after, proposal['kennzahl'])
                status = {'besser': 'geholfen', 'schlechter': 'nicht geholfen'}.get(judgment, judgment)
            proposal_rows.append((entry['zeit'][:10], proposal['kennzahl'], proposal['teil'], target,
                                  proposal['entscheidung'], issue_number if issue_number is not None else '–',
                                  _metric(before, proposal['kennzahl']) if cut else '–',
                                  _metric(after, proposal['kennzahl']) if cut else '–',
                                  (_mix(before) + ' / ' + _mix(after) + ('; %d nicht zuzuordnen' % unknown if unknown else '')) if cut else '–', status))
    if proposal_rows:
        lines.append(_table(('Datum', 'Kennzahl', 'Teil', 'Ziel', 'Entscheidung', 'Issue', 'Vorher', 'Nachher', 'Mischung vorher/nachher', 'Urteil'), proposal_rows))
    else:
        lines.append('Keine.')
    if not all_orders:
        lines += ['', 'Noch keine abgeschlossenen Aufträge.']
    else:
        lines += ['', '## Kennzahlen', '']
        groups = [('Alle', all_orders), ('Seit letzter Auswertung', recent)]
        groups += sorted(((team, [o for o in all_orders if o['team'] == team]) for team in {o['team'] for o in all_orders}),
                         key=lambda row: (-len(row[1]), row[0]))
        def avg_rounds(group):
            values = [o['rounds'] for o in group if o['rounds'] is not None]
            return ('Ø %s (n=%d)' % (number(statistics.mean(values)), len(values))) if values else 'unbekannt (0 Fälle)'
        lines.append(_table(('Aufstellung', 'Aufträge', 'ohne Runde', 'Ø Runden', 'ohne Eingriff', 'mit Schaden', 'Dauer (Median)'),
                            [(name, len(group), _metric(group, 'runden').split('; Ø')[0], avg_rounds(group), _metric(group, 'eingriffe'), _metric(group, 'schaden'), _metric(group, 'dauer')) for name, group in groups]))
        lines.append('')
        second = []
        for name, group in groups:
            points = [o['points'] for o in group if o['points'] is not None]
            tokens = [o['tokens_out'] for o in group if o['tokens_out'] is not None]
            known = [o for o in group if o['halts'] is not None]
            second.append((name, _points(group),
                           median(tokens), share(sum(o['halts'] > 0 for o in known), len(known)),
                           sum(o['halts'] for o in known) if known else 'unbekannt', 'Punkte %d, Tokens %d, Halt %d' % (len(group)-len(points), len(group)-len(tokens), len(group)-len(known))))
        lines.append(_table(('Aufstellung', 'Partnerpunkte je Auftrag', 'Ausgabe-Tokens', 'Aufträge mit Halt', 'Halte gesamt', 'unbekannt'), second))
        lines += ['', _table(('Aufstellung', 'Größe', 'Stufe'), [(name, _mix(group).split('; ')[0], _mix(group).split('; ')[1]) for name, group in groups]),
                  '', 'Anhaltspunkt, keine Rangliste. Eingriffe zählen nur, soweit als Kommentar „Eingriff:“ festgehalten; vor Kit 0.7.0 gab es diese Kommentare nicht.',
                  '', '## Wechsel der Aufstellung', '']
        appearances = {}
        for project, rows in data['events'].items():
            for row in rows:
                if row.get('modell') and row.get('rolle') in ('bauen', 'pruefen') and row.get('hersteller'):
                    appearances.setdefault((row['rolle'], row['hersteller'], row.get('stufe')), []).append(row)
        changes = []
        for key, rows in appearances.items():
            seen = set()
            old = None
            for row in sorted(rows, key=lambda r: stamp(r['zeit'])):
                model = row['modell']
                if model not in seen and old is not None:
                    changes.append((stamp(row['zeit']), key, old, model))
                seen.add(model)
                old = model
        if changes:
            changed_rows = []
            for cut, key, old, new in sorted(changes, reverse=True)[:3]:
                def assignment(order):
                    matching = [row for row in order['events'] if row.get('rolle') == key[0]
                                and row.get('hersteller') == key[1] and row.get('stufe') == key[2]
                                and row.get('modell')]
                    return (min(stamp(row['zeit']) for row in matching), {row['modell'] for row in matching}) if matching else (None, set())
                before = [order for order in all_orders if assignment(order)[1] == {old} and assignment(order)[0] < cut]
                after = [order for order in all_orders if assignment(order)[1] == {new} and assignment(order)[0] >= cut]
                unknown = len(all_orders) - len(before) - len(after)
                changed_rows.append((cut.date(), ' / '.join(filter(None, key)), old + ' -> ' + new,
                                     *(_metric(before, m) + ' / ' + _metric(after, m) + ' / ' + _judgment(before, after, m) for m in ('runden', 'eingriffe', 'schaden')),
                                     _metric(before, 'dauer') + ' / ' + _metric(after, 'dauer'), _mix(before) + ' / ' + _mix(after), unknown))
            if len(changes) > 3:
                lines.append('%d ältere Wechsel nicht gezeigt.' % (len(changes) - 3))
            lines.append(_table(('Schnitt', 'Rolle / Hersteller / Stufe', 'Wechsel', 'ohne Runde', 'ohne Eingriff', 'Schaden', 'Dauer', 'Mischung', 'nicht zuzuordnen'), changed_rows))
        else:
            lines.append('Keine.')
        lines += ['', '## Auffällige Aufträge', '']
        durations = [o['duration'] for o in all_orders if o['duration'] is not None]
        limit = 2 * statistics.median(durations) if len(durations) >= 5 else None
        unusual = []
        for order in sorted(recent, key=lambda o: o['issue']['geschlossen'], reverse=True):
            reasons = []
            if order['rounds'] is not None and order['rounds'] >= 2:
                reasons.append('≥2 Runden (%d)' % order['rounds'])
            if order['intervention']:
                reasons.append('Eingriff')
            reasons += order['damage']
            if order['halts'] and order['halts'] > 0:
                reasons.append('Halt am Limit')
            if order['merged'] is None:
                reasons.append('ohne Merge geschlossen')
            if limit is not None and order['duration'] is not None and order['duration'] > limit:
                reasons.append('Dauer über dem Doppelten des Medians')
            if reasons:
                unusual.append('%s #%d: %s' % (order['project'], order['number'], ', '.join(reasons)))
        lines += unusual[:20] or ['Keine.']
        if len(unusual) > 20:
            lines.append('und %d weitere' % (len(unusual)-20))
    if open_rows:
        lines += ['', '## Offen', '', _table(('Eintrag', 'Vorschlag', 'Befehl'), open_rows)]
    return '\n'.join(map(str, lines)).rstrip() + '\n'


def add_entry(proposals, now=None):
    now = now or datetime.now(timezone.utc)
    entry = {'schema': 1, 'zeit': now.isoformat(), 'vorschlaege': proposals}
    check_entry(entry)
    settings = daten.load_settings()
    if not settings:
        raise lib.FabrikError('Kein Daten-Repo eingerichtet.')
    store = daten.Store(settings[0], daten.MANUAL_LIMIT_S)
    def change():
        projects = store.projects()
        if any(row['ziel'] not in ('kit', 'rechner') and row['ziel'] not in projects for row in proposals):
            raise lib.FabrikError('Unbekannte Projektkennung.')
        folder = store.clone / 'auswertungen'
        folder.mkdir(exist_ok=True)
        base = now.astimezone(timezone.utc).strftime('%Y-%m-%dT%H%M%SZ')
        name = base
        suffix = 2
        while (folder / (name + '.json')).exists():
            name = '%s-%d' % (base, suffix)
            suffix += 1
        (folder / (name + '.json')).write_text(json.dumps(entry, ensure_ascii=False) + '\n', encoding='utf-8')
        return name
    with daten.store_lock(True):
        return store.publish(change, 'Auswertung')


def add_issue(name, index, issue):
    if not isinstance(name, str) or not re.fullmatch(r'[0-9TZ-]+', name):
        raise lib.FabrikError('Ungültiger Eintragsname.')
    if type(index) is not int or index < 1 or not events._positive(issue):
        raise lib.FabrikError('Ungültige Nummer.')
    settings = daten.load_settings()
    if not settings:
        raise lib.FabrikError('Kein Daten-Repo eingerichtet.')
    store = daten.Store(settings[0], daten.MANUAL_LIMIT_S)
    def change():
        path = store.clone / 'auswertungen' / (name + '.json')
        entry = json.loads(path.read_text(encoding='utf-8'))
        check_entry(entry)
        if index > len(entry['vorschlaege']):
            raise lib.FabrikError('Vorschlag nicht vorhanden.')
        proposal = entry['vorschlaege'][index - 1]
        if proposal['entscheidung'] != 'angenommen' or ('issue' in proposal and proposal['issue'] != issue):
            raise lib.FabrikError('Issue kann nicht nachgetragen werden.')
        if proposal.get('issue') == issue:
            return name
        proposal['issue'] = issue
        check_entry(entry)
        path.write_text(json.dumps(entry, ensure_ascii=False) + '\n', encoding='utf-8')
        return name
    with daten.store_lock(True):
        return store.publish(change, 'Auswertung')


def check_words(text, kit_root):
    root = Path(kit_root)
    words = [word.strip() for word in os.environ.get('FABRIK_PRIVATE_WORDS', '').split(',') if word.strip()]
    folders = [root]
    code, out, _ = lib.run(['git', 'rev-parse', '--path-format=absolute', '--git-common-dir'], cwd=root)
    if code == 0:
        main = Path(out.strip()).parent
        if main != root:
            folders.append(main)
    for folder in folders:
        path = folder / '.fabrik-private-words'
        if path.is_file():
            words.extend(line.strip() for line in path.read_text(encoding='utf-8').splitlines()
                         if line.strip() and not line.lstrip().startswith('#'))
    if not words:
        raise lib.FabrikError('Private Begriffe nicht geprüft: keine Wortliste vorhanden.')
    patterns = [(word, re.compile(re.escape(word), re.I)) for word in words]
    settings = daten.load_settings()
    if settings:
        store = daten.Store(settings[0], daten.AUTO_LIMIT_S)
        path = store.clone / 'projekte.yml'
        if not path.is_file():  # ohne Projektliste gilt der Text nicht als geprüft
            with daten.store_lock(True):
                store.sync()
            if not path.is_file():
                raise lib.FabrikError('Private Begriffe nicht geprüft: Die Projekte aus dem Daten-Repo fehlen.')
        own_repo = usage.repository_name(root)
        # Konto und Name des Kits sind öffentlich, auch wenn andere Projekte unter demselben Konto liegen.
        public = {word.casefold() for word in (own_repo, *own_repo.split('/'))}
        for key, project in store.projects().items():
            repo = project['repo']
            if repo == own_repo:
                continue
            for word in (key, repo, *repo.split('/')):
                if word.casefold() in public:
                    continue
                patterns.append((word, re.compile(r'(?<!\w)' + re.escape(word) + r'(?!\w)', re.I)))
    return [(number, word) for number, line in enumerate(text.splitlines(), 1)
            for word, pattern in patterns if pattern.search(line)]


def _proposal(text):
    parts = text.split(',')
    values = {}
    for part in parts:
        if '=' not in part:
            raise lib.FabrikError('Vorschlag hat ein ungültiges Feld.')
        key, value = part.split('=', 1)
        if key in values or key not in ('kennzahl', 'teil', 'ziel', 'entscheidung', 'issue'):
            raise lib.FabrikError('Vorschlag hat ein unbekanntes oder doppeltes Feld.')
        values[key] = value
    if 'issue' in values:
        try:
            values['issue'] = int(values['issue'])
        except ValueError:
            raise lib.FabrikError('Ungültige Issue-Nummer.')
    return values


def add_commands(parser):
    sub = parser.add_subparsers(dest='auswertung_cmd')
    enter = sub.add_parser('eintragen', help='Auswertung im privaten Daten-Repo festhalten')
    group = enter.add_mutually_exclusive_group(required=True)
    group.add_argument('--vorschlag', action='append', metavar='FELDER',
                       help='kennzahl=' + '|'.join(METRICS) + '; teil=' + '|'.join(PARTS)
                       + '; ziel=kit|rechner|Projektkennung; entscheidung=angenommen|abgelehnt; issue=N')
    group.add_argument('--keine-vorschlaege', action='store_true', help='Auswertung ohne Vorschlag')
    update = sub.add_parser('nachtragen', help='Issue-Nummer nachtragen')
    update.add_argument('name')
    update.add_argument('--vorschlag', type=int, required=True)
    update.add_argument('--issue', type=int, required=True)
    check = sub.add_parser('wortpruefung', help='Text auf private Begriffe prüfen')
    check.add_argument('datei')


def execute(args, kit_root):
    try:
        if args.auswertung_cmd is None:
            print(report(load(), kit_repo=usage.repository_name(kit_root)), end='')
        elif args.auswertung_cmd == 'eintragen':
            proposals = [_proposal(value) for value in (args.vorschlag or [])]
            print('Festgehalten: ' + add_entry(proposals))
        elif args.auswertung_cmd == 'nachtragen':
            add_issue(args.name, args.vorschlag, args.issue)
            print('Issue nachgetragen.')
        else:
            content = sys.stdin.read() if args.datei == '-' else Path(args.datei).read_text(encoding='utf-8')
            found = check_words(content, kit_root)
            if found:
                for number, word in found:
                    print('Zeile %d: %s' % (number, word))
                return 1
            print('Keine privaten Begriffe gefunden. Das ersetzt nicht den Blick des Product Owners.')
        return 0
    except (lib.FabrikError, OSError, ValueError) as exc:
        print('Auswertung: %s' % exc)
        return 2
