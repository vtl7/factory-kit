import os
import subprocess
import unittest

from helpers import lib, verdict_comment


class YamlTest(unittest.TestCase):
    def test_nested_maps_lists_and_scalars(self):
        data = lib.load_yaml("""
# comment
check: pytest -q  # trailing comment
codes: [1, 2]
quoted: "a # not a comment"
single: 'it''s'
empty:
flags:
  on: true
risk:
  auth:
    - src/auth/
    - "src/login/"
  payment: [src/pay/]
list:
  - a
  - b
none: {}
""")
        self.assertEqual(data["check"], "pytest -q")
        self.assertEqual(data["codes"], [1, 2])
        self.assertEqual(data["quoted"], "a # not a comment")
        self.assertEqual(data["single"], "it's")
        self.assertIsNone(data["empty"])
        self.assertEqual(data["flags"], {"on": True})
        self.assertEqual(data["risk"], {"auth": ["src/auth/", "src/login/"], "payment": ["src/pay/"]})
        self.assertEqual(data["list"], ["a", "b"])
        self.assertEqual(data["none"], {})

    def test_escaped_double_quotes(self):
        self.assertEqual(lib.load_yaml('cmd: "say \\"hi\\""')["cmd"], 'say "hi"')

    def test_quoted_commas_and_hashes_stay_in_values(self):
        data = lib.load_yaml('a: ["x, y", \'z, #w\', plain]  # Kommentar\n'
                             'b:\n  - "sagt \\" # kein Kommentar"  # Kommentar\n'
                             'c: "Ende \\\\"  # Kommentar\n')
        self.assertEqual(data["a"], ["x, y", "z, #w", "plain"])
        self.assertEqual(data["b"], ['sagt " # kein Kommentar'])
        self.assertEqual(data["c"], "Ende \\")

    def test_apostrophe_inside_plain_value_is_no_quote(self):
        data = lib.load_yaml("p: [docs/owner's-guide.md, config/**]\ncheck: echo it's ok  # Kommentar\n"
                             "q: [docs/owner:'s-guide.md, config/**]  # Kommentar\n"
                             "r: [a 'b, c]\ns:\n  - docs/owner:'s-guide.md  # Kommentar\n")
        self.assertEqual(data["p"], ["docs/owner's-guide.md", "config/**"])
        self.assertEqual(data["q"], ["docs/owner:'s-guide.md", "config/**"])
        self.assertEqual(data["r"], ["a 'b", "c"])
        self.assertEqual(data["s"], ["docs/owner:'s-guide.md"])
        self.assertEqual(data["check"], "echo it's ok")

    def test_inline_map_is_rejected(self):
        with self.assertRaises(lib.FabrikError):
            lib.load_yaml("a: {b: 1}")

    def test_config_defaults_and_type_checks(self):
        config = lib.load_config(".", "check: make test\n")
        self.assertEqual(config["main_branch"], "main")
        self.assertEqual(config["test_fail_codes"], [1, 2])
        with self.assertRaises(lib.FabrikError):
            lib.load_config(".", "test_paths: tests/\n")


class PatternTest(unittest.TestCase):
    def test_gitignore_like_matching(self):
        m = lib.path_matches
        self.assertTrue(m("docs/a/b.md", ["docs/"]))
        self.assertTrue(m("sub/docs/x.md", ["docs/"]))
        self.assertTrue(m("README.md", ["*.md"]))
        self.assertTrue(m("a/b/README.md", ["*.md"]))
        self.assertFalse(m("srcx/auth/a.py", ["src/auth/"]))
        self.assertTrue(m("src/auth/a.py", ["src/auth/"]))
        self.assertTrue(m("app/migrations/0001.py", ["**/migrations/**"]))
        self.assertTrue(m("migrations/0001.py", ["**/migrations/**"]))
        self.assertTrue(m(".claude/settings.json", [".claude/"]))
        self.assertTrue(m("./tests/test_a.py", ["tests/"]))
        self.assertFalse(m("src/main.py", ["tests/", "*.md"]))


