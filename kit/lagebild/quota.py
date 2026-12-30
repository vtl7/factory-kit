"""Kontingenthalte aus dem lokalen Nutzungsprotokoll."""
import json
import math
from datetime import datetime
from pathlib import Path


def read(path, limit=2 * 1024 * 1024):
    try:
        with Path(path).open('rb') as stream:
            size = stream.seek(0, 2)
            stream.seek(max(0, size - limit))
            if size > limit:
                stream.readline()
            lines = stream.read().split(b'\n')
    except OSError:
        return []
    found = []
    for line in lines:
        try:
            row = json.loads(line)
            if (isinstance(row, dict) and _time(row.get('zeit')) is not None and
                    all(row.get(key) is None or isinstance(row[key], str)
                        for key in ('ereignis', 'hersteller', 'rolle', 'repo', 'entscheidung', 'grund')) and
                    (row.get('issue') is None or type(row['issue']) is int)):
                found.append(row)
        except (ValueError, UnicodeError, TypeError):
            continue
    return found


def _time(value):
    try:
        return datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None


def _window(row, name):
    value = row.get(name)
    if not isinstance(value, dict):
        return None
    percent, reset = value.get('prozent'), value.get('reset')
    if (isinstance(percent, bool) or not isinstance(percent, (int, float)) or
            isinstance(reset, bool) or not isinstance(reset, (int, float)) or
            not math.isfinite(percent) or not math.isfinite(reset)):
        return None
    return percent, reset


def _until(row):
    week = _window(row, 'woche')
    if row['hersteller'] == 'claude' and row.get('entscheidung') == 'gebremst':
        if week is None:
            return None
        percent, reset = week
        return reset if percent >= 70 else reset - 7 * 86400 * (1 - (percent - 10) / 100)
    # Das Kit hält den Partner nur am 5-Stunden-Fenster. Die Woche zählt erst, wenn er selbst ein Limit
    # gemeldet hat und sie voll ist, sonst stünde der Halt Tage zu lang da.
    five = _window(row, 'fenster_5h')
    five_full = five is not None and five[0] >= 90
    if ('Nutzungslimit erreicht' in (row.get('grund') or '') and week is not None
            and week[0] >= (99 if five_full else 90)):
        return max(week[1], five[1]) if five_full else week[1]
    return five[1] if five is not None else None


def halts(entries, now):
    timed = []
    for row in entries:
        if not isinstance(row, dict) or not isinstance(row.get('hersteller'), str):
            continue
        at = _time(row.get('zeit'))
        if at is not None:
            timed.append((at, row))
    active = {}
    for at, row in sorted(timed, key=lambda item: item[0]):
        service = row['hersteller']
        if service in ('', 'kit'):
            continue
        for name in list(active):
            if active[name]['until'] <= at:
                del active[name]
        decision, event = row.get('entscheidung'), row.get('ereignis')
        job = (row.get('repo'), row.get('issue'))
        if (event == 'lauf_start' and decision == 'starten') or (event == 'bremse' and decision == 'claude'):
            for halt in active.values():
                halt['waiting'].discard(job)
        if decision == 'frei' or (service != 'claude' and event == 'lauf_start' and decision == 'starten'):
            active.pop(service, None)
        if event == 'bremse' and decision in ('warten', 'gebremst'):
            until = _until(row)
            if until is None or until <= at:
                continue
            if service not in active:
                active[service] = {'service': service, 'until': until, 'at': at, 'waiting': set()}
            else:
                active[service].update(until=until, at=at)
            if decision == 'warten' and isinstance(job[0], str) and job[0] and isinstance(job[1], int):
                active[service]['waiting'].add(job)
    return [{**halt, 'waiting': sorted(halt['waiting'])} for name, halt in sorted(active.items())
            if halt['until'] > now]
