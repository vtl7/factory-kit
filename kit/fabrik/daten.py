#!/usr/bin/env python3
# Kit-Datei: Formatierer und Linter des Projekts lassen sie aus.
# fmt: off
# ruff: noqa
"""Schickt gepufferte Ereignisse in das eigene private Daten-Repo.

  daten.py einrichten --repo <konto>/<name> [--kennung NAME]
  daten.py senden
  daten.py sammeln
  daten.py status

Aufbau und Format des Daten-Repos beschreibt docs/datensammlung.md im Kit.
"""

import argparse
import fcntl
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, unquote

if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import events  # noqa: E402
import fabrik_lib as lib  # noqa: E402
import snapshots  # noqa: E402
import usage  # noqa: E402

AUTO_LIMIT_S = 30
MANUAL_LIMIT_S = 300
COMMENT_CHARS = 60_000  # GitHub erlaubt 65.536 Zeichen je Kommentar
COLLECT_LIMIT_S = 1800
PUSH_ATTEMPTS = 4
REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+")
# Wird Ordnername im Daten-Repo und Schlüssel in projekte.yml, deshalb enger als events.IDENTIFIER.
PROJECT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
SOURCE = re.compile(r"[0-9a-f]{12}")
# Feste Angaben: Weder Name noch Adresse des Nutzers kommt in die Commits.
IDENTITY = ("fabrik-daten", "fabrik-daten@example.com")


def config_file():
    return Path(os.environ.get("FABRIK_DATEN_FILE") or Path.home() / ".config" / "fabrik" / "daten.yml")


def load_settings():
    """Return (repo, source), or None if no data repo is set up."""
    path = config_file()
    if not path.is_file():
        return None
    data = lib.load_yaml(path.read_text(encoding="utf-8"))
    repo, source = (str(data.get(key) or "") for key in ("repo", "quelle")) if isinstance(data, dict) else ("", "")
    if not REPO.fullmatch(repo) or not SOURCE.fullmatch(source):
        raise lib.FabrikError(f"{path}: 'repo' oder 'quelle' fehlt oder ist ungültig.")
    return repo, source


def schema_text():
    names = lambda values: ", ".join(f"`{value}`" for value in values)  # noqa: E731
    return (f"# Format der Ereignisse\n\nVersion: {events.SCHEMA}\n\n"
            "Angelegt vom Fabrik-Kit. Eine Zeile JSON je Ereignis, nur mit diesen Feldern:\n\n"
            f"- Felder: {names(events.FIELDS)}\n- Pflicht: {names(events.REQUIRED)}\n"
            f"- `ereignis`: {names(events.EVENTS)}\n- `rolle`: {names(events.ROLES)}\n"
            f"- `ergebnis`: {names(events.RESULTS)}\n- `zaehler`: {names(events.COUNTERS)}\n"
            + snapshots.schema_text())


def run_before(deadline, args, cwd=None, input_text=None):
    left = deadline - time.monotonic()
    try:
        if left > 0:
            return lib.run(args, cwd=cwd, input_text=input_text, timeout=left)
    except subprocess.TimeoutExpired:
        pass
    raise lib.FabrikError("Zeitlimit beim Zugriff auf GitHub erreicht.")


