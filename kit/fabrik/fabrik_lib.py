# Kit-Datei: Formatierer und Linter des Projekts lassen sie aus.
# fmt: off
# ruff: noqa
"""Shared helpers for the Fabrik kit scripts: config, path patterns, git and gh calls.

Standard library only, Python 3.9+. Every script in this folder imports this module.
"""

import argparse
import hashlib
import json
import math
import os
import re
import shlex
import signal
import subprocess
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

CONFIG_PATH = ".fabrik/fabrik.yml"
STAGES = ("T0", "T1", "T2", "T3")
GATE_CHECK_NAME = "fabrik-gate"
VERDICTS = ("APPROVE", "CHANGES", "ESCALATE")
VERDICT_MARK = "fabrik-urteil"
DEEP_MARK = "fabrik-tief"
LABEL_URGENT = "Dringend"
QUOTA_TIMEOUT_S = 30
PARTNER_LIMIT = 14
LIMIT_MESSAGE = re.compile(
    r"\b(?:usage|rate)[ -]limit\s+(?:reached|exceeded)\b"
    r"|\b(?:hit|reached|exceeded) (?:your |the )?(?:usage|rate)[ -]limit\b"
    r"|(?:^|:)\s*usage[ -]limit\s*(?:$|[.!:])", re.I)
RESET_MARK = "fabrik-reset"
BUFFER_MARK = "fabrik-puffer"
LABEL_CLAUDE_ONLY = "Prüfung: Claude allein"
LABEL_WAITING = "Wartet auf dich"
LABEL_STUCK = "Festgefahren"
LABEL_INCIDENT = "Vorfall"
MAX_ROUNDS = 3
COMMENT_URL = re.compile(r"https?://([^/]+)/([^/]+/[^/]+)/(?:pull|issues)/")

DEFAULTS = {
    "check": None,
    "setup": None,
    "test_cmd": None,
    "test_fail_codes": [1, 2],
    "test_paths": ["tests/", "test/"],
    "protected_paths": [],
    "ship": None,
    "verify": None,
    "equivalence": None,
    "main_branch": "main",
    "timeout_s": 1800,
    "risk": {},
    "extra_categories": {},
    "repos": [],
    "commit_trailers": [],
    "daten": "an",
    "cloud_kommentare": "aus",
}


class FabrikError(Exception):
    """A config or environment problem the caller should report in plain words."""


# --- Minimal YAML subset -------------------------------------------------------------
# Supports what fabrik.yml and partner.yml need: nested maps, block lists, inline lists,
# quoted and plain scalars, comments. Anything fancier is a FabrikError.

# Kommentare und Inline-Listen liest ein kleiner Zustandsautomat:
#   - Ein Wert beginnt nach "schlüssel:", nach "- " oder nach "[" und "," einer Inline-Liste.
#   - Nur am Beginn eines Werts öffnet ein Anführungszeichen ein Zitat. Mitten im Wert ist es
#     ein gewöhnliches Zeichen (owner's, a 'b).
#   - Ein Kommentar beginnt nur bei " #" (oder "#" am Zeilenanfang) außerhalb eines Zitats.

def _quote_end(text, i):
    """Index after the quote that opens at text[i]; doubled '' and \\x stay inside."""
    quote, j = text[i], i + 1
    while j < len(text):
        if quote == '"' and text[j] == "\\":
            j += 2
            continue
        if text[j] == quote:
            if quote == "'" and text[j + 1:j + 2] == "'":
                j += 2
                continue
            return j + 1
        j += 1
    return len(text)


def _scan_value(text, start):
    """Walk a value from start. Returns (comment_index, item_boundaries) where comment_index is
    where a comment begins (or len(text)) and item_boundaries are the commas of an inline list."""
    # inner zählt Klammern innerhalb eines unzitierten Eintrags (Glob wie a[bc].md): Sie
    # gehören zum Wert, ihr Komma trennt nichts, ihr "]" schließt die Liste nicht.
    value_start, depth, inner, commas, i = True, 0, 0, [], start
    while i < len(text):
        ch = text[i]
        if ch == "#" and (i == 0 or text[i - 1].isspace()):
            return i, commas
        if ch.isspace():
            i += 1
            continue
        if value_start and ch in "\"'":
            i, value_start = _quote_end(text, i), False
            continue
        if value_start and ch == "[":
            depth += 1
            i += 1
            continue
        if depth and ch == "[":
            inner += 1
        elif depth and inner and ch == "]":
            inner -= 1
        elif depth and not inner and ch == ",":
            commas.append(i)
            value_start = True
            i += 1
            continue
        elif depth and ch == "]":
            depth -= 1
        value_start = False
        i += 1
    return len(text), commas


def _value_start(line):
    """Where the value of a block line begins: after "- " of a list item or after the key's colon."""
    stripped = line.lstrip()
    indent = len(line) - len(stripped)
    if stripped == "-" or stripped.startswith("- "):
        return indent + 1
    if stripped.startswith("#"):
        return indent
    colon = line.find(":", indent)
    return colon + 1 if colon != -1 else indent


