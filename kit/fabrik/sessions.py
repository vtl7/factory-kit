#!/usr/bin/env python3
# Kit-Datei: Formatierer und Linter des Projekts lassen sie aus.
# fmt: off
# ruff: noqa
"""Ordnet Claude-Modellen Sitzungen und Kit-Aufrufe zu.

Unter ``sitzungen/<session_id>.json`` liegt je Sitzung ein schlichtes JSON-Objekt:
``{"agent": "claude-code", "sitzung": id, "agenten": {key: {"modell": str,
"zeit": epoch, "aufruf": str}}}``. ``aufruf`` ist optional und enthält nur
zugelassene, normalisierte Kit-Aufrufe. Ein Dashboard kann damit Sitzungen
und Modelle ohne weitere Protokolle zuordnen.
"""

import fcntl
import json
import os
import re
import shlex
import stat
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import events  # noqa: E402

IDENTIFIER = events.IDENTIFIER
MAX_SIZE = 64 * 1024
OPERATORS = {"&&", "||", ";", "|", "&", ">", ">>", "<", "2>", "2>&1", "\n"}
SCRIPT = re.compile(r"(?:^|/)fabrik/(build|review)\.py$")


def _valid(value):
    return isinstance(value, str) and IDENTIFIER.fullmatch(value) is not None


def _folder():
    return Path(os.environ.get("FABRIK_USAGE_LOG") or Path.home() / ".fabrik" / "usage.jsonl").parent / "sitzungen"


def _path(session):
    return _folder() / (session + ".json")


def _read(path):
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size >= MAX_SIZE:
            return {}
        fd = os.open(str(path), os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size >= MAX_SIZE:
                return {}
            raw = stream.read(MAX_SIZE)
        if len(raw) >= MAX_SIZE:
            return {}
        value = json.loads(raw.decode("utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, UnicodeError, TypeError):
        return {}


def _call(command):
    if not isinstance(command, str):
        return None
    try:
        lex = shlex.shlex(command, posix=True, punctuation_chars=";&|<>\n")
        lex.whitespace_split = True
        lex.whitespace = " \t\r"  # ein Zeilenumbruch beendet den Befehl
        tokens = list(lex)
    except ValueError:
        return None
    for index, token in enumerate(tokens):
        match = SCRIPT.search(token)
        if not match or index + 1 >= len(tokens):
            continue
        role = tokens[index + 1]
        if role not in ({"claude", "claude-fertig"} if match.group(1) == "build" else {"pruefer"}):
            continue
        args = []
        for word in tokens[index + 1:]:
            if word in OPERATORS or "\n" in word or re.fullmatch(r"\d*[<>].*", word):
                break
            args.append(word)
        if args:
            return " ".join([match.group(1) + ".py", *args])
    return None


def record(data):
    """Aktualisiert den Agenten-Eintrag, sofern die Sitzung gültig ist."""
    try:
        session = data.get("session_id")
        if not _valid(session):
            return
        agent = data.get("agent_id") or "haupt"
        if not _valid(agent):
            return
        model = data.get("model")
        if model is not None and not _valid(model):
            return
        folder = _folder()
        if model is None and not _path(session).is_file():
            return  # ältere Claude-Code-Versionen nennen kein Modell
        folder.mkdir(parents=True, exist_ok=True)
        lock_fd = os.open(str(folder / (session + ".lock")), os.O_CREAT | os.O_RDWR | os.O_NONBLOCK, 0o600)
        try:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return
            path = _path(session)
            current = _read(path)
            agents = current.get("agenten") if current.get("sitzung") == session else None
            agents = agents if isinstance(agents, dict) else {}
            agents = {key: {field: value for field, value in entry.items()
                            if field in ("modell", "zeit", "aufruf")}
                      for key, entry in agents.items()
                      if _valid(key) and isinstance(entry, dict)}
            previous = agents.get(agent)
            entry = dict(previous) if isinstance(previous, dict) else {}
            if model is None:
                if not entry:
                    return
                entry.pop("modell", None)
            else:
                entry["modell"] = model
            entry["zeit"] = time.time()
            call = _call((data.get("tool_input") or {}).get("command"))
            if call:
                entry["aufruf"] = call
            agents[agent] = entry
            result = {"agent": "claude-code", "sitzung": session, "agenten": agents}
            temp = None
            try:
                with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=folder, delete=False) as stream:
                    temp = stream.name
                    json.dump(result, stream, ensure_ascii=False)
                os.replace(temp, path)
            finally:
                if temp and os.path.exists(temp):
                    os.unlink(temp)
        finally:
            os.close(lock_fd)
    except Exception:
        return


def lookup(argv_call, subagent_only=False):
    """Liefert das eindeutige, frische Modell des passenden Aufrufs."""
    try:
        session = os.environ.get("CLAUDE_CODE_SESSION_ID")
        if not _valid(session) or not isinstance(argv_call, list) or not all(isinstance(x, str) for x in argv_call):
            return None
        data = _read(_path(session))
        if data.get("sitzung") != session or data.get("agent") != "claude-code":
            return None
        agents = data.get("agenten")
        if not isinstance(agents, dict):
            return None
        models = set()
        for key, entry in agents.items():
            if subagent_only and key == "haupt":
                continue
            if not isinstance(entry, dict) or entry.get("aufruf") != " ".join(argv_call):
                continue
            age = time.time() - entry.get("zeit", 0)
            if not 0 <= age <= 600:
                continue
            model = entry.get("modell")
            if _valid(model):
                models.add(model)
        return next(iter(models)) if len(models) == 1 else None
    except Exception:
        return None
