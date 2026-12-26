# Kit-Datei: Formatierer und Linter des Projekts lassen sie aus.
# fmt: off
# ruff: noqa
"""Ereignisse ohne Freitext: Formatprüfer und lokaler Puffer.

Das Format beschreibt docs/datensammlung.md im Kit. Der Puffer bleibt auf diesem Rechner.
"""

import fcntl
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fabrik_lib as lib  # noqa: E402

SCHEMA = 1
EVENTS = ("lauf_start", "lauf_ende", "bremse", "schnappschuss", "zuruecksetzen", "gate", "urteil",
          "sitzung")
ROLES = ("bauen", "pruefen", "design", "frei", "budget")
BUILD_STAGES = ("standard", "tief")
DECISIONS = ("warten", "claude", "frei", "gebremst", "unbekannt")
RESULTS = ("gruen", "rot", "ohne_aenderung", "zeitlimit", "abgebrochen", "verworfen",
           *lib.VERDICTS, *DECISIONS)
COUNTERS = ("tokens_eingabe", "tokens_cache", "tokens_ausgabe", "punkte", "punkte_untergrenze",
            "sitzungen", "werkzeugaufrufe", "werkzeugfehler", "abgelehnt")
WINDOWS = ("fenster_5h", "woche")
MAX_NUMBER = 2**53 - 1  # größte Ganzzahl, die jeder JSON-Leser genau liest
REQUIRED = ("schema", "zeit", "ereignis")
# Kein Schrägstrich und kein Leerzeichen: Pfade, Repo-Namen und Sätze passen nicht hinein.
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:\[\]-]{0,63}")
TIMESTAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{6})?[+-]\d\d:\d\d")
SLICE = re.compile(r"([1-9]\d{0,3})/([1-9]\d{0,3})")


def _number(value):
    # Der Vergleich schließt auch NaN und Unendlich aus. math.isfinite() bricht bei riesigen Ganzzahlen ab.
    return type(value) in (int, float) and 0 <= value <= MAX_NUMBER


def _positive(value):
    return type(value) is int and 0 < value <= MAX_NUMBER


def _identifier(value):
    return isinstance(value, str) and IDENTIFIER.fullmatch(value) is not None


def _one_of(values):
    return lambda value: isinstance(value, str) and value in values


def _timestamp(value):
    if not isinstance(value, str) or not TIMESTAMP.fullmatch(value):
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def _slice(value):
    match = SLICE.fullmatch(value) if isinstance(value, str) else None
    return match is not None and int(match[1]) <= int(match[2])


def _counters(value):
    return (isinstance(value, dict) and bool(value)
            and all(key in COUNTERS and _number(number) for key, number in value.items()))


def _quota(value):
    return (isinstance(value, dict) and bool(value)
            and all(name in WINDOWS and isinstance(window, dict) and "prozent" in window
                    and set(window) <= {"prozent", "reset"} and all(map(_number, window.values()))
                    and window["prozent"] <= 100
                    for name, window in value.items()))


FIELDS = {
    "schema": lambda value: type(value) is int and value == SCHEMA,
    "zeit": _timestamp,
    "ereignis": _one_of(EVENTS),
    "projekt": _identifier,
    "issue": _positive,
    "pr": _positive,
    "scheibe": _slice,
    "rolle": _one_of(ROLES),
    "hersteller": _identifier,
    "modell": _identifier,
    "stufe": _one_of(BUILD_STAGES),
    "ergebnis": _one_of(RESULTS),
    "dauer_s": _number,
    "zaehler": _counters,
    "kontingent": _quota,
    "kit_version": _identifier,
}


def check(event):
    """Raise FabrikError unless the event has only known fields with allowed values.

    The message never repeats a value: it may be the free text that must not leak.
    """
    if not isinstance(event, dict):
        raise lib.FabrikError("Ereignis ist keine Zuordnung.")
    if not set(event) <= set(FIELDS):
        raise lib.FabrikError("Ereignis enthält ein unbekanntes Feld.")
    for key in REQUIRED:
        if key not in event:
            raise lib.FabrikError(f"Ereignis ohne Pflichtfeld '{key}'.")
    for key, value in event.items():
        if not FIELDS[key](value):
            raise lib.FabrikError(f"Ereignis mit ungültigem Wert in '{key}'.")


def _result(entry):
    """Map the free text outcome of a usage entry to a fixed value, or None."""
    decision = entry.get("entscheidung")
    if not isinstance(decision, str):
        return None
    if entry.get("ereignis") != "lauf_ende":
        return decision if decision in DECISIONS else None
    match = re.fullmatch(r"Exitcode (-?\d+)", decision)
    if match:
        if match[1] == "0":
            return "gruen"
        return "ohne_aenderung" if match[1] == "8" and entry.get("rolle") == "bauen" else "rot"
    if decision.startswith("verworfen:"):
        return "verworfen"
    return {"Zeitlimit erreicht": "zeitlimit", "abgebrochen": "abgebrochen"}.get(decision)