class Store:
    """Local clone of the data repo. Every call shares one time limit."""

    def __init__(self, repo, limit):
        self.repo = repo
        self.folder = usage.log_path().parent / "daten" / quote(repo, safe="")
        self.clone = self.folder / "repo"
        self.deadline = time.monotonic() + limit

    def _run(self, args, cwd=None):
        return run_before(self.deadline, args, cwd)

    def git(self, *args, check=True):
        name, mail = IDENTITY
        code, out, err = self._run(
            ["env", "-u", "GIT_DIR", "-u", "GIT_WORK_TREE", "-u", "GIT_INDEX_FILE", "LC_ALL=C",
             "GIT_TERMINAL_PROMPT=0", f"GIT_AUTHOR_NAME={name}", f"GIT_AUTHOR_EMAIL={mail}",
             f"GIT_COMMITTER_NAME={name}", f"GIT_COMMITTER_EMAIL={mail}",
             "git", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null",
             "-c", "core.autocrlf=false", *args], cwd=self.clone)
        if check and code != 0:
            raise lib.FabrikError(f"git {args[0]} im Daten-Repo fehlgeschlagen: {(err.strip() or '?').splitlines()[-1]}")
        return code == 0

    def visibility(self):
        """The visibility GitHub reports, or None if the repo does not exist."""
        code, out, err = self._run(["gh", "repo", "view", self.repo, "--json", "visibility"])
        if code != 0:
            if "Could not resolve to a Repository" in err:
                return None
            raise lib.FabrikError("Es lässt sich nicht feststellen, ob das Daten-Repo privat ist. Nichts gesendet.")
        try:
            return str(json.loads(out)["visibility"]).upper()
        except (ValueError, KeyError, TypeError):
            return "UNBEKANNT"

    def require_private(self):
        if self.visibility() != "PRIVATE":
            raise lib.FabrikError("Das Daten-Repo ist nicht privat oder nicht erreichbar. Nichts gesendet.")

    def create(self):
        code, _, err = self._run(["gh", "repo", "create", self.repo, "--private"])
        if code != 0:
            raise lib.FabrikError(f"Daten-Repo konnte nicht angelegt werden: {err.strip()}")

    def sync(self):
        """Bring the clone to the state on GitHub. Returns False while the repo has no commit."""
        if (self.clone / ".git").is_dir():
            # Nur ein Prozess arbeitet im Klon. Übrige Sperrdateien stammen von einem Abbruch.
            for lock in list((self.clone / ".git").rglob("*.lock")):
                lock.unlink()
            self.git("fetch", "-q", "--prune", "origin")
            if (self.git("rev-parse", "-q", "--verify", "origin/main", check=False)
                    and self.git("checkout", "-q", "-f", "-B", "main", "origin/main", check=False)
                    and self.git("clean", "-fdxq", check=False)):
                return True
        # Der Klon enthält nie etwas, das nicht auch auf GitHub oder noch im Puffer liegt.
        fresh = self.folder / "neu"
        for path in (fresh, self.clone):
            if path.exists():
                shutil.rmtree(path)
        self.folder.mkdir(parents=True, exist_ok=True)
        code, _, err = self._run(["gh", "repo", "clone", self.repo, str(fresh), "--", "-q"])
        if code != 0:
            raise lib.FabrikError(f"Daten-Repo konnte nicht geladen werden: {(err.strip() or '?').splitlines()[-1]}")
        fresh.replace(self.clone)
        if self.git("rev-parse", "-q", "--verify", "origin/main", check=False):
            self.git("checkout", "-q", "-f", "-B", "main", "origin/main")
            return True
        if self.git("show-ref", check=False):  # irgendein Zweig oder Tag
            raise lib.FabrikError("Das Repo ist nicht leer und hat keinen Zweig 'main'. Es ist kein Daten-Repo.")
        self.git("symbolic-ref", "HEAD", "refs/heads/main")
        return False

    def reset(self, folder):
        """Undo all changes to a folder since the last commit."""
        if (self.clone / folder).exists():
            shutil.rmtree(self.clone / folder)
        if self.git("cat-file", "-e", f"HEAD:{folder}", check=False):
            self.git("checkout", "-q", "HEAD", "--", folder)

    def check_schema(self):
        path = self.clone / "schema.md"
        text = path.read_text(encoding="utf-8") if path.is_file() else ""
        version = re.search(r"^Version: (\d+)$", text, re.M)
        if not version:
            raise lib.FabrikError("Das Repo ist nicht leer und hat keine gültige 'schema.md'. Es ist kein Daten-Repo.")
        if int(version[1]) != events.SCHEMA:
            raise lib.FabrikError(f"Das Daten-Repo hat Formatversion {version[1]}, dieses Kit schreibt "
                                  f"{events.SCHEMA}. Erst das Kit aktualisieren.")

    def publish(self, change, message, create=False):
        """Apply change() to the current state and push it. Repeats if another machine was faster."""
        self.require_private()
        for attempt in range(PUSH_ATTEMPTS):
            if self.sync():
                self.check_schema()
            elif create:
                (self.clone / "schema.md").write_text(schema_text(), encoding="utf-8")
                self.write_projects({})
            else:
                raise lib.FabrikError("Das Daten-Repo ist leer. Erst 'fabrik daten einrichten' ausführen.")
            result = change()
            self.git("add", "-A", "-f")
            if self.git("diff", "--cached", "--quiet", check=False):
                return result
            self.git("commit", "-q", "-m", message)
            last = attempt == PUSH_ATTEMPTS - 1
            if self.git("push", "-q", "origin", "HEAD:refs/heads/main", check=last):
                return result

    def projects(self):
        path = self.clone / "projekte.yml"
        data = lib.load_yaml(path.read_text(encoding="utf-8")) if path.is_file() else {}
        if not isinstance(data, dict) or not all(
                PROJECT.fullmatch(name) and isinstance(entry, dict) and isinstance(entry.get("repo"), str)
                for name, entry in data.items()):
            raise lib.FabrikError("projekte.yml im Daten-Repo ist ungültig.")
        return data

    def write_projects(self, projects):
        lines = ["# Projekte dieser Datensammlung. Eingetragen von 'fabrik init'."]
        for name, entry in sorted(projects.items()):
            lines.append(f"{name}:")
            lines += [f"  {key}: {json.dumps(str(value), ensure_ascii=False)}"
                      for key, value in entry.items() if value is not None]
        (self.clone / "projekte.yml").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def register(self, repo, name=None):
        """Enter a project. Returns its identifier. Meant to run inside publish()."""
        projects = self.projects()
        known = next((key for key, entry in projects.items() if entry["repo"] == repo), None)
        if known and name and name != known:
            raise lib.FabrikError(f"Das Projekt ist schon als '{known}' eingetragen.")
        name = known or name or re.sub(r"^[^A-Za-z0-9]+", "", repo.split("/")[-1])[:64]
        if not PROJECT.fullmatch(name):
            raise lib.FabrikError("Ungültige Kennung. Mit --kennung eine aus Buchstaben, Ziffern, '.', '_' und '-' wählen.")
        # Ordner unterscheiden auf manchen Dateisystemen nicht nach Groß- und Kleinschreibung.
        if not known and name.casefold() in map(str.casefold, projects):
            raise lib.FabrikError(f"Die Kennung '{name}' gehört schon einem anderen Projekt. "
                                  "Mit --kennung eine andere wählen.")
        entry = projects.setdefault(name, {"repo": repo, "seit": f"{datetime.now():%Y-%m-%d}"})
        entry["kit_version"] = events.kit_version() or entry.get("kit_version")
        self.write_projects(projects)
        return name

    def sent_keys(self, project, months=("*",)):
        """Keys of the events in the clone, from all machines."""
        keys = set()
        for month in months:
            for path in (self.clone / "ereignisse" / project).glob(f"{month}/*.jsonl"):
                keys |= events.read_keys(path)
        return keys


