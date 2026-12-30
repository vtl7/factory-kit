# Kit-Datei: Formatierer und Linter des Projekts lassen sie aus.
# fmt: off
# ruff: noqa
"""Ordnet Claude-Modellen Sitzungen und Kit-Aufrufe zu. Alles bleibt auf diesem Rechner.

Unter ``sitzungen/<Sitzung>/`` neben ``usage.jsonl``, je Agent (``haupt`` oder die ``agent_id``):

- ``<Agent>.json``: ``{"agent": "claude-code", "sitzung": id, "modell": str, "zeit": epoch}``
- ``<Agent>.build.json`` und ``<Agent>.review.json``: ``{"aufruf": str, "modell": str, "zeit": epoch}``,
  nur nach einem Aufruf von ``build.py claude`` oder ``review.py pruefer``

``aufruf`` wird aus geprüften Werten neu zusammengesetzt. Ein Befehl, der das Skript nennt, aber nicht
genau diese Form hat, steht als ``unklar`` da. Nichts sonst aus der Befehlszeile wird gespeichert.
Jede Datei wird als Ganzes ersetzt, deshalb braucht es keine Sperre.
"""

import json
import os
import re
import stat
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import events  # noqa: E402

MAIN = "haupt"
UNCLEAR = "unklar"
MAX_SIZE = 4 * 1024
MAX_AGE_S = 600
# Zwei Agenten mit demselben Aufruf so kurz nacheinander lassen sich nicht sicher trennen.
PARALLEL_S = 60
# Weit gefasst: Skript und Unterbefehl irgendwo im Befehl. '.claude/' und 'claude-fertig' zählen nicht.
MENTION = {
    "build": (re.compile(r"\bbuild\.py\b"), re.compile(r"(?<![\w./-])claude(?![\w./-])")),
    "review": (re.compile(r"\breview\.py\b"), re.compile(r"(?<![\w./-])pruefer(?![\w./-])")),
}
# Nur genau diese Befehle, allein, höchstens mit '2>&1'. Keine Umleitung, Verkettung oder Variable.
_START = r"python3 +(?:[\w.~/-]*/)?fabrik/"
_END = r"(?: +2>&1)?"
EXACT = {
    "build": re.compile(_START + r"build\.py +claude +--issue +(\d{1,9}) +--slice +(\d{1,4}/\d{1,4})"
                        r"( +--eskalation)?" + _END),
    "review": re.compile(_START + r"review\.py +pruefer +--pr +(\d{1,9}) +--id +"
                         r"([0-9a-f]{12}-(?:gesamt|\d{1,4}/\d{1,4})-[0-9a-f]{8})" + _END),
}


def _valid(value):
    return isinstance(value, str) and events.IDENTIFIER.fullmatch(value) is not None


def _folder(session):
    log = os.environ.get("FABRIK_USAGE_LOG") or Path.home() / ".fabrik" / "usage.jsonl"  # wie usage.log_path()
    return Path(log).parent / "sitzungen" / session


def _read(path):
    try:
        if not stat.S_ISREG(path.lstat().st_mode):  # nie eine Pipe öffnen
            return {}
        with path.open("rb") as stream:
            value = json.loads(stream.read(MAX_SIZE).decode("utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def _write(path, value):
    handle, temp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(value, stream)
        os.replace(temp, str(path))
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def _call(command):
    """(script, normalized call or UNCLEAR), or None if the command names neither call."""
    if not isinstance(command, str):
        return None
    for script, parts in MENTION.items():
        if all(part.search(command) for part in parts):
            match = EXACT[script].fullmatch(command.strip())
            if not match:
                return script, UNCLEAR
            if script == "build":
                call = ["build.py", "claude", "--issue", match[1], "--slice", match[2]]
                call += ["--eskalation"] if match[3] else []
            else:
                call = ["review.py", "pruefer", "--pr", match[1], "--id", match[2]]
            return script, " ".join(call)
    return None


def record(data):
    """Merkt das Modell dieses Agenten und, falls der Befehl einer ist, seinen Kit-Aufruf. Wirft nie."""
    try:
        session, agent = data.get("session_id"), data.get("agent_id") or MAIN
        if not _valid(session) or not _valid(agent):
            return
        model = data.get("model")
        if model is not None and not _valid(model):
            model = None
        folder = _folder(session)
        if model is None and not folder.is_dir():
            return  # ältere Claude-Code-Versionen nennen kein Modell
        folder.mkdir(parents=True, exist_ok=True)
        now = time.time()
        known = {"modell": model} if model else {}
        call = _call((data.get("tool_input") or {}).get("command"))
        if call:  # auch ohne Modell: Ein älterer Eintrag eines anderen Agenten darf dann nicht gelten.
            _write(folder / f"{agent}.{call[0]}.json", {"aufruf": call[1], "zeit": now, **known})
        _write(folder / f"{agent}.json", {"agent": "claude-code", "sitzung": session, "zeit": now, **known})
    except Exception:
        return


def lookup(argv_call, subagent_only=False):
    """Modell des Agenten, der genau diesen Aufruf gerade gemacht hat, sonst None. Wirft nie.

    Der Hook läuft unmittelbar vor dem Befehl: Der jüngste Eintrag zum Skript stammt vom Aufrufer.
    """
    try:
        session = os.environ.get("CLAUDE_CODE_SESSION_ID")
        if not _valid(session):
            return None
        script = argv_call[0][:-len(".py")]
        wanted, now, found = " ".join(argv_call), time.time(), []
        for path in _folder(session).glob(f"*.{script}.json"):
            entry = _read(path)
            seen = entry.get("zeit")
            if type(seen) is float and 0 <= now - seen <= MAX_AGE_S:
                found.append((seen, path.name[:-len(f".{script}.json")], entry))
        if not found:
            return None
        newest, agent, entry = max(found, key=lambda item: item[0])
        model = entry.get("modell")
        if entry.get("aufruf") != wanted or (subagent_only and agent == MAIN) or not _valid(model):
            return None
        if any(newest - seen <= PARALLEL_S and other.get("aufruf") == wanted and other.get("modell") != model
               for seen, name, other in found if not (subagent_only and name == MAIN)):
            return None
        return model
    except Exception:
        return None
