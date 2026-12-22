#!/usr/bin/env python3
# Kit-Datei: Formatierer und Linter des Projekts lassen sie aus.
# fmt: off
# ruff: noqa
"""Begrenzt Prüfläufe mit Codex: ohne Skills und Unteragenten, mit Obergrenzen.

Codex meldet den Verbrauch erst nach jeder Modellanfrage. Eine Obergrenze kann
deshalb um eine Anfrage überschritten werden.
"""

import json
import os
import signal
import subprocess
import tempfile
import time
from pathlib import Path

import fabrik_lib as lib

# agents.enabled, nicht --disable multi_agent: Modelle mit multi_agent_version v2
# behalten das Werkzeug zum Starten von Unteragenten sonst.
FLAGS = ("-c agents.enabled=false -c skills.include_instructions=false "
         "--disable apps --disable plugins --json")
DEFAULT_LIMITS = {"tokens": 600_000, "punkte_pruefung": 8, "punkte_auftrag": 30}
POLL_S = 1.0


def applies(partner):
    return str(partner.get("name") or "").casefold() == "codex"


def limits(partner):
    values = dict(DEFAULT_LIMITS)
    configured = partner.get("grenzen")
    if configured is None:
        return values
    if not isinstance(configured, dict):
        raise lib.FabrikError("Partnerdatei: 'grenzen' muss eine Zuordnung sein.")
    for key, raw in configured.items():
        try:
            number = int(str(raw))
        except ValueError:
            number = 0
        if key not in values or number <= 0:
            raise lib.FabrikError(f"Partnerdatei: ungültige Grenze '{key}: {raw}'.")
        values[key] = number
    return values


def guarded_command(command):
    head = "codex exec "
    if not command.startswith(head):
        raise lib.FabrikError("Der Prüfbefehl für Codex muss mit 'codex exec' beginnen, "
                              "sonst lassen sich Skills und Unteragenten nicht abschalten.")
    if "--ephemeral" in command:
        raise lib.FabrikError("Prüfläufe dürfen nicht mit --ephemeral starten: "
                              "Ohne Sitzungsdatei ist der Verbrauch nicht messbar.")
    return f"exec {head}{FLAGS} {command[len(head):]}"


def sessions_dir():
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "sessions"


def _json_lines(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as stream:
            for line in stream:
                try:
                    value = json.loads(line)
                except ValueError:
                    continue
                if isinstance(value, dict):
                    yield value
    except OSError:
        return


def _parent_of(meta):
    source = meta.get("source")
    if isinstance(source, dict):
        spawn = (source.get("subagent") or {})
        spawn = spawn.get("thread_spawn") if isinstance(spawn, dict) else None
        if isinstance(spawn, dict) and spawn.get("parent_thread_id"):
            return spawn["parent_thread_id"]
    return meta.get("parent_thread_id")


def inspect(thread_id, since):
    """Read tokens, quota and subagents of one run from the session files."""
    report = {"tokens": None, "prozent": [], "sitzungen": 0}
    if not thread_id:
        return report
    spawned, children = False, 0
    for path in sessions_dir().glob("*/*/*/*.jsonl"):
        try:
            if path.stat().st_mtime < since - 5:
                continue
        except OSError:
            continue
        if not path.name.endswith(f"-{thread_id}.jsonl"):
            first = next(_json_lines(path), {})
            if _parent_of(first.get("payload") or {}) == thread_id:
                children += 1
            continue
        report["sitzungen"] = 1
        for event in _json_lines(path):
            payload = event.get("payload") or {}
            if payload.get("type") in ("function_call", "custom_tool_call"):
                call = f"{payload.get('name')} {payload.get('arguments') or payload.get('input') or ''}"
                spawned = spawned or "spawn_agent" in call
            if payload.get("type") != "token_count":
                continue
            total = (payload.get("info") or {}).get("total_token_usage")
            if total:
                report["tokens"] = {"eingabe": total.get("input_tokens", 0),
                                    "cache": total.get("cached_input_tokens", 0),
                                    "ausgabe": total.get("output_tokens", 0)}
            window = (payload.get("rate_limits") or {}).get("primary") or {}
            if type(window.get("used_percent")) in (int, float):
                report["prozent"].append(window["used_percent"])
    if report["sitzungen"]:
        report["sitzungen"] += max(children, 1 if spawned else 0)
    return report


def points(report, start):
    """Share of the 5 hour window used by this run; start is the value before it."""
    seen = report["prozent"]
    if not seen:
        return None
    first = start if start is not None and start <= seen[-1] else seen[0]
    return max(0, seen[-1] - first)


def _events(out):
    thread_id, answer, errors = None, "", []
    for line in out.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        if kind == "thread.started":
            thread_id = event.get("thread_id")
        elif kind == "item.completed" and (event.get("item") or {}).get("type") == "agent_message":
            answer = event["item"].get("text") or ""
        elif kind == "error":
            errors.append(str(event.get("message")))
        elif kind == "turn.failed":
            errors.append(str((event.get("error") or {}).get("message")))
    return thread_id, answer, errors


def _breach(report, start, token_limit, point_limit):
    if report["sitzungen"] > 1:
        return "Unteragent gestartet"
    tokens, used = report["tokens"], points(report, start)
    if tokens and tokens["eingabe"] + tokens["ausgabe"] > token_limit:
        return f"mehr als {token_limit} Token"
    if used is not None and used > point_limit:
        return f"mehr als {point_limit} Punkte im 5-Stunden-Fenster"
    return None


def _kill(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    process.wait()


def run(command, root, prompt, timeout, token_limit, point_limit, start_percent=None):
    """Run one guarded review. Returns ((code, answer, stderr), report).

    report["verworfen"] names why the answer must not count, or is None.
    """
    started = time.time()
    with tempfile.TemporaryDirectory(prefix="fabrik-pruefung-") as tmp:
        paths = {name: Path(tmp) / name for name in ("in", "out", "err")}
        paths["in"].write_text(prompt, encoding="utf-8")
        reason = None
        with paths["in"].open("rb") as stdin, paths["out"].open("wb") as out, paths["err"].open("wb") as err:
            process = subprocess.Popen(["sh", "-c", guarded_command(command)], cwd=root,
                                       stdin=stdin, stdout=out, stderr=err, start_new_session=True)
            try:
                while process.poll() is None:
                    time.sleep(POLL_S)
                    thread_id = _events(paths["out"].read_text(encoding="utf-8", errors="replace"))[0]
                    reason = _breach(inspect(thread_id, started), start_percent, token_limit, point_limit)
                    if not reason and time.time() - started > timeout:
                        reason = f"Zeitlimit von {timeout} Sekunden"
                    if reason:
                        _kill(process)
            finally:
                if process.poll() is None:
                    _kill(process)
        thread_id, answer, errors = _events(paths["out"].read_text(encoding="utf-8", errors="replace"))
        stderr = paths["err"].read_text(encoding="utf-8", errors="replace")
    report = inspect(thread_id, started)
    report["punkte"] = points(report, start_percent)
    code = process.returncode
    if not reason and code == 0:
        # A finished run keeps its answer even if it ended above a limit: the quota is spent.
        if not report["sitzungen"] or not report["tokens"]:
            reason = "keine Sitzungsdatei mit Verbrauch, Unteragenten nicht ausschließbar"
        elif report["sitzungen"] > 1:
            reason = "Unteragent gestartet"
    report["verworfen"] = reason
    return (code, answer, "\n".join([stderr, *errors])), report