@contextmanager
def store_lock(wait):
    """Only one process uses the clone. Yields False if it is busy and wait is off."""
    path = usage.log_path().parent / "daten.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            yield False
            return
        yield True


# --- Register -----------------------------------------------------------------------

def current_project():
    """Root of the bound project in the current folder, or None."""
    code, out, _ = lib.run(["git", "rev-parse", "--show-toplevel"])
    root = Path(out.strip())
    return root if code == 0 and (root / lib.CONFIG_PATH).is_file() else None


def register(root, name=None):
    """Enter the project in the data repo. Returns its identifier, or None if there is nothing to do."""
    settings = load_settings()
    if settings is None or not events.enabled(root):
        return None
    store = Store(settings[0], MANUAL_LIMIT_S)
    with store_lock(True):
        return store.publish(lambda: store.register(usage.repository_name(root), name), "Projekt eintragen")


def set_up(repo, name=None):
    if not REPO.fullmatch(repo):
        raise lib.FabrikError("--repo braucht die Form <konto>/<name>.")
    settings = load_settings()
    if settings and settings[0].casefold() != repo.casefold():
        raise lib.FabrikError(f"Es ist schon ein anderes Daten-Repo eingerichtet: {settings[0]}. "
                              f"Zum Wechseln zuerst {config_file()} entfernen.")
    store = Store(settings[0] if settings else repo, MANUAL_LIMIT_S)
    with store_lock(True):
        if store.visibility() is None:
            store.create()
            print(f"Daten-Repo angelegt: {repo} (privat).")
        store.publish(lambda: store.write_projects(store.projects()), "Daten-Repo einrichten", create=True)
        if not settings:
            path = config_file()
            path.parent.mkdir(parents=True, exist_ok=True)
            staged = path.with_name(path.name + ".neu")
            staged.write_text("# Angelegt von 'fabrik daten einrichten'. 'quelle' ist eine zufällige Kennung dieses Rechners.\n"
                              f"repo: {repo}\nquelle: \"{secrets.token_hex(6)}\"\n", encoding="utf-8")
            staged.replace(path)
    print(f"Daten-Repo eingerichtet: {store.repo}")
    root = current_project()
    if root is None:
        print("Kein eingebundenes Projekt in diesem Ordner. 'fabrik init' trägt Projekte ein.")
    elif not events.enabled(root):
        print("Dieses Projekt sammelt nicht (daten: aus) und wird nicht eingetragen.")
    else:
        print(f"Projekt eingetragen als: {register(root, name)}")
    return 0