class MarkerTest(unittest.TestCase):
    def test_leading_legacy_verdict_survives_quoted_markers(self):
        legacy = verdict_comment("CHANGES", "s1")
        quoted = verdict_comment("APPROVE", "s1")
        bodies = [" \t\n" + legacy + "\n- Fund: " + quoted, "Beispiel:\n" + quoted]
        self.assertEqual(lib.final_verdict_for(bodies, "s1"), {"urteil": "CHANGES", "sha": "s1"})

    def test_latest_final_verdict_for_exact_commit(self):
        bodies = [verdict_comment("APPROVE", "s1"), verdict_comment("APPROVE", "s2", slice="2/2"),
                  verdict_comment("CHANGES", "s1", slice="1/2")]
        self.assertIsNone(lib.final_verdict_for(bodies, "s1"))
        bodies.append(verdict_comment("APPROVE", "s1", slice=None))
        self.assertEqual(lib.final_verdict_for(bodies, "s1")["urteil"], "APPROVE")
        self.assertEqual(lib.final_verdict_for(bodies, "s2")["slice"], "2/2")
        self.assertIsNone(lib.final_verdict_for(bodies, "s3"))
        for scope in ("1/2", "0/0", "2/1", "x/x", "", False):
            with self.subTest(scope=scope):
                self.assertIsNone(lib.final_verdict_for([verdict_comment("APPROVE", "s1", slice=scope)], "s1"))

    def test_verdict_for_exact_commit(self):
        bodies = [verdict_comment("CHANGES", "s1"), "noise", verdict_comment("APPROVE", "s2")]
        self.assertEqual(lib.verdict_for(bodies, "s2")["urteil"], "APPROVE")
        self.assertEqual(lib.verdict_for(bodies, "s1")["urteil"], "CHANGES")
        self.assertIsNone(lib.verdict_for(bodies, "s3"))

    def test_rounds_count_non_approve_since_reset(self):
        bodies = [verdict_comment("CHANGES", "1"), verdict_comment("ESCALATE", "2"),
                  verdict_comment("APPROVE", "3")]
        self.assertEqual(lib.rounds_used(bodies), 2)
        reset = lib.format_marker(lib.RESET_MARK, {"grund": "neu"})
        bodies.append("Beispiel:\n" + reset)
        self.assertEqual(lib.rounds_used(bodies), 2)
        bodies.append(" \n" + reset)
        bodies.append(verdict_comment("CHANGES", "4"))
        self.assertEqual(lib.rounds_used(bodies), 1)

    def test_broken_marker_is_ignored(self):
        self.assertEqual(lib.verdicts(["<!-- fabrik-urteil {kaputt} -->"]), [])


class GateStateTest(unittest.TestCase):
    def run_state(self, **check):
        return lib.gate_state([{"__typename": "CheckRun", "name": lib.GATE_CHECK_NAME, **check}])

    def test_states(self):
        self.assertEqual(self.run_state(status="COMPLETED", conclusion="SUCCESS"), "success")
        self.assertEqual(self.run_state(status="COMPLETED", conclusion="FAILURE"), "failure")
        self.assertEqual(self.run_state(status="IN_PROGRESS", conclusion=""), "pending")
        self.assertEqual(lib.gate_state([{"name": "other", "status": "COMPLETED",
                                          "conclusion": "SUCCESS"}]), "missing")
        self.assertEqual(lib.gate_state([{"__typename": "StatusContext",
                                          "context": lib.GATE_CHECK_NAME, "state": "SUCCESS"}]),
                         "success")


class TextTest(unittest.TestCase):
    def test_referenced_issues(self):
        self.assertEqual(lib.referenced_issues("Refs #12, und Refs: #3\nCloses #12"), [3, 12])
        self.assertEqual(lib.referenced_issues("PR ohne Bezug #x"), [])

    def test_behavior_change(self):
        self.assertTrue(lib.behavior_change("Verhaltensänderung: ja"))
        self.assertTrue(lib.behavior_change("**Verhaltensaenderung:** ja"))
        self.assertFalse(lib.behavior_change("Verhaltensänderung: nein"))

    def test_stage_max(self):
        self.assertEqual(lib.stage_max("T1", None, "T3", "T0"), "T3")
        self.assertEqual(lib.label_stage(["bug", "T2"]), "T2")
        self.assertIsNone(lib.label_stage(["bug"]))


