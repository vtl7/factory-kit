"""Test helpers: temporary git repos and a fake gh."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
KIT_SCRIPTS = ROOT / "kit" / "fabrik"
sys.path.insert(0, str(KIT_SCRIPTS))

import fabrik_lib as lib  # noqa: E402

# Laufen die Tests in einer Claude-Sitzung, dürfen die Skripte trotzdem nichts Echtes mitschreiben.
os.environ.pop("CLAUDE_CODE_SESSION_ID", None)

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}

CONFIG = """check: "python3 -c 'import sys; sys.exit(0)'"
test_cmd: "python3 {files}"
test_paths:
  - tests/
protected_paths:
  - locked/
main_branch: main
"""


def git(cwd, *args):
    env = {**os.environ, **GIT_ENV}
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True,
                          text=True).stdout


def git_version():
    """Version of the git on PATH as a tuple, e.g. (2, 43, 0)."""
    out = subprocess.run(["git", "--version"], capture_output=True, text=True, check=True).stdout
    return tuple(int(part) for part in re.findall(r"\d+", out.split()[2])[:3])


class RepoCase(unittest.TestCase):
    """A fresh git repo with an origin/main ref, config committed on main."""

    config = CONFIG

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fabrik-test-"))
        self.usage_log = self.tmp / "usage.jsonl"
        patcher = mock.patch.dict(os.environ, FABRIK_USAGE_LOG=str(self.usage_log),
                                  FABRIK_DATEN_FILE=str(self.tmp / "daten.yml"),
                                  FABRIK_PROJECTS_FILE=str(self.tmp / "projekte.json"))
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("CLAUDE_CODE_REMOTE", None)  # die Tests laufen auch in Cloud-Sitzungen
        for name in ("GH_REPO", "GH_HOST"):
            os.environ.pop(name, None)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        if self.config is not None:
            self.write(".fabrik/fabrik.yml", self.config)
        self.write("README.md", "start\n")
        self.commit("start")
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(self.repo, "checkout", "-q", "-b", "work")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def usage(self):
        return [json.loads(line) for line in self.usage_log.read_text().splitlines()]

    def write(self, path, text):
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def commit(self, message):
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", message)
        return git(self.repo, "rev-parse", "HEAD").strip()


GRAPHQL = ("pr", "issue", "label", "repo")
PAGE = 100


class FakeGh:
    """Replaces fabrik_lib._run_impl: answers gh calls, passes everything else through.

    pull() and issue() describe the state at GitHub, in the shape of pr_json(). Reads over REST are
    answered from it, page by page. Writes over REST succeed and are kept in writes; write() sets
    another answer. Commands that need GraphQL fail as in a cloud session, unless a test answers
    them with on().
    """

    def __init__(self):
        self.calls = []
        self.handlers = []
        self.state = {}
        self.writes = []  # (METHOD /path, data)
        self.writers = []
        self.missing_labels = set()
        self.real = lib._run_impl

    def on(self, prefix, result):
        """result: str/dict/list (stdout as JSON), or callable(args) -> (code, out, err)."""
        self.handlers.append((list(prefix), result))
        return self

    def pull(self, data):
        """data: dict as from pr_json(), or callable() -> dict or (code, out, err)."""
        self.state["pull"] = data
        return self

    def issue(self, data):
        """data: dict with title, body, labels, comments, or callable(repo, number) -> the same or (code, out, err)."""
        self.state["issue"] = data
        return self

    def diff(self, data):
        """data: text, or callable() -> text."""
        self.state["diff"] = data
        return self

    def write(self, pattern, result):
        """Answer to writes whose 'METHOD /path' matches: data, or callable(data, number) -> data or (code, out, err)."""
        self.writers.append((pattern, result))
        return self

    def written(self, pattern=""):
        """Data of all writes whose 'METHOD /path' matches."""
        return [data for path, data in self.writes if re.search(pattern, path)]

    def labelled(self, number):
        """Label changes at an issue or PR in order: ("+", name) and ("-", name)."""
        changes = []
        for path, data in self.writes:
            if path == f"POST /issues/{number}/labels":
                changes += [("+", name) for name in data["labels"]]
            elif path.startswith(f"DELETE /issues/{number}/labels/"):
                changes.append(("-", unquote(path.rsplit("/", 1)[1])))
        return changes

    def __call__(self, args, cwd=None, input_text=None, timeout=None):
        if args[0] != "gh":
            return self.real(args, cwd=cwd, input_text=input_text, timeout=timeout)
        rest = list(args[1:])
        self.calls.append(rest)
        answer = self._rest(rest)
        if answer is not None:
            return answer
        writing = rest[0] == "api" and "--method" in rest
        for prefix, result in reversed(self.handlers):
            if rest[: len(prefix)] == prefix and not (writing and prefix == ["api"]):
                if callable(result):
                    return result(rest)
                out = result if isinstance(result, str) else json.dumps(result)
                return 0, out, ""
        if writing:
            return self._write(rest, input_text)
        if rest[0] in GRAPHQL or rest[:2] == ["api", "graphql"]:
            return 1, "", "HTTP 403: GitHub GraphQL is not available from Claude Code sessions"
        return 0, "", ""

    def called(self, *prefix):
        return [c for c in self.calls if c[: len(prefix)] == list(prefix)]

    def read(self, pattern):
        """Paths read over REST that match the pattern."""
        return [c[-1] for c in self.calls if c[0] == "api" and re.search(pattern, c[-1])]

    def _write(self, args, input_text):
        address = next(arg for arg in args if arg.startswith("repos/"))
        path = f"{args[args.index('--method') + 1]} /{address.split('/', 3)[3]}"
        data = (json.loads(input_text) if "--input" in args else
                dict(args[n + 1].split("=", 1) for n, arg in enumerate(args) if arg == "-f"))
        self.writes.append((path, data))
        number = re.search(r"/(?:issues|pulls)/(\d+)", path)
        for pattern, result in reversed(self.writers):
            if re.search(pattern, path):
                answer = result(data, int(number[1]) if number else None) if callable(result) else result
                return answer if isinstance(answer, tuple) else (0, json.dumps(answer or {}), "")
        return 0, json.dumps({"number": 1, "html_url": "https://github.com/o/r/issues/1"}), ""

    def _rest(self, args):
        label = re.fullmatch(r"repos/[^/]+/[^/]+/labels/([^/?]+)", args[-1])
        if label and "--method" not in args:
            name = unquote(label[1])
            return ((1, "", "gh: Not Found (HTTP 404)") if name in self.missing_labels
                    else (0, json.dumps({"name": name}), ""))
        if args[-1] == "repos/{owner}/{repo}" and "pull" in self.state:
            return 0, json.dumps({"default_branch": _get(self.state["pull"])["baseRefName"]}), ""
        match = re.fullmatch(r"repos/([^/]+/[^/]+)/(pulls|issues|commits|compare)([/?].*)", args[-1])
        if args[0] != "api" or "--method" in args or "-X" in args or not match:
            return None
        repo, kind, path = match.groups()
        path, _, query = path.partition("?")
        path = path.strip("/")
        number, _, part = path.partition("/")
        pull = self.state.get("pull")
        if kind == "issues" and "issue" in self.state and not (pull and part and number == str(_get(pull).get("number"))):
            source = self.state["issue"]
            data = source(repo, int(number)) if callable(source) else source
        elif kind == "commits" and part not in ("check-runs", "status") or pull is None:
            return None
        else:
            data = pull() if callable(pull) else pull
        if isinstance(data, tuple):
            return data
        if any("diff" in arg for arg in args[:-1]):
            diff = self.state.get("diff", "")
            return 0, diff() if callable(diff) else diff, ""
        found, key = _rest_answer(kind, path, part, query, data)
        if found is None:
            return 1, "", "gh: Not Found (HTTP 404)"
        if isinstance(found, dict):
            return 0, json.dumps(found), ""
        chunks = [found[n:n + PAGE] for n in range(0, len(found), PAGE)] or [[]]
        pages = [{"total_commits" if kind == "compare" else "total_count": len(found), key: chunk} if key else chunk
                 for chunk in chunks]
        if "--paginate" not in args:
            pages = pages[:1]
        return 0, "".join(map(json.dumps, pages)), ""  # wie gh ohne --slurp: Seite für Seite


def _get(data):
    data = data() if callable(data) else data
    return data if isinstance(data, dict) else {}


def _rest_answer(kind, path, part, query, data):
    """(answer, key): a dict, or a list with the key under which GitHub returns it."""
    if part == "comments":
        return [{"body": c.get("body"), "html_url": c.get("url"), "author_association": c.get("authorAssociation"),
                 "user": c.get("author")} for c in map(comment_json, data.get("comments") or [])], None
    if kind == "issues":
        return {"title": data.get("title", ""), "body": data.get("body"), "labels": data.get("labels") or []}, None
    checks = data.get("statusCheckRollup") or []
    if kind == "commits":
        if path.split("/")[0] != data["headRefOid"]:
            return None, None
        if part == "status":
            return [{**c, "state": c["state"].lower()} for c in checks if "context" in c], "statuses"
        return [{"id": n, **{k: v.lower() if k in ("status", "conclusion") and v else v for k, v in c.items()}}
                for n, c in enumerate(checks) if "context" not in c], "check_runs"
    commits = [{"sha": c.get("oid") or data["headRefOid"],
                "commit": {"message": f"{c['messageHeadline']}\n\n{c['messageBody']}"}}
               for c in data.get("commits") or []]
    if kind == "compare":
        return commits, "commits"
    if part == "commits":
        return commits[:250], None  # GitHub liefert hier nie mehr
    if part == "files":
        return [{"filename": f["path"]} for f in data["files"]], None
    repo = {"full_name": "/".join(data["url"].split("/")[3:5])}
    pull = {"number": data["number"], "body": data["body"], "html_url": data["url"], "labels": data["labels"],
            "changed_files": len(data["files"]), "commits": len(commits),
            "head": {"sha": data["headRefOid"], "ref": data["headRefName"], "repo": repo},
            "base": {"sha": data.get("baseRefOid"), "ref": data["baseRefName"], "repo": repo}}
    if not path:  # pulls?head=...: GitHub ignores a filter it cannot read
        return [pull], None
    return (pull if path == str(data["number"]) else None), None


def write_gh(path, pull, issue=None, diff=""):
    """A gh for subprocesses that answers like FakeGh with this state."""
    state = json.dumps([pull, issue or {}, diff])
    path.write_text(f"#!{sys.executable}\nimport json, sys\nsys.path.insert(0, {str(ROOT / 'tests')!r})\n"
                    "from helpers import FakeGh\n"
                    f"pull, issue, diff = json.loads({state!r})\n"
                    "code, out, err = FakeGh().pull(pull).issue(issue).diff(diff)(['gh', *sys.argv[1:]])\n"
                    "sys.stdout.write(out)\nsys.stderr.write(err)\nsys.exit(code)\n", encoding="utf-8")
    path.chmod(0o755)


def pr_json(number=7, sha="a" * 40, labels=(), files=(), comments=(), checks=None, body="Refs #3"):
    if checks is None:
        checks = [{"__typename": "CheckRun", "name": lib.GATE_CHECK_NAME,
                   "status": "COMPLETED", "conclusion": "SUCCESS"}]
    return {"number": number, "headRefOid": sha, "headRefName": "work", "baseRefName": "main",
            "labels": [{"name": n} for n in labels], "files": [{"path": f} for f in files],
            "comments": [comment_json(c) for c in comments], "statusCheckRollup": checks,
            "body": body, "state": "OPEN", "url": f"https://example.com/o/r/pull/{number}"}


def comment_json(comment, login="owner", association="OWNER"):
    """A comment as gh returns it. Dicts pass through, so a test can set the author itself."""
    if isinstance(comment, dict):
        return comment
    return {"body": comment, "author": {"login": login}, "authorAssociation": association,
            "url": "https://github.com/o/r/pull/7#issuecomment-1"}


def verdict_comment(verdict, sha="a" * 40, **extra):
    return lib.format_marker(lib.VERDICT_MARK, {"urteil": verdict, "sha": sha, **extra})


def quota_json(short=0, week=0, reset=None, week_reset=None):
    return json.dumps({"rate_limits": {
        "primary": {"used_percent": short, "window_minutes": 300, "resets_at": reset},
        "secondary": {"used_percent": week, "window_minutes": 10080, "resets_at": week_reset},
    }})