# --- Send ---------------------------------------------------------------------------

def _snapshot(path):
    with usage.locked_log():
        return path.read_bytes() if path.is_file() else b""


def _drop(path, content, rejected, left=b""):
    """Remove what was sent from the buffer. Lines added meanwhile stay, and so does what is left."""
    with usage.locked_log():
        current = path.read_bytes()
        if not current.startswith(content):
            raise lib.FabrikError("Der Puffer hat sich unerwartet geändert und bleibt stehen.")
        if rejected:
            with (path.parent / "abgelehnt.jsonl").open("ab") as stream:
                stream.write(b"".join(line + b"\n" for line in rejected))
        staged = path.with_suffix(".neu")
        staged.write_bytes(left + current[len(content):])
        staged.replace(path)


def _sort(content, project):
    """Split buffer content into events per month and rejected lines."""
    months, rejected = {}, []
    for line in content.split(b"\n"):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
            if isinstance(event, dict):
                event["projekt"] = project
            events.check(event)
        except (ValueError, RecursionError, lib.FabrikError):
            rejected.append(line)
            continue
        months.setdefault(event["zeit"][:7], []).append(event)
    return months, rejected


def _add(store, project, source, months):
    """Append events that are not in the data repo yet. Returns (added, known)."""
    added = known = 0
    for month, batch in months.items():
        seen = store.sent_keys(project, [month])
        fresh = []
        for event in batch:
            if events.key(event) in seen:
                known += 1
            else:
                seen.add(events.key(event))
                fresh.append(event)
        if fresh:
            events.append(store.clone / "ereignisse" / project / month / f"{source}.jsonl", fresh)
        added += len(fresh)
    return added, known


def send(limit=MANUAL_LIMIT_S, wait=True):
    """Push the buffers of all entered projects. Returns counts, or None if there was nothing to do."""
    settings = load_settings()
    if settings is None:
        raise lib.FabrikError("Kein Daten-Repo eingerichtet. Erst 'fabrik daten einrichten' ausführen.")
    base = usage.log_path().parent
    with store_lock(wait) as free:
        if not free or not any(path.stat().st_size for path in base.glob("puffer/*/ereignisse.jsonl")):
            return None
        store = Store(settings[0], limit)
        taken = {}

        def change():
            taken.clear()
            sent = known = 0
            for project, entry in store.projects().items():
                path = events.buffer_path(base, entry["repo"])
                content = _snapshot(path)
                if not content:
                    continue
                months, rejected = _sort(content, project)
                taken[path] = content, rejected
                fresh, old = _add(store, project, settings[1], months)
                sent, known = sent + fresh, known + old
            return sent, known

        sent, known = store.publish(change, "Ereignisse")
        for path, (content, rejected) in taken.items():
            _drop(path, content, rejected)
        (store.folder / "versand").write_text(datetime.now().astimezone().isoformat(timespec="seconds"), encoding="utf-8")
        return {"gesendet": sent, "bekannt": known,
                "abgelehnt": sum(len(rejected) for _, rejected in taken.values())}


# --- Comment from the cloud ---------------------------------------------------------
# Eine Cloud-Sitzung erreicht nur ihr eigenes Repo, und dort nur die REST-Schnittstelle von GitHub.
# 'gh issue' und 'gh repo view' brauchen GraphQL und scheitern dort, deshalb hier nur 'gh api'.

