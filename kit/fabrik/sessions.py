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
Für das Lagebild schreiben die Arbeitsskripte dazu, woran die Sitzung arbeitet:

- ``auftrag-<N>.json``: ``agent``, ``sitzung``, ``projekt``, ``auftrag``, ``zeit``, dazu ``scheibe``,
  ``ausfuehrend`` und ``modell``, soweit bekannt. Nur Kennungen, Nummern und Zeiten.
- ``leitstand.json``: ``agent``, ``sitzung``, ``projekt``, ``zeit``. Je Projekt gilt der jüngste Eintrag.
  Der Skill ``auftrag`` meldet ihn mit ``python3 .claude/fabrik/sessions.py leitstand``.

Gelöscht wird eine Zuordnung erst, wenn der Auftrag geschlossen ist (das räumt das Lagebild auf).
Jede Datei wird als Ganzes ersetzt, deshalb braucht es keine Sperre.
"""

import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import events  # noqa: E402
import fabrik_lib as lib  # noqa: E402

MAIN_MODEL = object()  # 'model' für note(): das Modell, das der Hook beim Hauptagenten gesehen hat
# Wie im Lagebild: 'konto/name' bei github.com, sonst 'host/konto/name'.
PROJECT = re.compile(r"(?:[A-Za-z0-9.-]{1,100}/)?[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}")
GIT_TIMEOUT_S = 5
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


def repo_of_url(url, host_args=()):
    if not isinstance(url, str):
        return None
    if re.match(r"^[^/@:]+@[^/:]+:", url):
        host, path = url.split("@", 1)[1].split(":", 1)
    else:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https", "ssh", "git") or not parsed.hostname:
            return None
        host, path = parsed.hostname, parsed.path.lstrip("/")
    parts = path.removesuffix(".git").strip("/").split("/")
    if len(parts) != 2 or not all(re.fullmatch(r"[\w.-]+", part) for part in parts):
        return None
    selected = host_args[host_args.index("--hostname") + 1] if "--hostname" in host_args else host
    prefix = "" if host.lower() in ("github.com", "www.github.com", "ssh.github.com") else selected.lower() + "/"
    return prefix + "/".join(parts)


def repo_of_folder(folder):
    """'konto/name', auf einem eigenen GitHub-Server 'host/konto/name'. Für Kit-Skripte und Lagebild."""
    try:
        code, out, _ = lib.run(["git", "remote", "get-url", "origin"], cwd=str(folder), timeout=GIT_TIMEOUT_S)
        if code != 0:
            return None
        host_args = lib.own_host(folder)
    except (OSError, subprocess.SubprocessError):
        return None
    repo = repo_of_url(out.strip(), host_args)
    return "/".join(repo.split("/")[-2:]) if repo and not host_args else repo


def _project(root):
    name = repo_of_folder(root)
    return name if name and PROJECT.fullmatch(name) else None


def _current():
    session = os.environ.get("CLAUDE_CODE_SESSION_ID")
    return session if _valid(session) else None


def main_model():
    session = _current()
    model = _read(_folder(session) / f"{MAIN}.json").get("modell") if session else None
    return model if _valid(model) else None


def note(root, issue=None, slice_spec=None, worker=None, model=None):
    """Merkt, an welchem Auftrag diese Sitzung arbeitet und wer die Arbeit macht. Still, wirft nie.

    Ohne ``worker`` bleiben ausführender Agent und Modell, wie sie waren.
    """
    try:
        session = _current()
        if not session:
            return
        if issue is None:
            code, branch, _ = lib.run(["git", "branch", "--show-current"], cwd=root, timeout=GIT_TIMEOUT_S)
            match = re.match(r"fabrik/(\d{1,9})(?:-|$)", branch.strip()) if code == 0 else None
            issue = int(match[1]) if match else None
        if type(issue) is not int or issue <= 0:
            return
        project = _project(root)
        if not project:
            return
        folder = _folder(session)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"auftrag-{issue}.json"
        old = _read(path)
        entry = {"agent": "claude-code", "sitzung": session, "projekt": project, "auftrag": issue,
                 "zeit": time.time()}
        if old.get("projekt") != project:
            old = {}
        part = slice_spec if slice_spec is not None else old.get("scheibe")
        if isinstance(part, str) and events.SLICE.fullmatch(part):
            entry["scheibe"] = part
        if worker is None:
            worker, model = old.get("ausfuehrend"), old.get("modell")
        elif model is MAIN_MODEL:
            model = main_model()
        if _valid(worker):
            entry["ausfuehrend"] = worker
            if _valid(model):
                entry["modell"] = model
        _write(path, entry)
    except Exception:
        return


def leitstand(root):
    """Merkt diese Sitzung als Leitstand des Projekts. Still, wirft nie."""
    try:
        session = _current()
        project = _project(root) if session else None
        if not project:
            return False
        folder = _folder(session)
        folder.mkdir(parents=True, exist_ok=True)
        _write(folder / "leitstand.json",
               {"agent": "claude-code", "sitzung": session, "projekt": project, "zeit": time.time()})
        return True
    except Exception:
        return False


def _entry(path):
    """Ein gültiger Eintrag aus dem Ordner seiner Sitzung, sonst None."""
    entry = _read(path)
    project = entry.get("projekt")
    if (entry.get("sitzung") != path.parent.name or not _valid(entry.get("sitzung"))
            or not _valid(entry.get("agent")) or type(entry.get("zeit")) is not float
            or not isinstance(project, str) or not PROJECT.fullmatch(project)):
        return None
    return entry


def records():
    """(Zuordnungen, Leitstände je Projekt in Kleinschreibung). Wirft nie."""
    assignments, leads = [], {}
    try:
        base = _folder("")
        for path in base.glob("*/auftrag-*.json"):
            entry = _entry(path)
            if not entry or type(entry.get("auftrag")) is not int or entry["auftrag"] <= 0:
                continue
            for key, pattern in (("scheibe", events.SLICE), ("ausfuehrend", events.IDENTIFIER),
                                 ("modell", events.IDENTIFIER)):
                if key in entry and not (isinstance(entry[key], str) and pattern.fullmatch(entry[key])):
                    del entry[key]
            assignments.append(entry)
        for path in base.glob("*/leitstand.json"):
            entry = _entry(path)
            if entry:
                key = entry["projekt"].lower()
                if key not in leads or entry["zeit"] > leads[key]["zeit"]:
                    leads[key] = entry
    except Exception:
        pass
    return assignments, leads


def cleanup(project, open_issues, before):
    """Löscht Zuordnungen geschlossener Aufträge, die älter sind als die Abfrage bei GitHub. Wirft nie."""
    try:
        for entry in records()[0]:
            if (entry["projekt"].lower() == project.lower() and entry["auftrag"] not in open_issues
                    and entry["zeit"] < before):
                (_folder(entry["sitzung"]) / f"auftrag-{entry['auftrag']}.json").unlink(missing_ok=True)
    except Exception:
        return


def main(argv=None):
    if list(argv if argv is not None else sys.argv[1:]) != ["leitstand"]:
        print("Aufruf: sessions.py leitstand")
        return 0
    try:
        done = leitstand(lib.repo_root())
    except Exception:
        done = False
    print("Leitstand gemerkt." if done else
          "Leitstand nicht gemerkt: keine Claude-Sitzung oder kein Repo mit Remote 'origin'.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
