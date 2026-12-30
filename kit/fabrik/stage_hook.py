#!/usr/bin/env python3
# Kit-Datei: Formatierer und Linter des Projekts lassen sie aus.
# fmt: off
# ruff: noqa
"""PreToolUse hook on Bash: decides merge, push to main and ship by risk stage.

  no verdict APPROVE for the PR head  -> deny (every stage)
  gate check not green                -> deny
  T0, T1                              -> pass (normal permission flow)
  T2                                  -> ask once
  T3                                  -> ask, every time

The hook only sees the command text. A merge hidden in a wrapper script passes it; the CI step
after the merge reports such merges (merge_audit.py).
"""

import json
import os
import re
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fabrik_lib as lib  # noqa: E402
import risk  # noqa: E402

SEGMENT_SPLIT = re.compile(r"&&|\|\||[;|\n()]")
MERGE_VALUE_FLAGS = {"-R", "--repo", "-t", "--subject", "-b", "--body", "-F", "--body-file",
                     "-A", "--author-email", "--match-head-commit"}
API_MERGE = re.compile(r"repos/(\S+?)/pulls/([^/\s]+)/merge(?![\w/-])")
AUTO_MERGE = re.compile(r"pulls/[^/\s]+/ccr/auto_merge")
PASS, ASK, DENY = "pass", "ask", "deny"
ORDER = (PASS, ASK, DENY)


def _tokens(segment):
    try:
        return shlex.split(segment)
    except ValueError:
        return segment.split()


def _as_list(value):
    if not value:
        return []
    return [value] if isinstance(value, str) else [v for v in value if v]


def implicit_push_targets(root, current_branch):
    """Branches a 'git push' without refspec updates, or None if git config makes it unclear."""
    code, out, _ = lib.run(["git", "config", "--get-regexp", r"^remote\..*\.push$"], cwd=root)
    if code == 0 and out.strip():
        return None  # remote.<name>.push decides: do not guess
    code, out, _ = lib.run(["git", "config", "--get", "push.default"], cwd=root)
    mode = out.strip() if code == 0 else "simple"
    if mode == "matching":
        return None
    if mode in ("upstream", "tracking"):
        code, out, _ = lib.run(["git", "config", "--get", f"branch.{current_branch}.merge"], cwd=root)
        merge = out.strip() if code == 0 else ""
        if not merge.startswith("refs/heads/"):
            return None  # upstream push without a readable target: do not guess
        return {merge[len("refs/heads/"):]}
    return {current_branch}


def _push_destinations(tokens, current_branch, implicit=None):
    after = tokens[tokens.index("push") + 1:]
    if "--all" in after or "--mirror" in after:
        return None  # every branch, the main branch included
    positional = [t for t in after if not t.startswith("-")]
    if len(positional) <= 1:  # 'git push' or 'git push origin': decided by git config
        return implicit if implicit != "unset" else {current_branch}
    dests = set()
    for spec in positional[1:]:
        spec = spec.lstrip("+")
        dest = spec.split(":")[-1] if ":" in spec else spec
        dest = dest.replace("refs/heads/", "")
        dests.add(current_branch if dest == "HEAD" else dest)
    return dests


def _pr_merge(args):
    """(ref, repo) if these arguments of gh are a 'pr merge', else None."""
    words, repo, i = [], None, 0
    while i < len(args):
        flag = re.fullmatch(r"--repo(?:=(.*))?|-[dmrs]*R=?(.*)", args[i])
        if flag:
            repo = flag.group(1) or flag.group(2)
            if not repo:  # der Wert folgt als eigenes Argument
                i += 1
                repo = args[i] if i < len(args) else ""
        elif args[i] in MERGE_VALUE_FLAGS:
            i += 1
        elif not args[i].startswith("-"):
            words.append(args[i])
        i += 1
    return (words[2] if len(words) > 2 else None, repo) if words[:2] == ["pr", "merge"] else None


