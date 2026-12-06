"""The conformance harness's two comparison layers (installer/conformance/compare.py) and the scoped
check of re-recorded Go baselines (golden_diff.py): deliberate changes to a device command, an uploaded
byte or a record field must be reported, and a registered or allowed difference must not."""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parents[1] / 'installer' / 'conformance'
sys.path.insert(0, str(HERE))
import compare  # noqa: E402
import golden_diff  # noqa: E402

BASELINE = (HERE / 'baselines' / 'install-gap.ndjson').read_text(encoding='utf-8').splitlines()


def changed(lines, kind, change, which=None):
    """LINES with the first observation of KIND (that WHICH accepts) changed by CHANGE(item)."""
    out, done = [], False
    for line in lines:
        item = json.loads(line)
        if not done and item.get('kind') == kind and (which is None or which(item)):
            change(item)
            line, done = compare.dumps(item), True
        out.append(line)
    assert done, f'no {kind} observation to change'
    return out


class LayerOne(unittest.TestCase):
    def test_the_baseline_against_itself_is_the_same(self):
        self.assertEqual(compare.layer_one('install-gap', {}, BASELINE, BASELINE)[0], 'same')

    def test_a_changed_device_command_differs(self):
        go = changed(BASELINE, 'shell', lambda item: item.update(cmd=item['cmd'] + ' '))
        status, detail = compare.layer_one('install-gap', {}, BASELINE, go)
        self.assertEqual(status, 'different')
        self.assertIn('layer 1', detail)
        self.assertIn('cmd', detail)

    def test_a_changed_upload_differs(self):
        go = changed(BASELINE, 'push', lambda item: item.update(sha256='0' * 64))
        self.assertEqual(compare.layer_one('install-gap', {}, BASELINE, go)[0], 'different')

    def test_a_missing_device_call_differs(self):
        first = next(i for i, line in enumerate(BASELINE) if json.loads(line).get('kind') == 'shell')
        go = BASELINE[:first] + BASELINE[first + 1:]
        self.assertEqual(compare.layer_one('install-gap', {}, BASELINE, go)[0], 'different')

    def test_host_wording_is_left_to_layer_two(self):
        def reword(item):
            item['data']['result']['plan']['target'] = 'reworded'
        go = changed(BASELINE, 'response', reword, lambda item: item.get('command') == 'plan')
        self.assertEqual(compare.layer_one('install-gap', {}, BASELINE, go)[0], 'same')
        self.assertEqual(compare.layer_two(BASELINE, go)[0], 'different')

    def test_a_failed_request_differs(self):
        go = changed(BASELINE, 'response', lambda item: item['data'].update(ok=False),
                     lambda item: item.get('command') == 'plan')
        self.assertEqual(compare.layer_one('install-gap', {}, BASELINE, go)[0], 'different')

    def test_another_status_or_stage_differs(self):
        go = changed(BASELINE, 'event', lambda item: item['data'].update(stage='elsewhere'),
                     lambda item: item.get('type') == 'transaction')
        self.assertEqual(compare.layer_one('install-gap', {}, BASELINE, go)[0], 'different')

    def test_a_repeated_transaction_event_is_one_conclusion(self):
        event = next(line for line in BASELINE if json.loads(line).get('kind') == 'event')
        at = BASELINE.index(event)
        go = BASELINE[:at] + [event] + BASELINE[at:]
        self.assertEqual(compare.layer_one('install-gap', {}, BASELINE, go)[0], 'same')
        self.assertEqual(compare.layer_two(BASELINE, go)[0], 'different')

    def test_a_registered_difference_is_applied_to_the_device_side(self):
        go = changed(BASELINE, 'shell', lambda item: item.update(cmd=item['cmd'] + ' # go'))
        rules = {'install-gap': [{'contract': 'D99', 'pattern': ' # go', 'replacement': ''}]}
        self.assertEqual(compare.layer_one('install-gap', rules, BASELINE, go)[0], 'same')
        self.assertRaises(ValueError, compare.layer_one, 'install-gap', {'install-gap': [{'pattern': 'x'}]},
                          BASELINE, BASELINE)

    def test_an_absent_run_removes_only_that_sequence(self):
        line = lambda cmd: compare.dumps({'kind': 'shell', 'cmd': cmd})  # noqa: E731
        baseline = [line('id -u'), line('a'), line('id -u'), line('getprop x'), line('b')]
        rule = {'d': [{'contract': 'D99', 'absent_run': ['"cmd": "id -u"', '"cmd": "getprop x"']}]}
        go = [line('id -u'), line('a'), line('b')]
        self.assertEqual(compare.layer_one('d', rule, baseline, go)[0], 'same')
        # the lone id -u stays expected: a Go run without it differs
        self.assertEqual(compare.layer_one('d', rule, baseline, [line('a'), line('b')])[0], 'different')

    def test_an_absent_rule_may_start_at_an_occurrence(self):
        line = lambda cmd: compare.dumps({'kind': 'shell', 'cmd': cmd})  # noqa: E731
        baseline = [line('list'), line('a'), line('list'), line('a'), line('b')]
        rule = {'d': [{'contract': 'D99', 'absent': '"cmd": "(list|a|b)"', 'from': '"cmd": "list"', 'occurrence': 2}]}
        self.assertEqual(compare.layer_one('d', rule, baseline, [line('list'), line('a')])[0], 'same')
        self.assertEqual(compare.layer_one('d', rule, baseline, [line('list')])[0], 'different')
        rule['d'][0]['occurrence'] = 3
        # no third listing: nothing is taken away
        self.assertEqual(compare.layer_one('d', rule, baseline, baseline)[0], 'same')

    def test_the_go_only_observations_are_layer_twos(self):
        go = BASELINE + [compare.dumps({'kind': 'stdout', 'line': 'done'}),
                         compare.dumps({'kind': 'exit-code', 'status': 0})]
        self.assertEqual(compare.layer_one('install-gap', {}, BASELINE, go)[0], 'same')

    def test_an_extra_run_goes_only_right_before_its_line(self):
        line = lambda cmd: compare.dumps({'boot': 0, 'kind': 'shell', 'cmd': cmd})  # noqa: E731
        reboot = compare.dumps({'boot': 0, 'kind': 'reboot'})
        rule = {'d': [{'contract': 'D99', 'extra_run': ['"cmd": "probe"', '"cmd": "id"'], 'followed_by': '"kind": "reboot"'}]}
        baseline = [line('probe'), line('id'), line('write'), reboot]
        go = [line('probe'), line('id'), line('write'), line('probe'), line('id'), reboot]
        self.assertEqual(compare.layer_one('d', rule, baseline, go)[0], 'same')
        # the same run elsewhere stays: only the one before the restart goes
        self.assertEqual(compare.layer_one('d', rule, baseline, go[2:])[0], 'different')
        # another run before the restart is not removed
        self.assertEqual(compare.layer_one('d', rule, baseline, go[:3] + [line('probe'), line('su'), reboot])[0], 'different')
        self.assertEqual(compare.layer_one('d', {}, baseline, go)[0], 'different')

    def test_a_continuation_keeps_the_device_prefix_and_lists_the_new_conclusions(self):
        device = lambda cmd: compare.dumps({'boot': 0, 'kind': 'shell', 'cmd': cmd})  # noqa: E731

        def state(status, code=None):
            return compare.dumps({'kind': 'event', 'type': 'transaction',
                                  'data': {'id': 'T', 'status': status, 'stage': 's', 'error': {'code': code} if code else None}})
        part = lambda digest: compare.dumps({'kind': 'partition', 'partition': 'misc', 'sha256': digest})  # noqa: E731
        listing = compare.dumps({'kind': 'response', 'command': 'list', 'data': {'ok': True}})
        failed = compare.conclusions([state('failed', 'operation_failed')])
        completed = compare.conclusions([state('running'), state('completed')])
        rule = {'d': [{'contract': 'D99', 'continues': {'conclusions': [[[failed[0]], completed]],
                                                        'partitions': {'misc': 'b'}}}]}
        baseline = [device('probe'), device('plan'), state('failed', 'operation_failed'), listing, part('a')]
        go = [device('probe'), device('plan'), device('write'), device('boot'), state('running'), state('completed'),
              listing, part('b')]
        self.assertEqual(compare.layer_one('d', rule, baseline, go)[0], 'same')
        # the reference's device observations stay exact
        self.assertEqual(compare.layer_one('d', rule, baseline, [device('probe'), device('other')] + go[2:])[0], 'different')
        # so do the conclusions and partitions the rule does not name
        self.assertEqual(compare.layer_one('d', rule, baseline, go[:4] + [state('running'), state('failed', 'x')] + go[6:])[0],
                         'different')
        self.assertEqual(compare.layer_one('d', rule, baseline, go[:-1] + [part('c')])[0], 'different')
        # without the rule the continuation differs
        self.assertEqual(compare.layer_one('d', {}, baseline, go)[0], 'different')
        # the baseline conclusions must occur exactly once
        twice = baseline[:2] + [state('failed', 'operation_failed'), state('running'), state('failed', 'operation_failed')] + baseline[3:]
        with self.assertRaises(ValueError):
            compare.layer_one('d', rule, twice, go)