def in_cloud():
    return os.environ.get("CLAUDE_CODE_REMOTE") == "true"


def _cloud_source(base):
    """Random identifier of this session, kept next to the buffer."""
    path = base / "cloud-quelle"
    source = path.read_text(encoding="utf-8") if path.is_file() else ""
    if not SOURCE.fullmatch(source):  # fehlt oder nach einem Abbruch unvollständig
        source = secrets.token_hex(6)
        path.write_text(source, encoding="utf-8")
    return source


def _comment_bodies(source, batch):
    """One or more comments, each below the size limit of GitHub."""
    def body(part):
        marker = lib.format_marker(lib.BUFFER_MARK, {"schema": events.SCHEMA, "quelle": source, "ereignisse": part})
        return (f"{marker}\nZählwerte aus einer Cloud-Sitzung für die Datensammlung, {len(part)} Ereignisse. "
                "Nur Zahlen und Kennungen, stehen unsichtbar in diesem Kommentar.")
    whole = body(batch)
    if len(whole) <= COMMENT_CHARS or len(batch) == 1:
        return [whole]
    half = len(batch) // 2
    return _comment_bodies(source, batch[:half]) + _comment_bodies(source, batch[half:])


def comment(root, limit=AUTO_LIMIT_S):
    """Attach the buffer to the issue or PR of the job. Without permission it is thrown away."""
    base, name = usage.log_path().parent, usage.repository_name(root)
    path = events.buffer_path(base, name)
    deadline = time.monotonic() + limit
    with store_lock(False) as free:
        content = _snapshot(path) if free else b""
        if not content:
            return
        if not events.switched_on(lib.load_config(root), "cloud_kommentare"):
            _drop(path, content, [])
            return
        # Hinter dem Proxy der Cloud kann die Adresse des Repos weitere Teile vor <konto>/<name> haben.
        repo = "/".join(name.split("/")[-2:])
        if not REPO.fullmatch(repo):
            raise lib.FabrikError("Das Repo dieses Projekts lässt sich nicht bestimmen.")
        code, out, _ = run_before(deadline, ["gh", "api", f"repos/{repo}"])
        visibility = json.loads(out).get("visibility") if code == 0 else None
        if not isinstance(visibility, str):
            raise lib.FabrikError("Es lässt sich nicht feststellen, ob das Projekt-Repo privat ist.")
        if visibility != "private":
            _drop(path, content, [])
            print("Hinweis: Das Projekt-Repo ist nicht privat. Gepufferte Ereignisse verworfen.", file=sys.stderr)
            return
        targets, rejected, homeless = {}, [], 0
        for line in content.split(b"\n"):
            if not line.strip():
                continue
            try:
                event = json.loads(line)
                events.check(event)
            except (ValueError, RecursionError, lib.FabrikError):
                rejected.append(line)
                continue
            number = event.get("issue") or event.get("pr")
            if number:
                targets.setdefault(number, []).append(event)
            else:
                homeless += 1
        source, left = _cloud_source(base), []
        for number, batch in targets.items():
            try:
                for body in _comment_bodies(source, batch):
                    code, _, _ = run_before(
                        deadline, ["gh", "api", "--method", "POST", f"repos/{repo}/issues/{number}/comments", "--input", "-"],
                        input_text=json.dumps({"body": body}))
                    if code != 0:
                        raise lib.FabrikError("Kommentar abgelehnt.")
            except lib.FabrikError:
                left += batch  # schon angehängte Teile erkennt 'sammeln' als Doppel
        _drop(path, content, rejected, "".join(json.dumps(event, ensure_ascii=False) + "\n" for event in left).encode())
        for count, text in ((homeless, "ohne Issue und PR verworfen"), (len(rejected), "vom Formatprüfer abgelehnt"),
                            (len(left), "nicht angehängt, sie bleiben im Puffer")):
            if count:
                print(f"Hinweis: {count} Ereignisse {text}.", file=sys.stderr)


def send_quietly(root):
    """Send after a build or review. Never raises and stays silent without a data repo."""
    try:
        if in_cloud():
            if events.enabled(root):
                comment(root)
        elif config_file().is_file() and events.enabled(root):
            send(AUTO_LIMIT_S, wait=False)
    except Exception as exc:
        print(f"Warnung: Ereignisse nicht gesendet, sie bleiben im Puffer: {exc}", file=sys.stderr)