def find_targets(command, ship_commands=None, main_branches="main", current_branch=None,
                 implicit="unset"):
    """Return [(kind, detail)] for merge, auto-merge, push-main and ship steps in a command."""
    command = command.replace("\\\n", " ")
    ships = _as_list(ship_commands)
    mains = set(_as_list(main_branches))
    here, exported, targets = (None, "{owner}/{repo}"), None, []

    def merge(ref, repo, default=None):
        target = ("merge", {"ref": ref, "repo": default if repo in here and default else repo})
        if target not in targets:
            targets.append(target)

    if AUTO_MERGE.search(command):
        targets.append(("auto-merge", {}))
    for segment in SEGMENT_SPLIT.split(command):
        tokens = _tokens(segment.strip())
        if not tokens:
            continue
        names = [Path(token).name for token in tokens]
        # Nur eine echte Zuweisung zählt, nicht dieselben Zeichen in einem Text hinter gh.
        before = tokens[:names.index("gh")] if "gh" in names else tokens if tokens[0] == "export" else []
        assigned = next((token.split("=", 1)[1] for token in before if token.startswith("GH_REPO=")), exported)
        if tokens[0] == "export":
            exported = assigned
        if "gh" in names or "curl" in names:
            for match in filter(None, map(API_MERGE.search, tokens)):  # auch mit Variablen im Pfad
                merge(match.group(2), match.group(1), assigned)
        for i, name in enumerate(names):
            found = _pr_merge(tokens[i + 1:]) if name == "gh" else None
            if found:
                merge(*found, assigned)
        if "git" in names and "push" in tokens:
            dests = _push_destinations(tokens, current_branch, implicit)
            if dests is None or dests & mains:
                targets.append(("push-main", {}))
        if any(_is_ship(segment, tokens, ship) for ship in ships):
            targets.append(("ship", {}))
    # Zuletzt der ganze Text: Ein Merge kann auch in einem anderen Programm stecken.
    for match in re.finditer(r"repos/([^/\s]+/[^/\s]+)/pulls/(\d+)/merge(?![\w/-])", command):
        seen = [detail["ref"] for kind, detail in targets if kind == "merge"]
        if match.group(1) not in here or match.group(2) not in seen:
            merge(match.group(2), match.group(1))
    return targets


def _is_ship(segment, tokens, ship_command):
    if ship_command.strip() in segment:
        return True
    script = _tokens(ship_command)[0] if _tokens(ship_command) else ""
    if "/" in script or "." in Path(script).name:
        return any(Path(t).name == Path(script).name for t in tokens)
    return False


def decide_pr(info, config, action="Merge"):
    """Verdict, gate and stage of one PR. Used for merging it and for shipping it."""
    head = info["head_sha"]
    verdict = lib.final_verdict_for(info["comments"], head)
    if not verdict:
        partial = lib.verdict_for(info["comments"], head)
        if partial:
            return DENY, f"{action} gesperrt: nur Zwischenurteil für Scheibe {partial['slice']}."
        return DENY, (f"{action} gesperrt: kein Prüfurteil für Commit {head[:7]} von PR "
                      f"#{info['number']}. Erst den Skill pruefen ausführen.")
    if verdict["urteil"] != "APPROVE":
        return DENY, f"{action} gesperrt: Prüfurteil {verdict['urteil']} für {head[:7]}."
    gate = lib.gate_state(info["checks"])
    if gate != "success":
        hint = f" Warten mit 'python3 .claude/fabrik/ci.py wait --pr {info['number']}'." if gate == "pending" else ""
        return DENY, f"{action} gesperrt: Gate ({lib.GATE_CHECK_NAME}) ist {gate}.{hint}"
    computed = risk.classify(info["files"], config)
    stage = lib.stage_max(lib.label_stage(info["labels"]), computed["stage"])
    reason = f"PR #{info['number']} ist {stage} ({', '.join(computed['categories'])})"
    if stage in ("T2", "T3"):
        return ASK, f"{reason}: {action} braucht deine Bestätigung."
    return PASS, reason


def decide_merge(info, config, cwd=None):
    decision, reason = decide_pr(info, config, "Merge")
    # Only before the merge: afterwards a ticked box in the order sheet must not block shipping.
    if decision != DENY and lib.basis_changed(lib.final_verdict_for(info["comments"], info["head_sha"]),
                                              info["body"], cwd=cwd, repo=info["repo"]):
        return DENY, (f"Merge gesperrt: Auftragsblatt, PR-Text oder verknüpftes Issue von PR #{info['number']} "
                      "passt nicht mehr zum Prüfurteil. Erneut prüfen lassen. Wurde mit --issue geprüft, "
                      "muss der PR-Text genau dieses Issue nennen (Refs #N).")
    return decision, reason