class LayerTwo(unittest.TestCase):
    def test_every_change_differs(self):
        self.assertEqual(compare.layer_two(BASELINE, BASELINE)[0], 'same')
        for kind, change in (('shell', lambda item: item.update(cmd=item['cmd'] + ' ')),
                             ('push', lambda item: item.update(sha256='0' * 64)),
                             ('event', lambda item: item['data'].update(revision=-1)),
                             ('file', lambda item: item.update(bytes=item['bytes'] + 1))):
            status, detail = compare.layer_two(BASELINE, changed(BASELINE, kind, change))
            self.assertEqual(status, 'different', kind)
            self.assertIn('layer 2', detail)


class GoldenDiff(unittest.TestCase):
    def run_check(self, old, new, *rules):
        with tempfile.TemporaryDirectory() as folder:
            before, after = Path(folder) / 'before', Path(folder) / 'after'
            before.mkdir()
            after.mkdir()
            (before / 'install-gap.ndjson').write_bytes(('\n'.join(old) + '\n').encode('utf-8'))
            (after / 'install-gap.ndjson').write_bytes(('\n'.join(new) + '\n').encode('utf-8'))
            with contextlib.redirect_stdout(io.StringIO()):
                return golden_diff.main([str(before), str(after), *rules])

    def test_unchanged_baselines_pass(self):
        self.assertEqual(self.run_check(BASELINE, BASELINE), 0)

    def test_an_allowed_path_passes_and_another_fails(self):
        def reword(item):
            item['data']['result']['plan']['target'] = 'reworded'
        new = changed(BASELINE, 'response', reword, lambda item: item.get('command') == 'plan')
        self.assertEqual(self.run_check(BASELINE, new, '--allow', r'path:response:data\.result\.plan\.target'), 0)
        self.assertEqual(self.run_check(BASELINE, new, '--allow', r'path:response:data\.result\.plan\.method'), 1)
        self.assertEqual(self.run_check(BASELINE, new), 1)

    def test_a_rename_keeps_the_value(self):
        def renamed(value):
            if isinstance(value, dict):
                return {('destination' if k == 'target' else k): renamed(v) for k, v in value.items()}
            return [renamed(v) for v in value] if isinstance(value, list) else value
        new = [compare.dumps(renamed(json.loads(line))) for line in BASELINE]
        self.assertNotEqual(new, BASELINE)
        self.assertEqual(self.run_check(BASELINE, new, '--rename', 'target=destination'), 0)
        self.assertEqual(self.run_check(BASELINE, new), 1)

        def change(item):
            item['data']['result']['plan']['destination'] = 'elsewhere'
        new = changed(new, 'response', change, lambda item: item.get('command') == 'plan')
        self.assertEqual(self.run_check(BASELINE, new, '--rename', 'target=destination'), 1)

    def test_added_and_removed_observations_need_their_kind_allowed(self):
        new = BASELINE + [compare.dumps({'kind': 'log', 'message': 'new'})]
        self.assertEqual(self.run_check(BASELINE, new), 1)
        self.assertEqual(self.run_check(BASELINE, new, '--allow', 'added:log'), 0)
        self.assertEqual(self.run_check(new, BASELINE, '--allow', 'added:log'), 1)
        self.assertEqual(self.run_check(new, BASELINE, '--allow', 'kind:log'), 0)

    def test_a_matching_line_may_be_added_or_removed(self):
        line = compare.dumps({'kind': 'log', 'message': 'Installer runtime: desktop'})
        other = compare.dumps({'kind': 'log', 'message': 'something else'})
        self.assertEqual(self.run_check(BASELINE + [line], BASELINE, '--allow', 'removed-match:Installer runtime'), 0)
        self.assertEqual(self.run_check(BASELINE + [other], BASELINE, '--allow', 'removed-match:Installer runtime'), 1)
        self.assertEqual(self.run_check(BASELINE, BASELINE + [line], '--allow', 'removed-match:Installer runtime'), 1)
        self.assertEqual(self.run_check(BASELINE, BASELINE + [line], '--allow', 'added-match:Installer runtime'), 0)

    def test_a_scoped_rule_applies_to_its_scenarios_only(self):
        new = [line for line in BASELINE if json.loads(line).get('kind') != 'shell']
        self.assertNotEqual(new, BASELINE)
        self.assertEqual(self.run_check(BASELINE, new, '--allow', 'in:install-gap:removed:shell'), 0)
        self.assertEqual(self.run_check(BASELINE, new, '--allow', 'in:install-gap,install-gap:removed:shell'), 0)
        with self.assertRaises(ValueError):
            self.run_check(BASELINE, new, '--allow', 'in:install-tf:removed:shell')
        with tempfile.TemporaryDirectory() as folder:
            before, after = Path(folder) / 'before', Path(folder) / 'after'
            before.mkdir()
            after.mkdir()
            for name in ('install-gap', 'install-tf'):
                (before / f'{name}.ndjson').write_bytes(('\n'.join(BASELINE) + '\n').encode('utf-8'))
                (after / f'{name}.ndjson').write_bytes(('\n'.join(new) + '\n').encode('utf-8'))
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(golden_diff.main([str(before), str(after), '--allow', 'in:install-gap:removed:shell']), 1)
                self.assertEqual(golden_diff.main([str(before), str(after), '--allow',
                                                   'in:install-gap,install-tf:removed:shell']), 0)

    def test_a_device_command_is_never_allowed_by_a_host_rule(self):
        new = changed(BASELINE, 'shell', lambda item: item.update(cmd=item['cmd'] + ' '))
        self.assertEqual(self.run_check(BASELINE, new, '--allow', 'kind:response', '--allow', 'kind:log'), 1)