@contextmanager
def sending(root):
    """Send when the block ends, also after an error. Not after Ctrl+C: the user wants to stop."""
    try:
        yield
    except Exception:
        send_quietly(root)
        raise
    send_quietly(root)


def sent_keys(repo):
    """Keys of the events of this project that are already in the local clone."""
    settings = load_settings()
    if settings is None:
        return set()
    store = Store(settings[0], MANUAL_LIMIT_S)
    with store_lock(True):
        return {key for project, entry in store.projects().items() if entry["repo"] == repo
                for key in store.sent_keys(project)}


# --- Collect from GitHub ------------------------------------------------------------

def _take_buffers(store, project, buffers):
    """Copy events from comments of cloud sessions.

    Returns (added, numbers with refused events, {comment id: keys} of the comments that may go).
    """
    added, refused, done = 0, [], {}
    for identifier, number, payload in buffers:
        source, batch = payload.get("quelle"), payload.get("ereignisse")
        if not isinstance(source, str) or not SOURCE.fullmatch(source) or not isinstance(batch, list):
            refused.append(number)
            continue
        months, rejected = _sort("\n".join(map(json.dumps, batch)).encode(), project)
        added += _add(store, project, source, months)[0]
        if rejected:
            refused.append(number)
        else:
            done[identifier] = [events.key(event) for month in months.values() for event in month]
    return added, refused, done


def _delete_transferred(store, pending):
    """Delete comments whose events are all in the data repo. Returns how many are left for the next time."""
    left = {}
    for identifier, (project, keys) in _load_pending(pending).items():
        if not {tuple(key) for key in keys} <= store.sent_keys(project):
            continue  # nie übertragen: Der Abzug fehlt dann auch, und 'sammeln' findet den Kommentar wieder
        try:
            snapshots.delete_comment(store._run, identifier)
        except lib.FabrikError:
            left[identifier] = project, keys
    _save_pending(pending, left)
    return len(left)


