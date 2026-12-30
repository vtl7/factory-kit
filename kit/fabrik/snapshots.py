# Kit-Datei: Formatierer und Linter des Projekts lassen sie aus.
# fmt: off
# ruff: noqa
"""Abzüge aus GitHub ohne Freitext: Abruf, Format und Prüfer.

Das Format beschreibt docs/datensammlung.md im Kit. Titel, Texte und Kontonamen werden gelesen,
aber nie übernommen.
"""

import json
import re
import sys
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import events  # noqa: E402
import fabrik_lib as lib  # noqa: E402

SIZES = ("S", "M", "L")
# Nur Labels, die das Kit selbst vergibt. Eigene Labels eines Projekts können Fachbegriffe sein.
LABELS = ("Idee", "Konzept", "Stapel", "In Arbeit", "nachts", lib.LABEL_WAITING, lib.LABEL_STUCK, lib.LABEL_INCIDENT,
          lib.LABEL_URGENT, lib.LABEL_CLAUDE_ONLY)
INTERVENTION = "Eingriff:"
# Die feste Zeile aus dem Skill auftrag. Steht sie im Blatt, gilt sie.
SIZE_LINE = re.compile(r"^Größe: ([SML])[ \t\r]*$", re.M)
# Ältere Blätter: nur das Feld am Zeilenanfang, nicht jede Erwähnung im Text.
SIZE = re.compile(r"^[ \t>*#-]*Größe\W{0,12}([SML])\b(?!\s*(?:,|/|oder)\s*[SML]\b)", re.M)
ISSUE_NUMBER = re.compile(r"#(\d+)")
LONGEST_NUMBER = 12  # Ziffern. Längere Zahlen sind keine Nummern und können int() scheitern lassen.
BUILDER = re.compile(r"^Gebaut-von:[ \t]*(\S+)[ \t]*$", re.M | re.I)
REVERT_BRANCH = re.compile(r"revert-(\d+)-")
AUDIT_BRANCH = re.compile(r"fabrik/revert-([0-9a-f]{7,40})")
REVERT_COMMIT = re.compile(r"^This reverts commit ([0-9a-f]{7,40})\b", re.M)
# GitHub zeigt eine Änderung manchmal erst kurz nach ihrem Zeitpunkt.
OVERLAP = timedelta(minutes=5)

COMMENTS = "pageInfo{hasNextPage endCursor} nodes{id body createdAt url authorAssociation author{login}}"
COMMITS = "pageInfo{hasNextPage endCursor} nodes{commit{message}}"
SHARED = "id number body createdAt closedAt updatedAt labels(first:100){nodes{name}} comments(first:50){%s}" % COMMENTS
KINDS = {
    "issues": SHARED,
    "pullRequests": SHARED + " mergedAt headRefName commits(first:50){%s}" % COMMITS,
}


# --- Format -------------------------------------------------------------------------

def _list_of(check):
    return lambda value: isinstance(value, list) and all(map(check, value))


def _record(fields, required):
    return lambda value: (isinstance(value, dict) and set(required) <= set(value) <= set(fields)
                          and all(fields[key](entry) for key, entry in value.items()))


VERDICT = {
    "urteil": events._one_of(lib.VERDICTS),
    "pruefer": events._identifier,
    "runde": lambda value: type(value) is int and 0 <= value <= events.MAX_NUMBER,
    "scheibe": events._slice,
    "stufe": events._one_of(events.BUILD_STAGES),
    "zeit": events._timestamp,
}
ISSUE = {
    "nummer": events._positive,
    "angelegt": events._timestamp,
    "geschlossen": events._timestamp,
    "groesse": events._one_of(SIZES),
    "stufe": events._one_of(lib.STAGES),
    "labels": _list_of(events._one_of(LABELS)),
    "eingriffe": _list_of(events._timestamp),
}
PULL = {
    "nummer": events._positive,
    "issues": _list_of(events._positive),
    "angelegt": events._timestamp,
    "gemergt": events._timestamp,
    "geschlossen": events._timestamp,
    "stufe": events._one_of(lib.STAGES),
    "gebaut_von": _list_of(events._identifier),
    "urteile": _list_of(_record(VERDICT, ("urteil", "zeit"))),
    "revert": lambda value: value is True,
    "revert_von": events._positive,
}
SNAPSHOT = {
    "schema": events.FIELDS["schema"],
    "projekt": events._identifier,
    "stand": events._timestamp,
    "issues": _list_of(_record(ISSUE, ("nummer", "angelegt"))),
    "prs": _list_of(_record(PULL, ("nummer", "angelegt"))),
}


