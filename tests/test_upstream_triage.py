#!/usr/bin/env python3
"""tools/upstream-triage.py: the ledger's check and render, and scan against a fake gh (no network)."""
import contextlib
import copy
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

TOP = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('upstream_triage', TOP / 'tools/upstream-triage.py')
triage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(triage)

SHA = 'a' * 40
FIXTURE = {
    'version': 1,
    'sources': [{'repo': 'up/one', 'report': 'docs/R.md',
                 'watermark': {'commit': SHA, 'date': '2026-12-01', 'release': 'v1',
                               'prs_through': 10, 'issues_through': 12}}],
    'paths': [
        {'repo': 'up/one', 'upstream': 'tools/storage.sh', 'ours': ['installer/engine/'], 'relation': 'ported',
         'note': 'layout'},
        {'repo': 'up/one', 'upstream': 'tools/*', 'ours': ['tools/'], 'relation': 'diverged', 'note': ''},
        {'repo': 'up/one', 'upstream': 'site/*', 'ours': [], 'relation': 'unused', 'note': 'web | installer'},
    ],
    'items': [
        {'repo': 'up/one', 'kind': 'issue', 'ref': '12', 'url': 'https://github.com/up/one/issues/12',
         'title': 'Charging stops', 'decision': 'watch', 'ours': [], 'phase': 'G5', 'reason': 'test in G5',
         'report': None},
        {'repo': 'up/one', 'kind': 'pr', 'ref': '9', 'url': 'https://github.com/up/one/pull/9',
         'title': 'RPS | cores', 'decision': 'pending', 'ours': ['openwrt/'], 'phase': None, 'reason': 'ask',
         'report': 'docs/R.md'},
        {'repo': 'up/one', 'kind': 'commit', 'ref': 'b' * 40, 'url': 'https://github.com/up/one/commit/' + 'b' * 40,
         'title': 'MTP off', 'decision': 'ignored', 'ours': ['installer/engine/internal/service/usb.go'],
         'phase': None, 'reason': 'have it', 'report': None},
        {'repo': 'up/one', 'kind': 'release', 'ref': 'v1', 'url': 'https://github.com/up/one/releases/tag/v1',
         'title': 'v1', 'decision': 'adopted', 'ours': [], 'phase': None, 'reason': 'baseline', 'report': None},
    ],
}


def fixture():
    return copy.deepcopy(FIXTURE)


class Check(unittest.TestCase):
    def test_fixture_is_valid(self):
        self.assertEqual(triage.check(fixture()), [])

    def test_repository_ledger_is_valid(self):
        self.assertEqual(triage.check(triage.load(triage.LEDGER)), [])

    def assertRejected(self, data, fragment):
        errors = triage.check(data)
        self.assertTrue(any(fragment in e for e in errors), errors)

    def test_values_must_be_allowed(self):
        d = fixture(); d['items'][0]['decision'] = 'maybe'
        self.assertRejected(d, 'decision: must be one of')
        d = fixture(); d['paths'][0]['relation'] = 'copied'
        self.assertRejected(d, 'relation: must be one of')
        d = fixture(); d['items'][0]['kind'] = 'tag'
        self.assertRejected(d, 'kind: must be one of')
        d = fixture(); d['version'] = 2
        self.assertRejected(d, 'version must be 1')

    def test_item_keys_are_unique(self):
        d = fixture(); d['items'].append(copy.deepcopy(d['items'][1]))
        self.assertRejected(d, 'listed twice')

    def test_every_repository_has_a_watermark(self):
        d = fixture(); d['items'][0]['repo'] = 'up/two'
        d['items'][0]['url'] = 'https://github.com/up/two/issues/12'
        self.assertRejected(d, 'has no source')
        d = fixture(); d['paths'][0]['repo'] = 'up/two'
        self.assertRejected(d, 'has no source')
        d = fixture(); del d['sources'][0]['watermark']['prs_through']
        self.assertRejected(d, 'missing prs_through')
        d = fixture(); d['sources'][0]['watermark']['date'] = '1.12.2026'
        self.assertRejected(d, 'YYYY-MM-DD')
        d = fixture(); d['sources'].append(copy.deepcopy(d['sources'][0]))
        self.assertRejected(d, 'listed twice')

    def test_refs_and_urls_match_their_kind(self):
        d = fixture(); d['items'][1]['ref'] = '#9'
        self.assertRejected(d, 'is its number')
        d = fixture(); d['items'][2]['ref'] = 'HEAD'
        self.assertRejected(d, 'hex id')
        d = fixture(); d['items'][1]['url'] = 'https://github.com/up/one/issues/9'
        self.assertRejected(d, 'url: must be https://github.com/up/one/pull/9')

    def test_unknown_and_missing_keys(self):
        d = fixture(); d['items'][0]['extra'] = 1
        self.assertRejected(d, 'unknown extra')
        d = fixture(); del d['items'][0]['reason']
        self.assertRejected(d, 'missing reason')

    def test_only_unused_paths_may_map_to_nothing(self):
        d = fixture(); d['paths'][1]['ours'] = []
        self.assertRejected(d, 'must not be empty')

    def test_no_email_addresses(self):
        d = fixture(); d['items'][0]['reason'] = 'reported by someone@example.com'
        self.assertRejected(d, 'e-mail')


