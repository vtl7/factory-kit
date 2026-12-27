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
import re
import shlex
import signal
import subprocess
import tempfile
import time
from pathlib import Path

import fabrik_lib as lib

# agents.enabled, nicht --disable multi_agent: Modelle mit multi_agent_version v2
# behalten das Werkzeug zum Starten von Unteragenten sonst.
FLAGS = ("-c agents.enabled=false -c skills.include_instructions=false "
         "-c skills.bundled.enabled=false "
         "--disable apps --disable plugins --json")
DEFAULT_LIMITS = {"tokens": 600_000, "punkte_pruefung": 8, "tokens_tief": 1_000_000,
                  "punkte_pruefung_tief": 18, "punkte_auftrag": 40}
POLL_S = 1.0
# Codex meldet das Fensterende auf wenige Sekunden schwankend.
WINDOW_TOLERANCE_S = 600
SHELL_OPERATORS = re.compile(r"[;&|`\n]|\$\(")
# API: model_not_found. Codex mit ChatGPT-Konto: "model is not supported".
UNKNOWN_MODEL = re.compile(r"model_not_found|model is not supported when using"
                           r"|model [`'\"][^`'\"]+[`'\"] does not exist", re.IGNORECASE)


def applies(partner):
    if str(partner.get("name") or "").casefold() == "codex":
        return True
    try:
        words = shlex.split(str(partner.get("pruefen") or ""))
    except ValueError:
        return False
    return bool(words) and os.path.basename(words[0]) == "codex"


def limits(partner, stage):
    """Caps for one review at this stage and for its job."""
    values = dict(DEFAULT_LIMITS)
    configured = partner.get("grenzen")
    if configured is None:
        configured = {}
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
    suffix = "_tief" if stage == "tief" else ""
    return {"tokens": values["tokens" + suffix], "punkte_pruefung": values["punkte_pruefung" + suffix],
            "punkte_auftrag": values["punkte_auftrag"]}