def _strip_comment(line):
    return line[:_scan_value(line, _value_start(line))[0]].rstrip()


def _split_inline(inner):
    _, commas = _scan_value("[" + inner + "]", 0)
    bounds = [-1] + [c - 1 for c in commas] + [len(inner)]
    return [inner[a + 1:b] for a, b in zip(bounds, bounds[1:])]


def _scalar(text):
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] == '"':
        try:
            return json.loads(text)
        except ValueError:
            return text[1:-1]
    if len(text) >= 2 and text[0] == text[-1] == "'":
        return text[1:-1].replace("''", "'")
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        return [_scalar(part) for part in _split_inline(inner)] if inner else []
    if text in ("", "~", "null"):
        return None
    if text in ("true", "false"):
        return text == "true"
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    if text == "{}":
        return {}
    if text.startswith("{"):
        raise FabrikError(f"YAML: Inline-Maps werden nicht unterstützt: {text}")
    return text


def load_yaml(text):
    lines = []
    for raw in text.splitlines():
        line = _strip_comment(raw)
        if line.strip():
            if "\t" in line[: len(line) - len(line.lstrip())]:
                raise FabrikError("YAML: Tabs zur Einrückung sind nicht erlaubt")
            lines.append((len(line) - len(line.lstrip()), line.strip()))
    value, pos = _parse_block(lines, 0, 0)
    if pos != len(lines):
        raise FabrikError(f"YAML: unerwartete Einrückung bei '{lines[pos][1]}'")
    return value if value is not None else {}


def _parse_block(lines, pos, indent):
    if pos >= len(lines) or lines[pos][0] < indent:
        return None, pos
    indent = lines[pos][0]
    if lines[pos][1].startswith("- ") or lines[pos][1] == "-":
        result = []
        while pos < len(lines) and lines[pos][0] == indent and lines[pos][1].startswith("-"):
            result.append(_scalar(lines[pos][1][1:]))
            pos += 1
        return result, pos
    result = {}
    while pos < len(lines) and lines[pos][0] == indent:
        key, sep, rest = lines[pos][1].partition(":")
        if not sep:
            raise FabrikError(f"YAML: Zeile ohne Doppelpunkt: '{lines[pos][1]}'")
        pos += 1
        if rest.strip():
            result[key.strip()] = _scalar(rest)
        else:
            child, pos = _parse_block(lines, pos, indent + 1)
            result[key.strip()] = child
    return result, pos


# --- Config --------------------------------------------------------------------------

def partner_file():
    return Path(os.environ.get("FABRIK_PARTNER_FILE")
                or Path.home() / ".config" / "fabrik" / "partner.yml")