class Render(unittest.TestCase):
    def test_sections_and_decision_order(self):
        text = triage.render(fixture())
        sections = ['## 水位', '## 路径对照', '## 条目', '### 待决定（`pending`）', '### 观察（`watch`）',
                    '### 直接采用（`adopted`）', '### 不采用（`ignored`）']
        positions = [text.index(s) for s in sections]
        self.assertEqual(positions, sorted(positions))
        self.assertNotIn('### 改写后采用', text)   # no adapted items in the fixture
        self.assertIn('共 4 条：待决定 1, 观察 1, 改写后采用 0, 直接采用 1, 不采用 1。', text)

    def test_cells_are_escaped_and_linked(self):
        text = triage.render(fixture())
        self.assertIn('RPS \\| cores', text)
        self.assertIn('web \\| installer', text)
        self.assertIn('[#9](https://github.com/up/one/pull/9)', text)
        self.assertIn('[bbbbbbbbbb](https://github.com/up/one/commit/' + 'b' * 40 + ')', text)
        self.assertIn('| [up/one](https://github.com/up/one) | [aaaaaaaaaa]', text)

    def test_rendering_is_deterministic(self):
        d = fixture(); d['items'].reverse()
        self.assertEqual(triage.render(d), triage.render(fixture()))

    def test_committed_overview_matches_the_ledger(self):
        expected = triage.render(triage.load(triage.LEDGER))
        self.assertEqual(triage.OVERVIEW.read_text(encoding='utf-8'), expected,
                         'run: python3 tools/upstream-triage.py render')

    def test_main_writes_the_overview(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger, out = Path(tmp) / 'ledger.json', Path(tmp) / 'out/LEDGER.md'
            ledger.write_text(json.dumps(fixture()), encoding='utf-8')
            said = io.StringIO()
            with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
                self.assertEqual(triage.main(['render', '--ledger', str(ledger), '--out', str(out)]), 0)
                bad = fixture(); bad['items'][0]['decision'] = 'maybe'
                ledger.write_text(json.dumps(bad), encoding='utf-8')
                self.assertEqual(triage.main(['check', '--ledger', str(ledger)]), 1)
            self.assertEqual(out.read_text(encoding='utf-8'), triage.render(fixture()))
            self.assertIn('decision: must be one of', said.getvalue())


class Scan(unittest.TestCase):
    def test_files_are_grouped_by_the_first_matching_rule(self):
        files = [{'filename': 'tools/storage.sh', 'status': 'modified'},
                 {'filename': 'tools/usb-adb.sh', 'status': 'added'},
                 {'filename': 'site/index.html', 'status': 'modified'},
                 {'filename': 'boot/init', 'status': 'modified'}]
        groups = triage.classify(files, fixture()['paths'], 'up/one')
        self.assertEqual([(g['relation'], g['upstream']) for g in groups],
                         [('ported', 'tools/storage.sh'), ('diverged', 'tools/*'), ('unused', 'site/*'),
                          ('unmapped', '')])
        self.assertEqual(groups[0]['ours'], ['installer/engine/'])
        self.assertEqual(groups[3]['files'], [{'file': 'boot/init', 'status': 'modified'}])

    def test_scan_lists_what_the_ledger_has_not_decided(self):
        def entry(number, updated, title, pr=False):
            e = {'number': number, 'state': 'open', 'title': title, 'updated_at': updated + 'T00:00:00Z'}
            if pr:
                e['pull_request'] = {}
            return e

        responses = {
            'repos/up/one': {'default_branch': 'main', 'has_issues': True},
            f'repos/up/one/compare/{SHA}...main': {
                'ahead_by': 1, 'behind_by': 0, 'total_commits': 1,
                'commits': [{'sha': 'c' * 40, 'commit': {'committer': {'date': '2026-12-02T00:00:00Z'},
                                                         'message': 'Region: new start\n\nbody'}}],
                'files': [{'filename': 'tools/storage.sh', 'status': 'modified'}]},
            'repos/up/one/releases?per_page=100&page=1': [
                {'tag_name': 'v2', 'name': 'v2', 'published_at': '2026-12-03T00:00:00Z',
                 'assets': [{'name': 'a.zip', 'size': 5, 'browser_download_url': 'https://example.invalid/a.zip'}]},
                {'tag_name': 'v1', 'name': 'v1', 'published_at': '2026-11-01T00:00:00Z', 'assets': []}],
            'repos/up/one/pulls?state=all&sort=updated&direction=desc&per_page=100&page=1': [
                entry(11, '2026-12-02', 'new PR'), entry(9, '2026-12-03', 'decided PR, new comment'),
                entry(7, '2026-12-01', 'old PR, closed later on the watermark day'),
                entry(8, '2026-11-20', 'old PR')],
            'repos/up/one/issues?state=all&since=2026-12-01T00:00:00Z&per_page=100&page=1': [
                entry(13, '2026-12-04', 'new issue'), entry(11, '2026-12-02', 'new PR', pr=True),
                entry(5, '2026-12-02', 'old issue, new comment'),
                entry(4, '2026-12-01', 'old issue, closed later on the watermark day')],
        }
        calls = []

        def runner(args, **kwargs):
            calls.append(args)
            self.assertEqual(args[:2], ['gh', 'api'])
            self.assertFalse({'-X', '--method', '-f', '-F', '--field', '--raw-field'} & set(args))
            return subprocess.CompletedProcess(args, 0, json.dumps(responses[args[-1]]), '')

        r = triage.scan(fixture(), 'up/one', runner)
        self.assertEqual(r['head'], 'c' * 40)
        self.assertEqual([c['title'] for c in r['commits']], ['Region: new start'])
        self.assertEqual(r['groups'][0]['relation'], 'ported')
        self.assertEqual([x['tag'] for x in r['releases']], ['v2'])
        self.assertEqual([x['number'] for x in r['prs']], [11])
        self.assertEqual([(x['number'], x['decided']) for x in r['prs_updated']], [(7, False), (9, True)])
        self.assertEqual([x['number'] for x in r['issues']], [13])
        self.assertEqual([x['number'] for x in r['issues_updated']], [4, 5])
        self.assertTrue(calls)

    def test_gh_refuses_anything_but_a_path(self):
        with self.assertRaises(ValueError):
            triage.gh('-X POST repos/up/one', runner=None)


if __name__ == '__main__':
    unittest.main()