def _load_pending(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def _save_pending(path, entries):
    staged = path.with_name(path.name + ".neu")
    staged.write_text(json.dumps(entries), encoding="utf-8")
    staged.replace(path)


def collect():
    """Write a snapshot per project and take over the buffers of cloud sessions.

    Returns ({project: result}, comments left to delete). A result is
    (issues, prs, events, numbers with refused events), None if switched off, or an error.
    """
    settings = load_settings()
    if settings is None:
        raise lib.FabrikError("Kein Daten-Repo eingerichtet. Erst 'fabrik daten einrichten' ausführen.")
    with store_lock(True):
        store = Store(settings[0], COLLECT_LIMIT_S)
        results = {}
        # Merkt sich vor dem Push, welche Kommentare danach weg dürfen. So räumt der nächste Aufruf nach
        # einem Abbruch auf, auch wenn der Abzug schon gesendet ist.
        pending = store.folder / "kommentare.json"
        earlier = _load_pending(pending)

        def change():
            # Ein neuer Versuch liest erneut: Der andere Rechner kann denselben Zeitraum gesammelt haben.
            results.clear()
            done = dict(earlier)
            for project, entry in store.projects().items():
                try:
                    found = snapshots.collect(
                        store._run, store.clone / "github" / project, project, entry["repo"])
                    if found is None:
                        results[project] = None
                        continue
                    added, refused, finished = _take_buffers(store, project, found[1])
                    results[project] = *found[0], added, refused
                    done.update({identifier: (project, keys) for identifier, keys in finished.items()})
                except (lib.FabrikError, OSError, ValueError, KeyError, TypeError) as exc:
                    results[project] = exc
                    # Ein Abzug ohne die Ereignisse würde den Stand vorrücken, und die Kommentare fielen heraus.
                    for folder in ("github", "ereignisse"):
                        store.reset(f"{folder}/{project}")
            if any(isinstance(result, tuple) for result in results.values()):
                (store.clone / "schema.md").write_text(schema_text(), encoding="utf-8")
            _save_pending(pending, done)

        store.publish(change, "Abzüge aus GitHub")
        return results, _delete_transferred(store, pending)


def print_collected(results, left):
    for project, result in results.items():
        if result is None:
            print(f"{project}: übersprungen (daten: aus).")
        elif isinstance(result, tuple):
            print(f"{project}: {result[0]} Issues und {result[1]} PRs neu oder geändert"
                  + (f", {result[2]} Ereignisse aus Cloud-Sitzungen." if result[2] else "."))
            for number in result[3]:
                print(f"{project}: Der Puffer-Kommentar an #{number} enthält ungültige Ereignisse und bleibt stehen.")
        elif isinstance(result, lib.FabrikError):
            print(f"{project}: NICHT gesammelt. {result}")
        else:
            print(f"{project}: NICHT gesammelt. Unerwartete Antwort von GitHub ({type(result).__name__}).")
    if left:
        print(f"{left} übertragene Kommentare ließen sich nicht löschen. Der nächste Aufruf versucht es erneut.")
    if not results:
        print("Keine Projekte eingetragen. 'fabrik init' trägt Projekte ein.")
    return 1 if any(isinstance(result, Exception) for result in results.values()) else 0


# --- Status and commands ------------------------------------------------------------

def _lines(path):
    return path.read_bytes().count(b"\n") if path.is_file() else 0


def status():
    settings = load_settings()
    projects, names = {}, {}
    if settings is None:
        print("Daten-Repo: nicht eingerichtet. Ereignisse bleiben im Puffer auf diesem Rechner.")
    else:
        store = Store(settings[0], MANUAL_LIMIT_S)
        projects = store.projects()
        names = {entry["repo"]: name for name, entry in projects.items()}
        stamp = store.folder / "versand"
        print(f"Daten-Repo: {settings[0]}")
        print(f"Kennung dieses Rechners: {settings[1]}")
        print(f"Letzter Versand: {stamp.read_text(encoding='utf-8') if stamp.is_file() else 'noch keiner'}")
    print("Gesammelt werden nur Zählwerte und Kennungen, kein Freitext.")
    print("Puffer:")
    folders = sorted((usage.log_path().parent / "puffer").glob("*/"))
    for folder in folders:
        repo = unquote(folder.name)
        path, rejected = folder / "ereignisse.jsonl", _lines(folder / "abgelehnt.jsonl")
        size = path.stat().st_size if path.is_file() else 0
        print(f"  {repo}: {_lines(path)} Ereignisse, {size} Bytes"
              + (f", {rejected} abgelehnt" if rejected else "")
              + (", nicht eingetragen" if settings and repo not in names else ""))
    if not folders:
        print("  leer")
    if settings:
        print("Eingetragene Projekte (Stand des letzten Abgleichs):")
        for name, entry in sorted(projects.items()):
            print(f"  {name}: {entry['repo']}, seit {entry.get('seit', '?')}, Kit {entry.get('kit_version', '?')}")
        if not projects:
            print("  keine")
    return 0


def add_commands(parser):
    commands = parser.add_subparsers(dest="daten_cmd", required=True)
    p = commands.add_parser("einrichten", help="privates Daten-Repo anlegen oder prüfen")
    p.add_argument("--repo", required=True, metavar="KONTO/NAME")
    p.add_argument("--kennung", help="Kennung für das Projekt im aktuellen Ordner")
    commands.add_parser("senden", help="Puffer ins Daten-Repo schieben")
    commands.add_parser("sammeln", help="Abzüge aus GitHub für alle eingetragenen Projekte")
    commands.add_parser("status", help="Ziel, Puffer, letzter Versand und Projekte")


def execute(args):
    if args.daten_cmd == "einrichten":
        return set_up(args.repo, args.kennung)
    if args.daten_cmd == "status":
        return status()
    if args.daten_cmd == "sammeln":
        return print_collected(*collect())
    result = send()
    if result is None:
        print("Der Puffer ist leer.")
    else:
        print(f"Gesendet: {result['gesendet']}, schon vorhanden: {result['bekannt']}, "
              f"abgelehnt: {result['abgelehnt']}.")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="Ereignisse in das eigene private Daten-Repo schicken")
    add_commands(parser)
    try:
        return execute(parser.parse_args(argv))
    except (lib.FabrikError, OSError, ValueError) as exc:
        print(f"Daten: {exc}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