def decide_ship(root, config):
    sha = lib.git(["rev-parse", "HEAD"], cwd=root).strip()
    try:
        pulls = lib.gh_json(["api", f"repos/{{owner}}/{{repo}}/commits/{sha}/pulls"], cwd=root) or []
    except lib.FabrikError:
        pulls = []
    if not pulls:
        return DENY, (f"Ship gesperrt: zu Commit {sha[:7]} gibt es keinen PR und damit kein "
                      "Prüfurteil.")
    return decide_pr(lib.pr_info(pulls[0]["number"], cwd=root), config, "Ship")


def default_branch(root):
    """Main branch name from the remote, not from the (changeable) working config."""
    code, out, _ = lib.run(["git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"], cwd=root)
    if code == 0 and out.strip().startswith("origin/"):
        return out.strip()[len("origin/"):]
    for name in ("main", "master"):
        if lib.run(["git", "rev-parse", "--verify", "--quiet", f"origin/{name}"], cwd=root)[0] == 0:
            return name
    return "main"


def load_configs(root):
    """(trusted, working, error): trusted is the config on the remote main branch."""
    try:
        working = lib.load_config(root)
    except lib.FabrikError:
        working = None
    main_branch = default_branch(root)
    code, text, _ = lib.run(["git", "show", f"origin/{main_branch}:{lib.CONFIG_PATH}"], cwd=root)
    trusted, error = None, None
    if code == 0:
        try:
            trusted = lib.load_config(root, text)
        except lib.FabrikError as exc:
            error = f"Konfiguration auf {main_branch} nicht lesbar ({exc})"
    return trusted, working, main_branch, error


def decide(command, root):
    """Return (decision, reason) for a Bash command."""
    trusted, working, main_branch, error = load_configs(root)
    configs = [c for c in (trusted, working) if c]
    if not configs and not error:
        return PASS, ""
    code, out, _ = lib.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=root)
    current = out.strip() if code == 0 else None
    mains = {main_branch} | {c["main_branch"] for c in configs}
    implicit = implicit_push_targets(root, current) if "push" in command else "unset"
    targets = find_targets(command, [c.get("ship") for c in configs], sorted(mains), current,
                           implicit)
    if not targets:
        return PASS, ""
    if error:
        return DENY, f"Stufen-Hook: {error}."
    config = trusted or working
    results = []
    for kind, detail in targets:
        try:
            if kind == "merge":
                info = lib.pr_info(detail["ref"], detail["repo"], cwd=root)
                results.append(decide_merge(info, config, root))
            elif kind == "auto-merge":
                results.append((DENY, "Auto-Merge über die Cloud-Route ist gesperrt. Erst Prüfurteil und "
                                      "grünes Gate abwarten, dann mergen."))
            elif kind == "push-main":
                results.append((DENY, f"Direkter Push auf {main_branch} ist gesperrt. "
                                      "Weg über PR und Merge."))
            elif kind == "ship":
                results.append(decide_ship(root, config))
        except lib.FabrikError as exc:
            results.append((DENY, f"Stufen-Hook: Stand nicht lesbar ({exc})."))
    worst = max(results, key=lambda r: ORDER.index(r[0]))
    reasons = " ".join(r[1] for r in results if r[0] == worst[0])
    return worst[0], reasons


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return 0
    if data.get("tool_name") != "Bash":
        return 0
    command = (data.get("tool_input") or {}).get("command") or ""
    try:
        root = lib.repo_root(data.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR"))
    except lib.FabrikError:
        root = None
    if root is not None:
        decision, reason = decide(command, root)
        if decision != PASS:
            print(json.dumps({"hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": decision,
                "permissionDecisionReason": reason,
            }}, ensure_ascii=False), flush=True)  # erst die Sperre, dann das Mitschreiben
    try:
        import sessions
        sessions.record(data)
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