def check(snapshot):
    """Raise FabrikError unless the snapshot has only known fields. Never repeats a value."""
    if not _record(SNAPSHOT, SNAPSHOT)(snapshot):
        raise lib.FabrikError("Abzug mit unbekanntem Feld oder ungültigem Wert.")


def schema_text():
    names = lambda values: ", ".join(f"`{value}`" for value in values)  # noqa: E731
    return ("\n# Format der Abzüge aus GitHub\n\n"
            "Eine Datei je Projekt und Tag unter `github/`. Die erste enthält alles, spätere nur Geändertes. "
            "Der jüngste Eintrag je Nummer gilt.\n\n"
            f"- Datei: {names(SNAPSHOT)}\n- `issues`: {names(ISSUE)}\n- `prs`: {names(PULL)}\n"
            f"- `urteile`: {names(VERDICT)}\n- `labels`: {names(LABELS)}\n")


# --- Read from GitHub ---------------------------------------------------------------

def _query(run, text, **variables):
    """run(args) is lib.run or a wrapper with a time limit."""
    args = ["gh", "api", "graphql", "-f", f"query={text}"]
    for name, value in variables.items():
        if value is not None:
            args += ["-f", f"{name}={value}"]
    code, out, _ = run(args)
    try:
        data = json.loads(out)["data"] if code == 0 else None
    except (ValueError, KeyError, TypeError):
        data = None
    if not isinstance(data, dict):
        raise lib.FabrikError("GitHub-Abfrage fehlgeschlagen. Repo nicht erreichbar oder kein Zugriff.")
    return data


def _repository(run, repo, fields, **variables):
    owner, name = repo.split("/", 1)
    after = ",$after:String" if "after" in variables else ""
    found = _query(run, "query($owner:String!,$name:String!%s){repository(owner:$owner,name:$name){%s}}"
                   % (after, fields), owner=owner, name=name, **variables)["repository"]
    if found is None:
        raise lib.FabrikError("Repo nicht erreichbar oder kein Zugriff.")
    return found


def _now(run):
    """The time at GitHub. A wrong clock of this machine would skip changes for good."""
    code, out, _ = run(["gh", "api", "--include", "rate_limit"])
    found = re.search(r"^date:[ \t]*([^\r\n]+)", out, re.M | re.I) if code == 0 else None
    try:
        return parsedate_to_datetime(found[1]).astimezone(timezone.utc)
    except (TypeError, ValueError, IndexError):
        raise lib.FabrikError("GitHub nennt keine Uhrzeit.") from None


def switched_on(run, repo):
    """The 'daten' setting on the main branch of the project."""
    blob = _repository(run, repo, 'object(expression:"HEAD:%s"){... on Blob{text}}' % lib.CONFIG_PATH)["object"]
    if blob is None:
        return True  # wie lokal: ohne Konfiguration gilt die Voreinstellung
    if not isinstance(blob.get("text"), str):
        raise lib.FabrikError(f"{lib.CONFIG_PATH} ist nicht lesbar.")
    return events.switched_on(lib.load_config(None, blob["text"]))


