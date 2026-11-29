"""The Pro release checks are skipped only for inputs that already passed them.

A Fusion build ran the same ~12 minutes of checks for u30pro and again for
f50pro even when nothing in the Pro tree had changed. A receipt now records
the inputs of a passed run (sources, installer, product, kernel Image and the
prepared root's content); equal inputs skip the checks and say so.
"""
import json
import os
from pathlib import Path
import runpy
import tempfile
import unittest

TOP = Path(__file__).resolve().parents[1]
BUILD = runpy.run_path(str(TOP/'tools/u30pro-build-all.py'))
INPUTS = {'steps': ['a'], 'sources': 't1', 'installer': 'i1', 'product': 'u30pro', 'kernel_image': 'k1', 'root': 'r1'}


class Recorder:
    def __init__(self, fail=None):
        self.calls, self.fail = [], fail

    def __call__(self, *args):
        self.calls.append(Path(args[-1]).name)
        if self.fail == self.calls[-1]:
            raise RuntimeError('check failed')


class ReleaseCheckReceipts(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.receipts = self.dir/'receipts'

    def test_first_run_checks_and_records_then_equal_inputs_skip(self):
        run = Recorder()
        self.assertTrue(BUILD['release_checks'](run, INPUTS, self.receipts))
        self.assertEqual(run.calls, ['test-u30pro-native.sh', 'test-u30pro-root.py', 'u30pro_boot_adapter.py'])
        self.assertEqual(len(list(self.receipts.glob('*.json'))), 1)
        again = Recorder()
        self.assertFalse(BUILD['release_checks'](again, dict(INPUTS), self.receipts))
        self.assertEqual(again.calls, [])

    def test_any_changed_input_runs_the_checks(self):
        BUILD['release_checks'](Recorder(), INPUTS, self.receipts)
        for key in INPUTS:
            changed = dict(INPUTS, **{key: 'other'})
            run = Recorder()
            self.assertTrue(BUILD['release_checks'](run, changed, self.receipts), key)
            self.assertEqual(len(run.calls), 3, key)

    def test_forced_and_uncommitted_runs(self):
        BUILD['release_checks'](Recorder(), INPUTS, self.receipts)
        forced = Recorder()
        self.assertTrue(BUILD['release_checks'](forced, INPUTS, self.receipts, force=True))
        self.assertEqual(len(forced.calls), 3)
        dirty = Recorder()
        self.assertTrue(BUILD['release_checks'](dirty, None, self.receipts))
        self.assertEqual(len(dirty.calls), 3)
        self.assertEqual(len(list(self.receipts.glob('*.json'))), 1)  # no receipt for uncommitted sources

    def test_a_failed_check_leaves_no_receipt(self):
        with self.assertRaises(RuntimeError):
            BUILD['release_checks'](Recorder(fail='test-u30pro-root.py'), INPUTS, self.receipts)
        self.assertFalse(self.receipts.exists() and list(self.receipts.glob('*.json')))
        run = Recorder()
        self.assertTrue(BUILD['release_checks'](run, INPUTS, self.receipts))
        self.assertEqual(len(run.calls), 3)

    def test_a_receipt_for_other_inputs_under_the_key_is_not_trusted(self):
        BUILD['release_checks'](Recorder(), INPUTS, self.receipts)
        receipt = next(self.receipts.glob('*.json'))
        data = json.loads(receipt.read_text()); data['inputs']['root'] = 'tampered'
        receipt.write_text(json.dumps(data))
        run = Recorder()
        self.assertTrue(BUILD['release_checks'](run, INPUTS, self.receipts))
        self.assertEqual(len(run.calls), 3)

    def test_tree_of_names_committed_trees_through_symlinks(self):
        repo = self.dir/'repo'
        (repo/'pro').mkdir(parents=True)
        (repo/'installer').mkdir()
        (repo/'pro/a.txt').write_text('a')
        (repo/'installer/b.txt').write_text('b')
        os.symlink('../installer', repo/'pro/installer')
        git = BUILD['git']
        git('-C', str(repo), 'init', '-q')
        git('-C', str(repo), 'add', '-A')
        git('-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit', '-qm', 'x')
        self.assertEqual(BUILD['tree_of'](repo/'pro/installer'), git('-C', str(repo), 'rev-parse', 'HEAD:installer'))
        self.assertEqual(BUILD['tree_of'](repo/'pro'), git('-C', str(repo), 'rev-parse', 'HEAD:pro'))
        (repo/'installer/b.txt').write_text('changed')
        self.assertIsNone(BUILD['tree_of'](repo/'pro/installer'))
        self.assertIsNotNone(BUILD['tree_of'](repo/'pro'))

    def test_root_manifest_follows_content_but_not_release_files(self):
        root = self.dir/'root'
        (root/'etc/mu300').mkdir(parents=True)
        (root/'etc/unisoc-ota').mkdir()
        (root/'bin').mkdir()
        (root/'bin/tool').write_text('one')
        os.symlink('tool', root/'bin/link')
        for name in BUILD['RELEASE_FILES']:
            (root/name).write_text('r20261129.1')
        base = BUILD['root_manifest'](root)
        for name in BUILD['RELEASE_FILES']:
            (root/name).write_text('r20261129.2')
        self.assertEqual(BUILD['root_manifest'](root), base)
        (root/'bin/tool').write_text('two')
        self.assertNotEqual(BUILD['root_manifest'](root), base)
        (root/'bin/tool').write_text('one')
        self.assertEqual(BUILD['root_manifest'](root), base)
        (root/'bin/tool').chmod(0o700)
        self.assertNotEqual(BUILD['root_manifest'](root), base)
        (root/'bin/tool').chmod(0o644 if os.name == 'posix' else 0o666)
        os.remove(root/'bin/link'); os.symlink('other', root/'bin/link')
        changed_link = BUILD['root_manifest'](root)
        self.assertNotEqual(changed_link, base)
        (root/'bin/new').write_text('')
        self.assertNotEqual(BUILD['root_manifest'](root), changed_link)


if __name__ == '__main__':
    unittest.main()