class PartnerEnvTest(unittest.TestCase):
    ENV = {"PATH": "/bin", "HOME": "/home/x", "GH_TOKEN": "t", "GITHUB_TOKEN": "t",
           "ANTHROPIC_API_KEY": "k", "OPENAI_API_KEY": "k", "DB_PASSWORD": "p",
           "AWS_SECRET_ACCESS_KEY": "s", "SSH_AUTH_SOCK": "/s", "NPM_AUTH_TOKEN": "t",
           "GOOGLE_APPLICATION_CREDENTIALS": "/c", "GIT_AUTHOR_NAME": "a", "HTTPS_PROXY": "h",
           "MONKEY": "m", "KEYBOARD": "k", "MAX_THINKING_TOKENS": "1",
           "CLIENT_SECRETS_FILE": "/f", "SESSION_TOKEN_FILE": "/f"}

    def test_removes_secrets_and_keeps_the_rest(self):
        env, removed = lib.partner_env({"name": "p"}, self.ENV)
        self.assertEqual(removed, ["ANTHROPIC_API_KEY", "AWS_SECRET_ACCESS_KEY", "CLIENT_SECRETS_FILE",
                                   "DB_PASSWORD", "GH_TOKEN", "GITHUB_TOKEN",
                                   "GOOGLE_APPLICATION_CREDENTIALS", "NPM_AUTH_TOKEN",
                                   "SESSION_TOKEN_FILE", "SSH_AUTH_SOCK"])
        self.assertEqual(sorted(env), ["GIT_AUTHOR_NAME", "HOME", "HTTPS_PROXY", "KEYBOARD",
                                       "MAX_THINKING_TOKENS", "MONKEY", "OPENAI_API_KEY", "PATH"])

    def test_recognises_short_names(self):
        secret = {name: "x" for name in ("MYSQL_PWD", "DB_PASS", "GITHUB_PAT", "SSH_PASSPHRASE", "APIKEY", "MY_API_KEYS")}
        plain = {name: "/x" for name in ("PWD", "OLDPWD", "COMPASS", "PATH", "PATTERN", "GIT_PATH")}
        kept, removed = lib.partner_env({"name": "p"}, {**secret, **plain})
        self.assertEqual((sorted(kept), removed), (sorted(plain), sorted(secret)))

    def test_removes_addresses_with_credentials(self):
        env = {"DATABASE_URL": "postgres://app:geheim@example.com/x", "HTTPS_PROXY": "http://u:p@example.com:8080",
               "INDEX_URL": "https://wert@example.com/simple",
               "PG_URL": "postgresql://example.com/app?user=app&password=beispiel",
               "PG_DSN": "host=example.com password=beispiel", "SIGNED": "https://example.com/f?X-Amz-Signature=ab",
               "HTTP_PROXY": "http://proxy.example.com:8080",
               "REPO": "ssh://git@example.com/o/r", "PAGE": "https://example.com/a:b@c?design=1",
               "FLAGS": "--max-tokens=5 -Dkey=1"}
        kept, removed = lib.partner_env({"name": "p"}, env)
        self.assertEqual(removed, ["DATABASE_URL", "HTTPS_PROXY", "INDEX_URL", "PG_DSN", "PG_URL", "SIGNED"])
        self.assertEqual(sorted(kept), ["FLAGS", "HTTP_PROXY", "PAGE", "REPO"])
        kept, _ = lib.partner_env({"name": "p", "umgebung_behalten": ["HTTPS_PROXY"]}, env)
        self.assertIn("HTTPS_PROXY", kept)

    def test_removes_proxy_login_without_scheme(self):
        env = {"HTTPS_PROXY": "demo:wert@example.com:8080", "http_proxy": "demo@example.com", "NO_PROXY": "example.com"}
        self.assertEqual(lib.partner_env({"name": "p"}, env), ({"NO_PROXY": "example.com"}, ["HTTPS_PROXY", "http_proxy"]))

    def test_git_settings_stay_complete(self):
        settings = [("url.https://wert@example.com/.insteadOf", "https://example.com/"), ("user.name", "a"),
                    ("http.extraHeader", "AUTHORIZATION: basic wert"), ("remote.o.url", "https://u:p@example.com/r"),
                    ("test.value", "b")]
        env = {"GIT_CONFIG_COUNT": str(len(settings))}
        for index, (key, value) in enumerate(settings):
            env[f"GIT_CONFIG_KEY_{index}"], env[f"GIT_CONFIG_VALUE_{index}"] = key, value
        kept, removed = lib.partner_env({"name": "p"}, env)
        self.assertEqual(removed, ["GIT_CONFIG_VALUE_0", "GIT_CONFIG_VALUE_2", "GIT_CONFIG_VALUE_3"])
        self.assertEqual(kept, {"GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "user.name", "GIT_CONFIG_VALUE_0": "a",
                                "GIT_CONFIG_KEY_1": "test.value", "GIT_CONFIG_VALUE_1": "b"})
        done = subprocess.run(["git", "config", "--get", "test.value"], capture_output=True, text=True,
                              env={"PATH": os.environ["PATH"], **kept})
        self.assertEqual((done.returncode, done.stdout), (0, "b\n"))

    def git_env(self, *settings):
        env = {"GIT_CONFIG_COUNT": str(len(settings))}
        for index, (key, value) in enumerate(settings):
            env[f"GIT_CONFIG_KEY_{index}"], env[f"GIT_CONFIG_VALUE_{index}"] = key, value
        return env

    def test_git_proxy_and_header_settings(self):
        env = self.git_env(("http.proxy", "demo:wert@example.com:8080"), ("remote.o.proxy", "demo@example.com"),
                           ("http.https://example.com/.extraHeader", "X-Demo: wert"),
                           ("http.proxy", "proxy.example.com:8080"))
        self.assertEqual(lib.partner_env({"name": "p"}, env),
                         (self.git_env(("http.proxy", "proxy.example.com:8080")),
                          ["GIT_CONFIG_VALUE_0", "GIT_CONFIG_VALUE_1", "GIT_CONFIG_VALUE_2"]))
        for value in ("'http.proxy'='demo:wert@example.com'", "'http.extraheader=X-Demo: wert'"):
            self.assertEqual(lib.partner_env({"name": "p"}, {"GIT_CONFIG_PARAMETERS": value}),
                             ({}, ["GIT_CONFIG_PARAMETERS"]))
        plain = {"GIT_CONFIG_PARAMETERS": "'user.email=a@example.com'"}
        self.assertEqual(lib.partner_env({"name": "p"}, plain), (plain, []))

    def test_kept_git_setting_survives_renumbering(self):
        header = ("http.extraHeader", "Authorization: basic wert")
        kept, removed = lib.partner_env({"name": "p", "umgebung_behalten": ["GIT_CONFIG_VALUE_1"]},
                                        self.git_env(header, header))
        self.assertEqual((kept, removed), (self.git_env(header), ["GIT_CONFIG_VALUE_0"]))
        done = subprocess.run(["git", "config", "--get", "http.extraHeader"], capture_output=True, text=True,
                              env={"PATH": os.environ["PATH"], **kept})
        self.assertEqual((done.returncode, done.stdout), (0, header[1] + "\n"))
        # A kept name covers its own pair only, not the one that moves to its number.
        kept, removed = lib.partner_env({"name": "p", "umgebung_behalten": ["GIT_CONFIG_VALUE_0"]},
                                        self.git_env(("user.name", "a"), header))
        self.assertEqual((kept, removed), (self.git_env(("user.name", "a")), ["GIT_CONFIG_VALUE_1"]))

    def test_removes_headers_and_private_keys(self):
        secret = {"HTTP_AUTHORIZATION": "Bearer wert", "HTTP_PROXY_AUTHORIZATION": "Basic wert",
                  "DEMO_HEADER": "Bearer wert", "SIGNING_PRIVATE_KEY_PEM": "x",
                  "DEMO_PEM": "BEGIN DEMO PRIVATE KEY"}
        plain = {"GIT_AUTHOR_EMAIL": "a@example.com", "AUTHORS": "a", "NOTE": "for the bearer"}
        self.assertEqual(lib.partner_env({"name": "p"}, {**secret, **plain}), (plain, sorted(secret)))

    def test_keep_list_replaces_default(self):
        env, removed = lib.partner_env({"name": "p", "umgebung_behalten": ["GH_TOKEN"]}, self.ENV)
        self.assertIn("GH_TOKEN", env)
        self.assertIn("OPENAI_API_KEY", removed)

    def test_invalid_keep_list(self):
        with self.assertRaises(lib.FabrikError):
            lib.partner_env({"name": "p", "umgebung_behalten": "GH_TOKEN"}, self.ENV)


if __name__ == "__main__":
    unittest.main()