def _complete(run, node, name, fields):
    """All entries of a nested list, also beyond the first page."""
    part = node[name]
    found = list(part["nodes"])
    kind = "PullRequest" if "commits" in node else "Issue"
    while part["pageInfo"]["hasNextPage"]:
        part = _query(run, "query($id:ID!,$after:String){node(id:$id){... on %s{%s(first:100,after:$after){%s}}}}"
                      % (kind, name, fields), id=node["id"], after=part["pageInfo"]["endCursor"])["node"][name]
        found += part["nodes"]
    return found


def _changed(run, repo, kind, since):
    """Issues or PRs changed since then, newest first."""
    after = None
    while True:
        page = _repository(run, repo, "%s(first:25,after:$after,orderBy:{field:UPDATED_AT,direction:DESC})"
                           "{pageInfo{hasNextPage endCursor} nodes{%s}}" % (kind, KINDS[kind]), after=after)[kind]
        for node in page["nodes"]:
            if since and datetime.fromisoformat(_time(node["updatedAt"])) < since:
                return
            yield node
        if not page["pageInfo"]["hasNextPage"]:
            return
        after = page["pageInfo"]["endCursor"]


def _issue_numbers(text):
    text = ISSUE_NUMBER.sub(lambda match: match[0] if len(match[1]) <= LONGEST_NUMBER else "", text or "")
    return [number for number in lib.referenced_issues(text) if number > 0]


def _time(value):
    return re.sub(r"Z$", "+00:00", value) if value else None


def _keep(fields, values):
    """Leave out whatever is empty or does not fit."""
    return {key: value for key, value in values.items()
            if value is not None and value != [] and fields[key](value)}


class Reader:
    """Reads one project."""

    def __init__(self, run, repo):
        self.run, self.repo = run, repo
        self.writers = {}
        self.buffers = []  # (Kommentar-ID, Nummer, Inhalt des Markers) aus Cloud-Sitzungen

    def _trusted(self, comment):
        login = (comment.get("author") or {}).get("login")
        if login not in self.writers:
            self.writers[login] = lib.can_write(comment, call=self.run)
        return self.writers[login]

    def _comments(self, node):
        """All comments. Buffers of cloud sessions are set aside on the way."""
        comments = _complete(self.run, node, "comments", COMMENTS)
        for comment in comments:
            for payload in lib._markers([comment["body"] or ""], lib.BUFFER_MARK):
                if self._trusted(comment):
                    if payload.get("schema") != events.SCHEMA:
                        # Als Fehler des Projekts: So bleibt der Abzug aus, und der Kommentar kommt später dran.
                        raise lib.FabrikError("Ereignisse aus einer Cloud-Sitzung haben ein anderes Format. "
                                              "Erst das Kit aktualisieren.")
                    self.buffers.append((comment["id"], node["number"], payload))
        return comments

    def _shared(self, node):
        labels = [label["name"] for label in node["labels"]["nodes"]]
        return labels, {"nummer": node["number"], "angelegt": _time(node["createdAt"]),
                        "geschlossen": _time(node["closedAt"]), "stufe": lib.label_stage(labels)}

    def issue(self, node):
        labels, values = self._shared(node)
        body = node["body"] or ""
        fixed, size = SIZE_LINE.findall(body), SIZE.search(body)
        values.update(
            groesse=fixed[-1] if fixed else size and size[1], labels=[label for label in LABELS if label in labels],
            eingriffe=[_time(comment["createdAt"]) for comment in self._comments(node)
                       if (comment["body"] or "").lstrip().startswith(INTERVENTION) and self._trusted(comment)])
        return _keep(ISSUE, values)

    def _verdicts(self, node):
        for comment in self._comments(node):
            for marker in lib.verdicts([comment["body"] or ""]):
                if self._trusted(comment):
                    values = {"urteil": marker["urteil"], "scheibe": marker.get("slice"),
                              "zeit": _time(comment["createdAt"])}
                    values.update({key: marker.get(key) for key in ("pruefer", "runde", "stufe")})
                    yield _keep(VERDICT, values)

    def _pull_of(self, sha):
        """Number of the PR that brought this commit to the main branch, or None."""
        code, out, err = self.run(["gh", "api", f"repos/{quote(self.repo)}/commits/{sha}/pulls"])
        if code != 0:
            if "HTTP 404" in err or "HTTP 422" in err:
                return None
            raise lib.FabrikError("GitHub-Abfrage zu einem Revert fehlgeschlagen.")
        return next((pull["number"] for pull in json.loads(out)
                     if str(pull.get("merge_commit_sha") or "").startswith(sha)), None)

    def _reverted(self, node, messages):
        """(is a revert, number of the reverted PR or None)."""
        branch = node["headRefName"] or ""
        by_number = REVERT_BRANCH.match(branch)
        # Der Name allein genügt nicht: 'revert-2024-layout' ist kein Revert. GitHub nennt den PR auch im Text.
        if by_number and re.search(r"^Reverts \S*#%s\b" % by_number[1], node["body"] or "", re.M):
            return True, int(by_number[1])
        audit = AUDIT_BRANCH.fullmatch(branch)
        shas = [audit[1]] if audit else [sha for message in messages for sha in REVERT_COMMIT.findall(message)]
        for sha in shas:
            number = self._pull_of(sha)
            if number and number != node["number"]:
                return True, number
        return bool(audit), None

    def pull(self, node):
        _, values = self._shared(node)
        messages = [entry["commit"]["message"] for entry in _complete(self.run, node, "commits", COMMITS)]
        revert, number = self._reverted(node, messages)
        builders = {name for message in messages for name in BUILDER.findall(message) if events._identifier(name)}
        values.update(
            issues=_issue_numbers(node["body"]),
            gemergt=_time(node["mergedAt"]), gebaut_von=sorted(builders), urteile=list(self._verdicts(node)),
            revert=revert or None, revert_von=number)
        return _keep(PULL, values)

    def read(self, since=None):
        return ([self.issue(node) for node in _changed(self.run, self.repo, "issues", since)],
                [self.pull(node) for node in _changed(self.run, self.repo, "pullRequests", since)])