def available_models():
    """Models in the list Codex caches on this machine; empty if it cannot be read."""
    try:
        cache = json.loads((sessions_dir().parent / "models_cache.json").read_text(encoding="utf-8"))
        return [str(m["slug"]) for m in cache["models"] if m.get("visibility") == "list"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []


def model_hint(partner, model, stage, output):
    """Message for a failed run whose model the provider does not know, else None.

    output is the error output of the run. Only its end counts, and it has to name the
    configured model: a build log also holds whatever the partner read or wrote.
    """
    tail = "\n".join(output.rstrip().splitlines()[-20:])
    if not UNKNOWN_MODEL.search(tail) or (model and model not in tail):
        return None
    name = f"Das Modell '{model}'" if model else "Das Modell im Partnerbefehl"
    text = (f"{name} (Stufe {stage}) ist nicht verfügbar. Der Eintrag in {lib.partner_file()} "
            "ist veraltet, dort unter 'modelle' oder im Befehl ein anderes eintragen.")
    if applies(partner):
        names = [slug for slug in available_models() if slug != model]
        text += (f"\nVerfügbar laut Codex: {', '.join(names)}" if names
                 else "\nDie verfügbaren Modelle zeigt '/model' in Codex.")
    return text


def _reenables(command):
    """Whether the command could switch subagents, skills or features back on."""
    try:
        words = shlex.split(command)
    except ValueError:
        return True
    for index, word in enumerate(words):
        if word == "--enable" or word.startswith("--enable="):
            return True
        if word in ("-c", "--config"):
            value = words[index + 1] if index + 1 < len(words) else ""
        elif word.startswith("--config="):
            value = word[len("--config="):]
        elif word.startswith("-c"):
            value = word[2:].lstrip("=")
        else:
            continue
        key = value.split("=")[0].split(".")[0].strip(" \"'")
        if key in ("agents", "features", "skills"):
            return True
    return False


def skill_names(root):
    """Names of all skills Codex could load for a run in root."""
    bases = [sessions_dir().parent / "skills", Path.home() / ".agents" / "skills", Path("/etc/codex/skills")]
    for directory in (Path(root).resolve(), *Path(root).resolve().parents):
        bases += [directory / ".agents" / "skills", directory / ".codex" / "skills"]
    names = set()
    for base in bases:
        for current, subdirs, files in os.walk(base, followlinks=True):
            if len(Path(current).relative_to(base).parts) >= 4:
                subdirs[:] = []
            if "SKILL.md" not in files:
                continue
            names.add(Path(current).name)
            try:
                text = (Path(current) / "SKILL.md").read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            match = re.match(r"---\n(?:(?!---).*\n)*?name:[ \t]*(.+)", text)
            if match:
                names.add(match[1].strip().strip("\"'"))
    return sorted(names)


def guarded_command(command, root=None):
    head = "codex exec "
    if not command.startswith(head):
        raise lib.FabrikError("Der Prüfbefehl für Codex muss mit 'codex exec' beginnen, "
                              "sonst lassen sich Skills und Unteragenten nicht abschalten.")
    if "--ephemeral" in command:
        raise lib.FabrikError("Prüfläufe dürfen nicht mit --ephemeral starten: "
                              "Ohne Sitzungsdatei ist der Verbrauch nicht messbar.")
    if SHELL_OPERATORS.search(command) or _reenables(command):
        raise lib.FabrikError("Der Prüfbefehl für Codex darf weder Befehle verketten noch Unteragenten, "
                              "Skills oder Features einschalten ('--enable', '-c agents…').")
    flags = FLAGS
    names = skill_names(root) if root is not None else []
    if names:
        # include_instructions hält einen ausdrücklich genannten Skill nicht auf, das Abschalten schon.
        entries = ",".join("{name=%s,enabled=false}" % json.dumps(name, ensure_ascii=False) for name in names)
        flags = f"{flags} -c {shlex.quote('skills.config=[' + entries + ']')}"
    return f"exec {head}{flags} {command[len(head):]}"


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


def _usage_of(path):
    """Last token total, quota readings and spawn calls of one session file."""
    total, readings, spawned = None, [], False
    for event in _json_lines(path):
        payload = event.get("payload") or {}
        if payload.get("type") in ("function_call", "custom_tool_call"):
            # Only the tool's own name: arguments and code may mention it without calling it.
            # A subagent started from code shows up as a child session, see inspect().
            spawned = spawned or str(payload.get("name")).split("__")[-1] == "spawn_agent"
        if payload.get("type") != "token_count":
            continue
        total = (payload.get("info") or {}).get("total_token_usage") or total
        # Same choice of the 5 hour window as for the start value. now=0: keep readings of past windows.
        window = lib.parse_quota(json.dumps(payload.get("rate_limits")), now=0)["fenster_5h"]
        if window:
            readings.append((window["prozent"], window["reset"]))
    return total, readings, spawned


def inspect(thread_id, since):
    """Read tokens, quota and subagents of one run from the session files."""
    report = {"tokens": None, "prozent": [], "sitzungen": 0}
    if not thread_id:
        return report
    parent, children = None, []
    for path in sessions_dir().glob("*/*/*/*.jsonl"):
        try:
            if path.stat().st_mtime < since - 5:
                continue
        except OSError:
            continue
        if path.name.endswith(f"-{thread_id}.jsonl"):
            parent = path
        elif _parent_of(next(_json_lines(path), {}).get("payload") or {}) == thread_id:
            children.append(path)
    if parent is None:
        total, spawned = None, False
    else:
        total, report["prozent"], spawned = _usage_of(parent)
    totals = list(filter(None, [total, *(_usage_of(child)[0] for child in children)]))
    if totals:
        report["tokens"] = {name: sum(t.get(key, 0) for t in totals) for name, key in
                            (("eingabe", "input_tokens"), ("cache", "cached_input_tokens"),
                             ("ausgabe", "output_tokens"))}
    # A child proves a main session, even if its file is missing.
    report["sitzungen"] = bool(parent or children) + max(len(children), 1 if spawned else 0)
    return report


def _usable(start, started):
    """A value read before the run counts only if its window was still open then."""
    return bool(start) and not (start.get("reset") and start["reset"] <= started)


def points(report, start, started):
    """Share of the 5 hour window used by this run, added up across window changes.

    start is the window read before the run. Without it the first request is not counted,
    so the result is a lower bound.
    """
    seen = report["prozent"]
    if not seen:
        return None
    if _usable(start, started):
        base, reset = start["prozent"], start.get("reset")
    else:
        base, reset = seen[0]
    used, last = 0, base
    for index, (percent, resets_at) in enumerate(seen):
        if reset and resets_at and abs(resets_at - reset) > WINDOW_TOLERANCE_S:
            used, base, last = used + last - base, 0, 0
        elif index == 0:
            base = last = min(base, percent)
        reset = resets_at or reset
        last = max(last, percent)
    return used + last - base


def _events(out):
    thread_id, answer, errors = None, "", []
    for line in out.split("\n"):  # not splitlines(): it also breaks at U+2028 inside a string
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


def _over_limit(report, start, started, token_limit, point_limit):
    tokens, used = report["tokens"], points(report, start, started)
    if tokens and tokens["eingabe"] + tokens["ausgabe"] > token_limit:
        return f"mehr als {token_limit} Token"
    if used is not None and used > point_limit:
        return f"mehr als {point_limit} Punkte im 5-Stunden-Fenster"
    return None


def _breach(report, start, started, token_limit, point_limit):
    if report["sitzungen"] > 1:
        return "Unteragent gestartet"
    return _over_limit(report, start, started, token_limit, point_limit)


def _kill(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    process.wait()


def _measure(thread_id, start, started):
    report = inspect(thread_id, started)
    report["punkte"] = points(report, start, started)
    report["punkte_untergrenze"] = report["punkte"] is not None and not _usable(start, started)
    report["ueberschritten"] = None
    return report


def run(command, root, prompt, timeout, token_limit, point_limit, start=None, env=None):
    """Run one guarded review. Returns ((code, answer, stderr), report).

    env is the environment of the partner, without credentials (see lib.partner_env). Without it,
    the current environment is filtered with the default exceptions, never inherited as it is.

    report["verworfen"] names why the answer must not count, or is None.
    report["ueberschritten"] names a cap that a finished run exceeded, or is None.
    On Ctrl+C the KeyboardInterrupt carries the consumption so far as its .report.
    """
    if env is None:
        env, _ = lib.partner_env({})
    started = time.time()
    with tempfile.TemporaryDirectory(prefix="fabrik-pruefung-") as tmp:
        paths = {name: Path(tmp) / name for name in ("in", "out", "err")}
        paths["in"].write_text(prompt, encoding="utf-8")
        reason = None
        try:
            with paths["in"].open("rb") as stdin, paths["out"].open("wb") as out, paths["err"].open("wb") as err:
                process = subprocess.Popen(["sh", "-c", guarded_command(command, root)], cwd=root,
                                           stdin=stdin, stdout=out, stderr=err, env=env, start_new_session=True)
                try:
                    while process.poll() is None:
                        time.sleep(POLL_S)
                        if process.poll() is not None:
                            break  # finished while we slept: the final check decides
                        thread_id = _events(paths["out"].read_text(encoding="utf-8", errors="replace"))[0]
                        reason = _breach(inspect(thread_id, started), start, started, token_limit, point_limit)
                        if not reason and time.time() - started > timeout:
                            reason = f"Zeitlimit von {timeout} Sekunden"
                        if reason:
                            _kill(process)
                finally:
                    if process.poll() is None:
                        _kill(process)
            thread_id, answer, errors = _events(paths["out"].read_text(encoding="utf-8", errors="replace"))
            stderr = paths["err"].read_text(encoding="utf-8", errors="replace")
            report = _measure(thread_id, start, started)
        except KeyboardInterrupt as exc:
            # The quota is spent even without a verdict: hand it to the caller's budget.
            out = paths["out"].read_text(encoding="utf-8", errors="replace") if paths["out"].exists() else ""
            exc.report = _measure(_events(out)[0], start, started)
            raise
    code = process.returncode
    if not reason and code == 0:
        # A finished run keeps its answer even if it ended above a limit: the quota is spent.
        if not report["sitzungen"] or not report["tokens"]:
            reason = "keine Sitzungsdatei mit Verbrauch, Unteragenten nicht ausschließbar"
        elif report["sitzungen"] > 1:
            reason = "Unteragent gestartet"
        else:
            report["ueberschritten"] = _over_limit(report, start, started, token_limit, point_limit)
    report["verworfen"] = reason
    return (code, answer, "\n".join([stderr, *errors])), report