def from_usage(entry, duration=None, slice_spec=None, version=None):
    """Turn a line of usage.jsonl into a checked event. Whatever does not fit is left out."""
    tokens = entry.get("tokens")
    counters = {f"tokens_{key}": value for key, value in tokens.items()} if isinstance(tokens, dict) else {}
    counters.update({key: entry.get(key) for key in ("punkte", "sitzungen")})
    if entry.get("punkte_untergrenze") is True:
        counters["punkte_untergrenze"] = 1
    quota = {}
    for name in WINDOWS:
        window = entry.get(name)
        if isinstance(window, dict):
            quota[name] = {key: window[key] for key in ("prozent", "reset") if window.get(key) is not None}
    optional = {key: entry.get(key) for key in ("issue", "pr", "rolle", "hersteller", "modell", "stufe")}
    optional.update(
        scheibe=slice_spec, ergebnis=_result(entry), dauer_s=duration, kit_version=version,
        zaehler={key: value for key, value in counters.items() if _counters({key: value})},
        kontingent={key: value for key, value in quota.items() if _quota({key: value})})
    event = {"schema": SCHEMA, "zeit": entry.get("zeit"), "ereignis": entry.get("ereignis")}
    event.update({key: value for key, value in optional.items() if FIELDS[key](value)})
    check(event)
    return event


def enabled(root):
    """False with 'daten: aus'. An unclear setting is an error, so nothing is collected by mistake."""
    if not (Path(root) / lib.CONFIG_PATH).is_file():
        return True
    return switched_on(lib.load_config(root))


def switched_on(config, key="daten"):
    value = config[key]
    if value in ("an", True):
        return True
    if value in ("aus", False):
        return False
    raise lib.FabrikError(f"{lib.CONFIG_PATH}: '{key}' muss 'an' oder 'aus' sein.")


def kit_version():
    folder = Path(__file__).resolve().parent
    for path in (folder / "VERSION", folder.parent / "VERSION"):
        if path.is_file():
            return (path.read_text(encoding="utf-8").split() or [None])[0]
    return None


def buffer_path(base, repo):
    """The folder name keeps projects apart on this machine. It is never part of an event."""
    name = quote(repo, safe="")
    if name.startswith("."):
        name = "%2E" + name[1:]
    return base / "puffer" / name / "ereignisse.jsonl"


def append(path, events):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        stream.write("".join(json.dumps(event, ensure_ascii=False) + "\n" for event in events))


def record(root, base, entry, duration=None, slice_spec=None):
    """Buffer one usage entry. Never raises: collecting data must not stop a build or a review."""
    try:
        if enabled(root):
            event = from_usage(entry, duration, slice_spec, kit_version())
            append(buffer_path(base, entry["repo"]), [event])
    except Exception as exc:
        print(f"Warnung: Ereignis konnte nicht gepuffert werden: {exc}", file=sys.stderr)


def key(event):
    """What makes two events the same."""
    # Dauer und Scheibe stehen nur im Puffer. Ein Vergleich ganzer Zeilen fände Doppel deshalb nicht.
    return event["zeit"], event["ereignis"]


def _parse(lines):
    """Yield one dict per line, None for a broken line."""
    for line in lines.split("\n"):  # not splitlines(): it also breaks at U+2028 inside a string
        if line.strip():
            try:
                entry = json.loads(line)
            except (ValueError, RecursionError):
                entry = None
            yield entry if isinstance(entry, dict) else None


def read_keys(path):
    if not path.is_file():
        return set()
    return {key(event) for event in _parse(path.read_text(encoding="utf-8", errors="replace"))
            if event and isinstance(event.get("zeit"), str) and isinstance(event.get("ereignis"), str)}


def adopt(usage_log, repo, sent=()):
    """Copy the entries of one project from usage.jsonl. Returns (added, known, broken).

    sent holds the keys of events that already left the buffer.
    """
    path = buffer_path(usage_log.parent, repo)
    added, known, broken = [], 0, 0
    if not usage_log.is_file():
        return 0, 0, 0
    with usage_log.open(encoding="utf-8", errors="replace") as stream:
        # usage.log() puffert unter derselben Sperre. So entsteht kein Doppel neben einem laufenden Bau.
        fcntl.flock(stream, fcntl.LOCK_EX)
        seen = read_keys(path) | set(sent)
        for entry in _parse(stream.read()):
            if entry is None:
                broken += 1
                continue
            if entry.get("repo") != repo:
                continue
            try:
                event = from_usage(entry)
            except lib.FabrikError:
                broken += 1
                continue
            if key(event) in seen:
                known += 1
                continue
            seen.add(key(event))
            added.append(event)
        if added:
            append(path, added)
    return len(added), known, broken