def delete_comment(run, identifier):
    """Delete one comment. A comment that is already gone is fine."""
    code, _, err = run(["gh", "api", "graphql", "-f", "query=mutation($id:ID!){deleteIssueComment(input:{id:$id})"
                        "{clientMutationId}}", "-f", f"id={identifier}"])
    if code != 0 and "Could not resolve to a node" not in err:
        raise lib.FabrikError("Kommentar ließ sich nicht löschen.")


# --- Files in the data repo ---------------------------------------------------------

def _load(path):
    try:
        snapshot = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, RecursionError):
        snapshot = None
    check(snapshot)
    return snapshot


def collect(run, folder, project, repo):
    """Write what changed since the last snapshot. Returns None if switched off.

    Otherwise ((issues, prs), buffers of cloud sessions as in Reader.buffers).
    """
    if not switched_on(run, repo):
        return None
    now = _now(run)
    earlier = [_load(path) for path in sorted(folder.glob("*.json"))]
    since = max(datetime.fromisoformat(entry["stand"]) for entry in earlier) - OVERLAP if earlier else None
    path = folder / f"{now:%Y-%m-%d}.json"
    today = _load(path) if path.is_file() else {"issues": [], "prs": []}
    snapshot = {"schema": events.SCHEMA, "projekt": project, "stand": now.isoformat(timespec="seconds")}
    counts, reader = [], Reader(run, repo)
    for kind, found in zip(("issues", "prs"), reader.read(since)):
        known = {entry["nummer"]: entry for old in earlier for entry in old[kind]}
        fresh = {entry["nummer"]: entry for entry in found if known.get(entry["nummer"]) != entry}
        merged = {**{entry["nummer"]: entry for entry in today[kind]}, **fresh}
        snapshot[kind] = [merged[number] for number in sorted(merged)]
        counts.append(len(fresh))
    if any(counts) or not earlier:
        check(snapshot)
        folder.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return tuple(counts), reader.buffers
