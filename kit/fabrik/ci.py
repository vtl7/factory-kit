#!/usr/bin/env python3
# Kit-Datei: Formatierer und Linter des Projekts lassen sie aus.
# fmt: off
# ruff: noqa
"""Wait for the CI of a PR over REST. Replaces 'gh pr checks --watch', which needs GraphQL.

Usage:
  ci.py wait --pr N [--timeout SECONDS]

Exit codes:
  0  every check is green, the gate included
  1  at least one check is red
  2  state not readable, or the PR is closed
  3  the gate did not show up
  9  still running, call again
"""

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fabrik_lib as lib  # noqa: E402
import sessions  # noqa: E402

GREEN, RED, UNREADABLE, MISSING, RUNNING = 0, 1, 2, 3, 9
PASSED = ("success", "neutral", "skipped")
INTERVAL_S = 15
MISSING_S = 120  # so lange darf es dauern, bis GitHub das Gate anlegt
MAX_ERRORS = 3
ACTIONS = "github-actions"


def _suite(check):
    return (check.get("check_suite") or {}).get("id")


def evaluate(runs, checks):
    """(exit code, names of the checks behind it) for one commit.

    runs: workflow runs, checks: check runs and commit statuses, the newest last.
    """
    newest = {}
    for run in sorted(runs, key=lambda entry: entry["id"]):
        newest[run.get("workflow_id"), run.get("event")] = run
    # Ein neuer Lauf ersetzt den alten, auch wenn der rot war oder abgebrochen wurde.
    replaced = {run["check_suite_id"] for run in runs} - {run["check_suite_id"] for run in newest.values()}
    current = {}
    for check in checks:
        if "context" in check:
            state = check["state"].lower()
            current["status", check["context"]] = (check["context"], None if state == "pending" else state)
        elif _suite(check) not in replaced:
            app = (check.get("app") or {}).get("slug")
            done = (check.get("status") or "").lower() == "completed"
            state = (check.get("conclusion") or "failure").lower() if done else None
            current[app, _suite(check) if app == ACTIONS else None, check["name"]] = (check["name"], state)
    results = list(current.values())
    for run in newest.values():
        # Der Lauf zählt neben seinen Jobs: Ein Job mit 'needs' erscheint erst, wenn der vorige fertig ist.
        done = (run.get("status") or "").lower() == "completed"
        state = (run.get("conclusion") or "failure").lower() if done else None
        if state is None or state not in PASSED:
            results.append((f"{run.get('name') or 'Workflow'} (Lauf {run['id']})", state))
    running = [name for name, state in results if state is None]
    red = [f"{name}: {state}" for name, state in results if state and state not in PASSED]
    if running:
        return RUNNING, running
    if red:
        return RED, red
    gate = lib.gate_state([check for check in checks if "context" in check or _suite(check) not in replaced])
    return {"success": (GREEN, []), "missing": (MISSING, [])}.get(gate, (RED, [f"{lib.GATE_CHECK_NAME}: {gate}"]))


def read(number, cwd=None):
    """(PR, exit code, names) for the current head of the PR."""
    pull = lib.pull(number, cwd=cwd)
    if pull.get("state") == "closed":
        return pull, UNREADABLE, []
    sha = pull["head"]["sha"]
    runs = lib.rest_list(f"/actions/runs?head_sha={sha}", key="workflow_runs", cwd=cwd)
    return (pull, *evaluate(runs, lib.commit_checks(sha, cwd=cwd)))


def wait(number, seconds, cwd=None):
    start = time.monotonic()
    errors, missing = 0, {}
    while True:
        try:
            pull, code, names = read(number, cwd)
            errors = 0
        except lib.FabrikError:
            errors += 1
            if errors >= MAX_ERRORS:  # ein einzelner Aussetzer beendet das Warten nicht
                raise
            code = None
        now = time.monotonic()
        if code is not None:
            sha = pull["head"]["sha"]
            where = f"PR #{pull['number']}, Commit {sha}"
            if code == GREEN:
                print(f"CI grün: {where}")
                return code
            if code == RED:
                print(f"CI rot: {where}\n" + "\n".join(f"- {name}" for name in names))
                return code
            if code == UNREADABLE:
                print(f"{where}: Der PR ist geschlossen, es gibt nichts abzuwarten.", file=sys.stderr)
                return code
            if code == MISSING and now - missing.setdefault(sha, now) >= MISSING_S:
                conflict = pull.get("mergeable") is False
                print(f"CI fehlt: {where}. {lib.GATE_CHECK_NAME} ist nicht angelaufen. "
                      + ("Der PR hat Konflikte mit dem Hauptzweig, dann startet GitHub keine Prüfungen."
                         if conflict else "Läuft der Workflow 'fabrik' in diesem Repo?"))
                return code
        remaining = seconds - (now - start)
        if remaining <= 0:
            what = f" ({', '.join(names)})" if code == RUNNING else ""
            print(f"CI läuft noch{what}. Erneut aufrufen: ci.py wait --pr {number}")
            return RUNNING
        time.sleep(min(INTERVAL_S, remaining))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Auf die CI eines PR warten")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("wait", help="Wartet, bis alle Prüfungen fertig sind")
    p.add_argument("--pr", type=int, required=True)
    p.add_argument("--timeout", type=int, default=540, metavar="SEKUNDEN")
    args = parser.parse_args(argv)
    try:
        root = lib.repo_root()
        sessions.note(root)
        return wait(args.pr, args.timeout, root)
    except lib.FabrikError as exc:
        print(f"CI: {exc}", file=sys.stderr)
        return UNREADABLE


if __name__ == "__main__":
    sys.exit(main())
