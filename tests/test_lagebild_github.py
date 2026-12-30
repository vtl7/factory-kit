"""REST-Abfragen des Lagebilds ohne Netz."""
import json
import unittest
from unittest import mock
from helpers import ROOT, lib, verdict_comment
import sys
sys.path.insert(0, str(ROOT / 'kit'))
from lagebild.github import Source


def response(data, etag='x', link=''):
    return 'HTTP/2.0 200 OK\r\nETag: "' + etag + '"\r\n' + link + '\r\n' + json.dumps(data)


class GitHubTest(unittest.TestCase):
    def test_fork_and_closed_pull_are_ignored(self):
        repo = {'full_name': 'o/r'}
        issue = {'number': 3, 'title': 'Auftrag', 'html_url': 'https://example.com/i/3',
                 'labels': [], 'updated_at': '2026-01-01T00:00:00Z'}
        base = {'number': 7, 'head': {'ref': 'fabrik/3-test', 'sha': 'abc', 'repo': repo},
                'base': {'repo': repo}, 'state': 'open', 'merged_at': None,
                'html_url': 'https://example.com/p/7', 'labels': [],
                'updated_at': '2026-01-01T00:00:00Z', 'body': ''}
        fork = {**base, 'head': {**base['head'], 'repo': {'full_name': 'anders/r'}}}
        closed = {**base, 'number': 8, 'state': 'closed'}
        def fake(args, cwd=None, input_text=None, timeout=None):
            path = args[-1]
            if 'issues?state' in path:
                return 0, response([issue]), ''
            if 'pulls?state' in path:
                return 0, response([fork, closed]), ''
            self.fail('Unerwartete Kommentarabfrage')
        with mock.patch.object(lib, 'run', side_effect=fake):
            result = Source().fetch('o/r')
        self.assertEqual(result['pulls'], [])

    def test_http_error_mentions_stderr(self):
        with mock.patch.object(lib, 'run', return_value=(1, '', 'Zugriff verweigert')):
            with self.assertRaisesRegex(lib.FabrikError, 'Zugriff verweigert'):
                Source().fetch('o/r')

    def test_pages_304_and_untrusted_verdict(self):
        repo = {'full_name': 'o/r'}
        issue = {'number': 3, 'title': 'Auftrag', 'html_url': 'https://example.com/i/3',
                 'labels': [], 'updated_at': '2026-01-01T00:00:00Z'}
        pull = {'number': 7, 'head': {'ref': 'fabrik/3-test', 'sha': 'abc', 'repo': repo},
                'base': {'repo': repo}, 'state': 'open', 'merged_at': None,
                'html_url': 'https://example.com/p/7', 'labels': [],
                'updated_at': '2026-01-01T00:00:00Z', 'body': ''}
        comment = {'body': verdict_comment('APPROVE', 'abc'), 'html_url': 'https://example.com/c',
                   'user': {'login': 'gast'}, 'author_association': 'NONE'}
        calls = []
        def fake(args, cwd=None, input_text=None, timeout=None):
            calls.append(args)
            path = args[-1]
            if 'collaborators' in path:
                return 0, '{"permission":"read"}', ''
            if calls.count(args) > 0 and len(calls) > 5 and 'If-None-Match: "x"' in args:
                return 1, 'HTTP/2.0 304 Not Modified\r\n', ''
            if 'issues?state' in path:
                return 0, response([issue], link='Link: <https://api.github.com/next>; rel="next"\r\n'), ''
            if path == 'https://api.github.com/next':
                return 0, response([]), ''
            if 'pulls?state' in path:
                return 0, response([pull]), ''
            return 0, response([comment]), ''
        with mock.patch.object(lib, 'run', side_effect=fake):
            source = Source()
            first = source.fetch('o/r')
            second = source.fetch('o/r')
        self.assertEqual(first, second)
        self.assertEqual(first['pulls'][0]['verdicts'], [])
        self.assertTrue(any(c[-1] == 'https://api.github.com/next' for c in calls))
        self.assertTrue(any('If-None-Match: \"x\"' in c for c in calls))


    def test_deleted_fork_reset_at_issue_and_timeout(self):
        repo = {'full_name': 'o/r'}
        issue = {'number': 3, 'title': 'Auftrag', 'html_url': 'https://example.com/i/3',
                 'labels': [], 'updated_at': '2026-01-01T00:00:00Z'}
        pull = {'number': 7, 'head': {'ref': 'fabrik/3-test', 'sha': 'abc', 'repo': repo},
                'base': {'repo': repo}, 'state': 'open', 'merged_at': None,
                'html_url': 'https://example.com/p/7', 'labels': [],
                'updated_at': '2026-01-01T00:00:00Z', 'body': ''}
        gone = {**pull, 'number': 8, 'head': {'ref': 'x', 'sha': 'def', 'repo': None}}

        def comment(body):
            return {'body': body, 'html_url': 'https://example.com/c', 'user': {'login': 'o'},
                    'author_association': 'OWNER'}
        changes = comment(verdict_comment('CHANGES', 'abc'))
        limits = []

        def fake(args, cwd=None, input_text=None, timeout=None):
            limits.append(timeout)
            path = args[-1]
            if 'issues?state' in path:
                return 0, response([issue]), ''
            if 'pulls?state' in path:
                return 0, response([gone, pull]), ''
            if '/issues/3/' in path:
                return 0, response([changes, comment(lib.format_marker(lib.RESET_MARK, {}))]), ''
            return 0, response([changes]), ''
        with mock.patch.object(lib, 'run', side_effect=fake):
            result = Source(7).fetch('o/r')
        self.assertEqual([p['number'] for p in result['pulls']], [7])
        self.assertEqual((len(result['pulls'][0]['verdicts']), result['pulls'][0]['rounds']), (1, 0))
        self.assertEqual(set(limits), {7})