def load_partner(include_disabled=False):
    """Liest den Partnereintrag des Rechners."""
    path = partner_file()
    if not path.is_file():
        return None
    data = load_yaml(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise FabrikError(f"{path}: Partnereintrag muss eine Zuordnung sein.")
    name = data.get("name") or ""
    if not isinstance(name, str) or (name and len(name.splitlines()) != 1):
        raise FabrikError(f"{path}: Ungültiger Partnername.")
    data["name"] = name.strip()
    if data["name"].casefold() in ("", "keiner"):
        if not include_disabled:
            return None
        data["name"] = None
    return data


def partner_setting(partner, key, stage):
    values = partner.get(key)
    if isinstance(values, dict):
        value = values.get(stage) or values.get("standard")
        if isinstance(value, str) and value.strip():
            return value
    return None


# Zugangsdaten bleiben beim Kit, nicht beim Partner: Der Partner baut und prüft ohne
# Tokens, Passwörter und Schlüssel aus der Umgebung. Nur 'umgebung_behalten' kommt durch.
SECRET_ENV = re.compile(r"TOKEN(?:_|$)|SECRETS?(?:_|$)|PASSWORD|PASSWD|CREDENTIAL|(?:^|_)KEY$"
                        r"|(?:^|_)AUTH(?:_|$)|AUTHORIZATION|PRIVATE_?KEY|API_?KEY|PASSPHRASE|_(?:PASS|PWD|PAT)$", re.I)
SECRET_ENV_EXACT = {"SSH_AUTH_SOCK", "GIT_ASKPASS", "SSH_ASKPASS", "SUDO_ASKPASS", "SSHPASS"}
# Zugangsdaten im Wert: vor dem @ einer Adresse, als Parameter wie password=…, als Kopfzeile oder Schlüssel
SECRET_VALUE = re.compile(r"://[^/\s:@]*:[^/\s@]+@|https?://[^/\s@]+@"
                          r"|(?:^|[?&;\s-])[\w.-]*(?:password|passwd|pwd|token|secret|credential|api[_-]?key|access[_-]?key|account[_-]?key"
                          r"|signature|sig)\s*=\s*[^&;\s]|authorization[\"']?\s*:"
                          r"|(?:^|[\s\"'])[\w-]*(?:api[_-]?key|token|secret|password)[\"']?\s*:\s*\S|^\s*bearer\s+\S|BEGIN [A-Z ]*PRIVATE KEY", re.I)
# Git-Einstellungen aus der Umgebung können Anmeldungen in vielen Formen enthalten. Sie entfallen immer,
# auch wenn 'umgebung_behalten' sie nennt. GIT_CONFIG_GLOBAL und GIT_CONFIG_SYSTEM nennen nur eine Datei und bleiben.
GIT_SETTING_ENV = re.compile(r"GIT_CONFIG_(?:(?:COUNT|PARAMETERS)$|KEY_|VALUE_)")
DEFAULT_ENV_KEEP = ("OPENAI_API_KEY", "CODEX_API_KEY")


def partner_env(partner, environ=None):
    """Umgebung für den Partnerlauf ohne Zugangsdaten. Gibt (env, entfernte Namen) zurück."""
    environ = dict(os.environ if environ is None else environ)
    keep = partner.get("umgebung_behalten")
    if keep is None:
        keep = list(DEFAULT_ENV_KEEP)
    if not isinstance(keep, list) or not all(isinstance(k, str) for k in keep):
        raise FabrikError(f"Für Partner {partner.get('name')}: 'umgebung_behalten' muss eine Liste von Namen sein.")
    removed = []
    for name, value in environ.items():
        # A proxy address may carry a login without a scheme in front.
        if GIT_SETTING_ENV.match(name) or name not in keep and (
                name.upper() in SECRET_ENV_EXACT or SECRET_ENV.search(name) or SECRET_VALUE.search(value)
                or name.upper().endswith("_PROXY") and "@" in value):
            removed.append(name)
    return {name: value for name, value in environ.items() if name not in removed}, sorted(removed)


def partner_command(partner, role, stage):
    command = partner.get(role)
    if not isinstance(command, str) or not command.strip():
        raise FabrikError(f"Für Partner {partner['name']} fehlt ein gültiger Befehl '{role}'.")
    keys = {"modell": "modelle", "aufwand": "aufwand"}

    def replace(match):
        key = keys[match[1]]
        value = partner_setting(partner, key, stage)
        if value is None:
            raise FabrikError(f"Für Partner {partner['name']} fehlt '{key}' für {stage} und standard.")
        return shlex.quote(value)

    return re.sub(r"\{(modell|aufwand)\}", replace, command)


def claude_model(stage):
    return "opus" if stage == "tief" else "sonnet"


def read_quota(command, root, partner=None):
    """Read a quota without credentials: the command may run a file that the partner has changed."""
    if not isinstance(command, str) or not command:
        return parse_quota("")
    try:
        env, _ = partner_env(partner or {})
    except FabrikError:
        env, _ = partner_env({"umgebung_behalten": []})
    try:
        with subprocess.Popen(["sh", "-c", command], cwd=root, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              env=env, start_new_session=True) as worker:
            try:
                output, _ = worker.communicate(timeout=QUOTA_TIMEOUT_S)
                if worker.returncode == 0:
                    return parse_quota(output.decode("utf-8"))
            except subprocess.TimeoutExpired:
                # Die Frist gilt auch für Kindprozesse einer Pipeline.
                try:
                    os.killpg(worker.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            except UnicodeDecodeError:
                pass
    except (OSError, ValueError):
        pass
    return parse_quota("")


def parse_quota(output, now=None):
    now = time.time() if now is None else now
    quota = {"fenster_5h": None, "woche": None, "quelle_stand": None}
    lines = output.strip().split("\n")  # not splitlines(): it also breaks at U+2028 inside a string
    if not lines[0]:
        return quota
    decoder = json.JSONDecoder()
    try:
        line = lines[0]
        if re.match(r'^"rate_limits"\s*:', line):
            limits, _ = decoder.raw_decode(line.split(":", 1)[1].lstrip())
        else:
            content = "\n".join(line for line in lines if not line.strip().startswith("stand:"))
            data = json.loads(content)
            limits = data.get("rate_limits", data) if isinstance(data, dict) else None
    except ValueError:
        return quota
    if not isinstance(limits, dict):
        return quota
    for line in lines[1:]:
        match = re.fullmatch(r"stand:\s*(\d+(?:\.\d+)?)", line.strip())
        if match:
            stamp = float(match[1])
            if math.isfinite(stamp):
                quota["quelle_stand"] = stamp

    def number(value):
        return type(value) in (int, float) and abs(value) <= 253402000000

    for name, window in limits.items():
        if not isinstance(window, dict):
            continue
        percent, reset = window.get("used_percent"), window.get("resets_at")
        if not number(percent) or not 0 <= percent <= 100:
            continue
        # Alte Quellen liefern für primary/secondary teils keine Fensterdauer.
        duration = window.get("window_minutes", {"primary": 300, "secondary": 10080}.get(name))
        if not number(duration) or duration <= 0:
            continue
        reset = reset if number(reset) and reset > 0 else None
        elapsed = (max(0, min(100, (1 - (reset - now) / (duration * 60)) * 100))
                   if reset is not None else None)
        key = "fenster_5h" if duration <= 300 else "woche"
        entry = {"prozent": 0 if reset is not None and reset <= now else percent,
                 "reset": reset, "verstrichen": elapsed}
        if quota[key] is None or entry["prozent"] > quota[key]["prozent"]:
            quota[key] = entry
    return quota


def quota_exhausted(quota):
    window = quota["fenster_5h"]
    return window is not None and window["prozent"] >= 90


def claude_budget(quota):
    week = quota["woche"]
    if week is None:
        return "unbekannt", "Wochenverbrauch unbekannt"
    percent, elapsed = week["prozent"], week["verstrichen"]
    if percent >= 70:
        return "gebremst", "Wochenreserve für den Product Owner"
    if percent >= 25:
        if elapsed is None:
            return "unbekannt", "Verstrichener Wochenanteil unbekannt"
        if percent > elapsed + 10 + 1e-9:
            return "gebremst", "Wochenverbrauch mehr als 10 Punkte voraus"
    return "frei", "Wochenkontingent frei"


def issue_urgent(root, issue):
    if not issue:
        return False
    return LABEL_URGENT in issue_data(issue, cwd=root)["labels"]


def reset_message(quota):
    reset = (quota["fenster_5h"] or {}).get("reset")
    if reset is None:
        return "Partner am Limit. Reset-Zeit unbekannt. Warten auf den Reset."
    local = datetime.fromtimestamp(reset).astimezone()
    return f"Partner am Limit bis {local:%H:%M}. Warten auf den Reset.\nReset: {local.isoformat()}"


def parse_slice(value):
    if not re.fullmatch(r"[0-9]+/[0-9]+", value):
        raise argparse.ArgumentTypeError("Scheibe als K/N angeben, z. B. 1/2.")
    try:
        current, total = map(int, value.split("/"))
    except ValueError:
        raise argparse.ArgumentTypeError("Die Scheibenangabe ist zu lang.")
    if not 1 <= current <= total:
        raise argparse.ArgumentTypeError("Für die Scheibe K/N muss 1 ≤ K ≤ N gelten.")
    return f"{current}/{total}"


def load_config(root, text=None):
    """Read .fabrik/fabrik.yml (or the given text) and fill in defaults."""
    if text is None:
        path = Path(root) / CONFIG_PATH
        if not path.is_file():
            raise FabrikError(f"{CONFIG_PATH} fehlt. Erst 'fabrik init' ausführen.")
        text = path.read_text(encoding="utf-8")
    data = load_yaml(text)
    if not isinstance(data, dict):
        raise FabrikError(f"{CONFIG_PATH}: oberste Ebene muss eine Zuordnung sein")
    config = {key: (list(v) if isinstance(v, list) else dict(v) if isinstance(v, dict) else v)
              for key, v in DEFAULTS.items()}
    for key, value in data.items():
        if value is not None:
            config[key] = value
    for key in ("test_paths", "protected_paths", "repos", "test_fail_codes", "commit_trailers"):
        if not isinstance(config[key], list):
            raise FabrikError(f"{CONFIG_PATH}: '{key}' muss eine Liste sein")
    for trailer in config["commit_trailers"]:
        valid = (isinstance(trailer, str) and trailer.isprintable()
                 and re.fullmatch(r"([A-Za-z0-9-]+): *\S.*", trailer))
        if not valid or valid.group(1).casefold() == "gebaut-von":
            raise FabrikError(f"{CONFIG_PATH}: Jeder Eintrag in 'commit_trailers' muss eine Zeile der Form "
                              f"'Schlüssel: Wert' sein, Gebaut-von setzt das Kit selbst, nicht {trailer!r}")
    for key in ("risk", "extra_categories"):
        if not isinstance(config[key], dict):
            raise FabrikError(f"{CONFIG_PATH}: '{key}' muss eine Zuordnung sein")
    return config


def base_config(root, base):
    if git(["ls-tree", "--name-only", base, "--", CONFIG_PATH], cwd=root).strip():
        text = git(["show", f"{base}:{CONFIG_PATH}"], cwd=root)
        return load_config(root, text), "Basis"
    return load_config(root), "Arbeitsstand (Basis hat noch keine Konfiguration)"


# --- Path patterns (gitignore-like) --------------------------------------------------

def _pattern_regex(pattern):
    pattern = pattern.strip()
    is_dir = pattern.endswith("/")
    body = pattern.strip("/")
    anchored = "/" in body
    out, i = "", 0
    while i < len(body):
        if body.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif body.startswith("**", i):
            out, i = out + ".*", i + 2
        elif body[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif body[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(body[i]), i + 1
    if is_dir:
        out += "(?:/.*)?"
    if not anchored:
        out = "(?:.*/)?" + out
    return re.compile("^" + out + "$")


def path_matches(path, patterns):
    path = path[2:] if path.startswith("./") else path
    return any(_pattern_regex(p).match(path) for p in patterns if p)


# --- Processes -----------------------------------------------------------------------

def _run_impl(args, cwd=None, input_text=None, timeout=None, env=None):
    done = subprocess.run(args, cwd=cwd, input=input_text, capture_output=True, text=True,
                          timeout=timeout, env=env)
    return done.returncode, done.stdout, done.stderr


def run(args, cwd=None, input_text=None, timeout=None, env=None):
    """Run a command and return (returncode, stdout, stderr). Tests replace _run_impl."""
    extra = {"env": env} if env is not None else {}
    return _run_impl(args, cwd=cwd, input_text=input_text, timeout=timeout, **extra)


def own_host(cwd=None):
    """gh options for the server of the folder's repo. 'gh api' fills in {owner}/{repo}, but asks its default server."""
    named = os.environ.get("GH_REPO") or ""
    if named or os.environ.get("GH_HOST"):
        return ["--hostname", named.split("/")[0]] if named.count("/") == 2 else []
    code, out, _ = run(["git", "config", "--get-regexp", r"^remote\..*\.(url|gh-resolved)$"], cwd=cwd)
    entries = [line.partition(" ")[::2] for line in out.splitlines()] if code == 0 else []
    resolved = {key.rsplit(".", 1)[0] for key, _ in entries if key.endswith(".gh-resolved")}
    order = ["remote.origin", "remote.github", "remote.upstream"]  # wie gh: upstream vor github vor origin
    remotes = [(key.rsplit(".", 1)[0], url) for key, url in entries if key.endswith(".url")]
    remotes.sort(key=lambda r: (r[0] in resolved, order.index(r[0]) if r[0] in order else -1), reverse=True)
    for _, url in remotes:
        match = re.match(r"(?:[\w+]+://)?(?:[^@/]+@)?([^/:@]+)[:/]", url)
        if not match:
            continue
        if match[1].lower() in ("github.com", "www.github.com", "ssh.github.com"):
            return []
        # Nur Server, bei denen gh angemeldet ist. Sonst ist es ein SSH-Kürzel oder ein Proxy.
        code, token, _ = run(["gh", "auth", "token", "--hostname", match[1]], cwd=cwd)
        if code == 0 and token.strip():
            return ["--hostname", match[1]]
    return []


def gh(args, cwd=None, input_text=None):
    if args[0] == "api" and "--hostname" not in args and any("{owner}/{repo}" in arg for arg in args):
        args = ["api", *own_host(cwd), *args[1:]]
    code, out, err = run(["gh", *args], cwd=cwd, input_text=input_text)
    if code != 0:
        address = next((arg for arg in args if arg.startswith("repos/")), None)
        shown = f"api {address}" if address else " ".join(args[:3])
        raise FabrikError(f"gh {shown} fehlgeschlagen: {err.strip() or out.strip()}")
    return out


def gh_json(args, cwd=None):
    out = gh(args, cwd=cwd)
    return json.loads(out) if out.strip() else None


# Gelesen und geschrieben wird über REST. In Cloud-Sitzungen ist GraphQL gesperrt, das 'gh issue' und 'gh pr' brauchen.

def _repo_args(repo):
    """(gh options, OWNER/REPO) for [HOST/]OWNER/REPO. Without a repo gh fills in the one of the folder."""
    here = "{owner}/{repo}"
    if repo is None or repo == here:
        return [], here
    parts = re.sub(r"^https?://", "", repo).rstrip("/").removesuffix(".git").split("/")
    if len(parts) not in (2, 3) or not all(re.fullmatch(r"[\w.-]+", part) for part in parts):
        raise FabrikError(f"Repo '{repo}' nicht lesbar. Erwartet wird KONTO/NAME.")
    return (["--hostname", parts[0]] if len(parts) == 3 else []), "/".join(parts[-2:])


def rest(path, repo=None, cwd=None):
    host, name = _repo_args(repo)
    return gh_json(["api", *host, f"repos/{name}{path}"], cwd=cwd)


def _documents(text):
    """JSON documents printed one after another. 'gh api --slurp' would join the pages, but needs gh 2.48."""
    decoder, found, text = json.JSONDecoder(), [], text.strip()
    while text:
        data, end = decoder.raw_decode(text)
        found.append(data)
        text = text[end:].lstrip()
    return found


def rest_list(path, repo=None, key=None, cwd=None):
    """All entries of a list, page by page. key: where GitHub wraps the list in an object with a count."""
    host, name = _repo_args(repo)
    pages = _documents(gh(["api", *host, "--paginate",
                           f"repos/{name}{path}{'&' if '?' in path else '?'}per_page=100"], cwd=cwd))
    if not pages or not all(isinstance(page, dict if key else list) for page in pages):
        raise FabrikError(f"Liste {path} nicht lesbar.")
    entries = [entry for page in pages for entry in (page[key] if key else page)]
    total = max((page.get("total_count", page.get("total_commits", 0)) for page in pages), default=0) if key else 0
    if len(entries) < total:
        raise FabrikError(f"Liste {path} ist unvollständig ({len(entries)} von {total}).")
    return entries


def rest_write(method, path, data=None, cwd=None):
    """Send data as JSON over stdin, so that gh interprets nothing in the texts."""
    args = ["api", "--method", method] + (["--input", "-"] if data is not None else [])
    out = gh([*args, "repos/{owner}/{repo}" + path], cwd=cwd, input_text=None if data is None else json.dumps(data))
    return json.loads(out) if out.strip() else None


def add_comment(number, body, cwd=None):
    """Comment on an issue or PR. At GitHub both share one series of numbers."""
    rest_write("POST", f"/issues/{number}/comments", {"body": body}, cwd=cwd)


def change_labels(number, add=(), remove=(), cwd=None):
    """Change labels of an issue or PR. A label the repo does not have is an error, nothing is added then."""
    for label in add:
        try:
            rest(f"/labels/{quote(label, safe='')}", cwd=cwd)
        except FabrikError as exc:
            if "HTTP 404" in str(exc):  # beim Setzen legte GitHub es sonst stillschweigend an
                raise FabrikError(f"Label {label} fehlt im Repo. 'fabrik init' legt es an.")
            raise
    if add:
        rest_write("POST", f"/issues/{number}/labels", {"labels": list(add)}, cwd=cwd)
    for label in remove:
        try:
            rest_write("DELETE", f"/issues/{number}/labels/{quote(label, safe='')}", cwd=cwd)
        except FabrikError as exc:
            if "Label does not exist" not in str(exc):
                raise


def git(args, cwd=None, input_text=None):
    code, out, err = run(["git", *args], cwd=cwd, input_text=input_text)
    if code != 0:
        raise FabrikError(f"git {' '.join(args[:2])} fehlgeschlagen: {err.strip()}")
    return out


def repo_root(start=None):
    args = ["rev-parse", "--show-toplevel"]
    project_dir = os.environ.get("CLAUDE_PROJECT_DIR")
    if start or not project_dir:
        return Path(git(args, cwd=start).strip())
    # Git verwendet denselben Exitcode für fehlende Repos und andere Fehler.
    code, out, err = run(["env", "LC_ALL=C", "git", *args])
    if code == 0:
        return Path(out.strip())
    if err.startswith("fatal: not a git repository ("):
        return Path(git(args, cwd=project_dir).strip())
    raise FabrikError(f"git rev-parse --show-toplevel fehlgeschlagen: {err.strip()}")


# --- Pull requests, verdicts, gate state --------------------------------------------

PR_PARTS = ("files", "comments", "checks")


def pr_info(ref=None, repo=None, cwd=None, parts=PR_PARTS):
    """PR state. Ask only for the parts you need: in CI the token cannot read check runs."""
    data = pull(ref, repo, cwd=cwd)
    number, head = data["number"], data["head"]["sha"]
    repo = repo_of(data.get("html_url")) or repo
    files, comments, checks = [], [], []
    if "files" in parts:
        files = [entry["filename"] for entry in rest_list(f"/pulls/{number}/files", repo, cwd=cwd)]
        if len(files) < data["changed_files"]:
            raise FabrikError(f"Dateiliste von PR #{number} ist unvollständig ({len(files)} von {data['changed_files']}).")
    if "comments" in parts:
        comments = trusted_bodies(comment_list(number, repo, cwd=cwd), cwd=cwd)
    if "checks" in parts:
        checks = gate_checks(head, repo, cwd=cwd)
    return {
        "number": number,
        "head_sha": head,
        "head_ref": data["head"]["ref"],
        "base": data["base"]["ref"],
        "base_sha": data["base"]["sha"],
        "labels": [label["name"] for label in data.get("labels") or []],
        "files": files,
        "comments": comments,
        "checks": checks,
        "body": data.get("body") or "",
        "repo": repo,
    }


def pull(ref=None, repo=None, cwd=None):
    """The PR as REST returns it. ref: number, address or branch, by default the current branch."""
    ref = "" if ref is None else str(ref)
    address = re.match(r"https?://([^/]+/[^/]+/[^/]+)/pull/(\d+)", ref)
    if address:
        repo, ref = address.groups()
    number = re.fullmatch(r"#?(\d+)", ref)
    data = rest(f"/pulls/{number[1] if number else _open_pull(ref, repo, cwd)}", repo, cwd=cwd)
    if not isinstance(data, dict) or not data.get("number"):
        raise FabrikError(f"PR {ref} nicht lesbar.")
    return data


def pull_diff(number, repo=None, cwd=None):
    host, name = _repo_args(repo)
    return gh(["api", *host, "-H", "Accept: application/vnd.github.v3.diff", f"repos/{name}/pulls/{number}"], cwd=cwd)


def _git_config(key, cwd):
    code, out, _ = run(["git", "config", "--get", key], cwd=cwd)
    return out.strip() if code == 0 else ""


def _branch_repos(branch, cwd):
    """owner/repo of every remote this branch is pulled from or pushed to, in lower case."""
    push = _git_config(f"branch.{branch}.pushRemote", cwd) or _git_config("remote.pushDefault", cwd)
    found = set()
    for remote in {push, _git_config(f"branch.{branch}.remote", cwd)} - {"", "."}:
        code, out, _ = run(["git", "remote", "get-url", remote], cwd=cwd)
        url = out.strip() if code == 0 else remote  # 'gh pr checkout' trägt bei Forks die Adresse selbst ein
        found.add("/".join(re.split(r"[/:]", url.rstrip("/").removesuffix(".git"))[-2:]).lower())
    return found


def _open_pull(branch, repo, cwd):
    """Number of the one open PR of this branch. Anything unclear is an error, not a guess."""
    names, sources = {branch}, set()
    if not branch:
        current = git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=cwd).strip()
        merge = _git_config(f"branch.{current}.merge", cwd)
        checked_out = re.fullmatch(r"refs/pull/(\d+)/head", merge)  # so legt 'gh pr checkout' manche Branches an
        if checked_out:
            return int(checked_out[1])
        names = {current} | ({merge.replace("refs/heads/", "", 1)} if merge else set())
        sources = _branch_repos(current, cwd)
    numbers = set()
    _, name = _repo_args(repo)
    for name_at_github in names:
        # %3A statt Doppelpunkt: 'gh api' ersetzt sonst :owner, :repo und :branch im Pfad.
        query = f"/pulls?state=open&head={name.split('/')[0]}%3A{quote(name_at_github, safe='')}"
        for entry in rest_list(query, repo, cwd=cwd):
            # GitHub übergeht einen Filter, den es nicht versteht. Deshalb hier noch einmal.
            head, base = entry["head"], entry["base"]
            if head["ref"] == name_at_github and (head.get("repo") or {}).get("full_name") == base["repo"]["full_name"]:
                if sources - {base["repo"]["full_name"].lower()}:
                    raise FabrikError(f"Der aktuelle Branch gehört zu einem anderen Repo als PR #{entry['number']} "
                                      "mit gleichem Branchnamen. Bitte die PR-Nummer angeben.")
                numbers.add(entry["number"])
    if len(numbers) != 1:
        raise FabrikError(f"Zum Branch {' oder '.join(sorted(names))} gibt es nicht genau einen offenen PR, sondern "
                          f"{len(numbers)}. Bitte die PR-Nummer angeben.")
    return numbers.pop()


def gate_checks(sha, repo=None, cwd=None):
    """Check runs and commit statuses named like the gate, the newest last."""
    return commit_checks(sha, repo, f"?check_name={GATE_CHECK_NAME}", cwd=cwd)


def commit_checks(sha, repo=None, query="", cwd=None):
    """Check runs and commit statuses of a commit, the newest last."""
    runs = rest_list(f"/commits/{sha}/check-runs{query}", repo, "check_runs", cwd=cwd)
    # Ein Lauf ohne Startzeit wartet noch und ist damit der neueste.
    runs.sort(key=lambda entry: (entry.get("started_at") or "9", entry.get("id") or 0))
    return runs + rest_list(f"/commits/{sha}/status", repo, "statuses", cwd=cwd)


def repo_of(pr_url):
    """HOST/OWNER/REPO of a PR address."""
    match = re.match(r"https?://([^/]+/[^/]+/[^/]+)/pull/\d+", pr_url or "")
    return match[1] if match else None


def issue_data(number, repo=None, cwd=None):
    """Title, text and label names of an issue."""
    data = rest(f"/issues/{number}", repo, cwd=cwd)
    if not isinstance(data, dict) or not isinstance(data.get("title"), str):
        raise FabrikError(f"Issue #{number} nicht lesbar.")
    return {"title": data["title"], "body": data.get("body") or "",
            "labels": [label["name"] for label in data.get("labels") or []]}


def comment_list(number, repo=None, cwd=None):
    """Comments of an issue or PR, oldest first, in the form can_write() and trusted_bodies() take."""
    return [{"body": entry.get("body"), "url": entry.get("html_url"), "author": entry.get("user"),
             "authorAssociation": entry.get("author_association")}
            for entry in rest_list(f"/issues/{number}/comments", repo, cwd=cwd)]


def issue_comments(number, cwd=None):
    return trusted_bodies(comment_list(number, cwd=cwd), cwd=cwd)


def can_write(comment, cwd=None, call=None):
    """Whether the author of this comment may write to its repo. Unknown authors may not.

    call replaces run(), for example with a time limit.
    """
    login = (comment.get("author") or {}).get("login") or ""
    if login in ("", "github-actions", "github-actions[bot]"):
        return False  # a workflow run is no reviewer, whatever its token may do
    if comment.get("authorAssociation") == "OWNER":
        return True
    # The other associations do not tell read from write access, so ask for the permission.
    where = COMMENT_URL.match(comment.get("url") or "")
    host, repo = (["--hostname", where.group(1)], where.group(2)) if where else ([], "{owner}/{repo}")
    code, out, err = (call or run)(
        ["gh", "api", *host, f"repos/{repo}/collaborators/{quote(login, safe='')}/permission"], cwd=cwd)
    if code != 0:
        if "HTTP 404" in err:
            return False  # not a user, for example a GitHub App
        raise FabrikError(f"Schreibrecht von {login} nicht lesbar: {err.strip() or out.strip()}")
    return json.loads(out).get("permission") in ("admin", "write")


def trusted_bodies(comments, cwd=None):
    """Comment texts without markers from accounts that cannot write to the repo.

    Anyone may comment on a public repo. A verdict, reset or escalation marker counts only
    from someone who could merge anyway. Comments without a marker pass through unchecked.
    """
    allowed, bodies = {}, []
    for comment in comments or []:
        body = comment.get("body") or ""
        if any(_markers([body], mark) for mark in (VERDICT_MARK, RESET_MARK, DEEP_MARK)):
            login = (comment.get("author") or {}).get("login")
            if login not in allowed:
                allowed[login] = can_write(comment, cwd=cwd)
            if not allowed[login]:
                continue
        bodies.append(body)
    return bodies


def _markers(bodies, mark):
    found = []
    for body in bodies:
        match = re.match(r"\s*<!--\s*" + mark + r"\s+(\{.*?\})\s*-->", body, re.S)
        if match:
            try:
                found.append(json.loads(match.group(1)))
            except (ValueError, RecursionError):  # jeder darf kommentieren, auch tief Verschachteltes
                continue
    return found


def format_marker(mark, data):
    return f"<!-- {mark} {json.dumps(data, ensure_ascii=False, sort_keys=True)} -->"


def verdicts(bodies):
    return [v for v in _markers(bodies, VERDICT_MARK) if v.get("urteil") in VERDICTS]


def verdict_for(bodies, sha):
    """Latest verdict recorded for exactly this head commit, or None."""
    matching = [v for v in verdicts(bodies) if v.get("sha") and v.get("sha") == sha]
    return matching[-1] if matching else None


def final_verdict_for(bodies, sha):
    """Return this commit's latest verdict only if it covers the whole PR."""
    verdict = verdict_for(bodies, sha)
    if verdict is None or verdict.get("slice") is None:
        return verdict
    scope = verdict["slice"]
    if isinstance(scope, str) and re.fullmatch(r"0*([1-9][0-9]*)/0*\1", scope):
        return verdict
    return None


def resolve_issue(explicit_issue, body):
    if explicit_issue:
        return explicit_issue
    refs = referenced_issues(body)
    return refs[0] if refs else None


def order_sheet(issue, cwd=None, repo=None):
    data = issue_data(issue, repo, cwd=cwd)
    return data["title"], data["body"]


def basis_hash(sheet, pr_body):
    """Hash of what the PR is reviewed against: the order sheet, or the PR text without one."""
    content = json.dumps(sheet if sheet is not None else ["PR-Text", pr_body or ""], ensure_ascii=False)
    return hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]


def basis_changed(verdict, pr_body, cwd=None, repo=None):
    """Whether the order sheet, the PR text or the linked issue differs from this verdict's.

    Verdicts of older kits carry no hash. They stay bound to their commit only. The PR
    text must name the reviewed issue, also if it was given with --issue.
    """
    if verdict.get("blatt") is None:
        return False
    issue = verdict.get("issue")
    if issue != resolve_issue(None, pr_body):
        return True
    sheet = order_sheet(issue, cwd=cwd, repo=repo) if issue else None
    return basis_hash(sheet, pr_body) != verdict["blatt"]


def rounds_used(bodies):
    """Non-approving verdicts since the last reset marker, in comment order."""
    count = 0
    for body in bodies:
        if _markers([body], RESET_MARK):
            count = 0
        count += sum(1 for v in verdicts([body]) if v.get("urteil") != "APPROVE")
    return count


def gate_state(checks):
    """State of the fabrik-gate check: success, failure, pending or missing."""
    state = "missing"
    for check in checks:
        name = check.get("name") or check.get("context") or ""
        if name != GATE_CHECK_NAME:
            continue
        if check.get("__typename") == "StatusContext" or "state" in check and "status" not in check:
            raw = (check.get("state") or "").upper()
            state = {"SUCCESS": "success", "PENDING": "pending", "EXPECTED": "pending"}.get(raw, "failure")
        elif (check.get("status") or "").upper() != "COMPLETED":
            state = "pending"
        else:
            state = "success" if (check.get("conclusion") or "").upper() == "SUCCESS" else "failure"
    return state


def stage_max(*stages):
    valid = [s for s in stages if s in STAGES]
    return max(valid, key=STAGES.index) if valid else None


def label_stage(labels):
    return stage_max(*[label for label in labels if label in STAGES])


def referenced_issues(body):
    """Issue numbers named with 'Refs #N' (also Closes/Fixes, which the skills avoid)."""
    pattern = r"(?:refs|closes|fixes|resolves|teil von)\s*:?\s*#(\d+)"
    return sorted({int(n) for n in re.findall(pattern, body or "", re.I)})


def behavior_change(body):
    return bool(re.search(r"verhaltens(?:ä|ae)nderung\s*:\s*\**\s*ja", body or "", re.I))