class Rehash(unittest.TestCase):
    """rehash.py: the frozen layer 1 changes only by the declared hash substitutions, which golden_diff then proves;
    a substitution that matches nothing fails."""

    def test_only_the_declared_hashes_change_and_an_unused_one_fails(self):
        import rehash
        old_hash = 'a' * 64
        lines = [compare.dumps({'kind': 'file', 'path': 'p', 'sha256': old_hash}),
                 compare.dumps({'kind': 'shell', 'cmd': 'echo ' + old_hash}), compare.dumps({'kind': 'shell', 'cmd': 'true'})]
        with tempfile.TemporaryDirectory() as tmp:
            before, after = Path(tmp) / 'before', Path(tmp) / 'after'
            for d in (before, after):
                d.mkdir()
                (d / 's.ndjson').write_text('\n'.join(lines) + '\n', encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(rehash.main(['--dir', str(after), '--replace', old_hash + '=>' + 'b' * 64]), 0)
                rewritten = (after / 's.ndjson').read_text(encoding='utf-8')
                self.assertEqual(rewritten.count('b' * 64), 2)
                self.assertNotIn(old_hash, rewritten)
                self.assertEqual(golden_diff.main([str(before), str(after), '--replace', old_hash + '=>' + 'b' * 64]), 0)
                self.assertEqual(golden_diff.main([str(before), str(after)]), 1)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(rehash.main(['--dir', str(after), '--replace', 'c' * 64 + '=>' + 'd' * 64]), 1)


if __name__ == '__main__':
    unittest.main()
