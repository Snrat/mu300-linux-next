"""The source release checks run at once, each reported as one block.

test-u30pro-native.sh ran about 60 independent checks one after another
(about 400 s). tools/parallel-checks.py runs them concurrently; a failure
still stops the run, and the screen/NFC source tests run once per build
instead of again in every product's root check.
"""
import io
import os
from pathlib import Path
import re
import runpy
import tempfile
import time
import unittest

TOP = Path(__file__).resolve().parents[1]
RUNNER = runpy.run_path(str(TOP/'tools/parallel-checks.py'))
NATIVE = (TOP/'tools/test-u30pro-native.sh').read_text(encoding='utf-8')
ROOT_CHECK = (TOP/'tools/test-u30pro-root.py').read_text(encoding='utf-8')
# Source tests the root check repeated for each product before.
SCREEN_TESTS = ('u30pro_bus_lifetime', 'u30pro_display_handoff', 'u30pro_power_menu',
                'u30pro_charging_animation', 'u30pro_sim_status', 'u30pro_screen_charge',
                'u30pro_wallpaper_scenes', 'u30pro_wallpaper_tiles', 'u30pro_glass_colour',
                'u30pro_high_refresh', 'test_u30pro_nfc')


def native_checks():
    block = NATIVE.split("<<'CHECKS'\n", 1)[1].split('\nCHECKS\n', 1)[0]
    return RUNNER['parse'](block.splitlines())


class ParseChecks(unittest.TestCase):
    def test_names_commands_comments_and_errors(self):
        self.assertEqual(RUNNER['parse'](['# note', '', 'a\techo 1', 'b\techo 2 && echo 3']),
                         [('a', 'echo 1'), ('b', 'echo 2 && echo 3')])
        for lines in (['no tab'], ['a\techo', 'a\techo'], ['\techo'], ['a\t '], []):
            with self.subTest(lines=lines), self.assertRaises(ValueError):
                RUNNER['parse'](lines)

    def test_the_native_list_keeps_every_check_once(self):
        checks = native_checks()
        self.assertGreaterEqual(len(checks), 55)
        commands = '\n'.join(command for _, command in checks)
        for name in SCREEN_TESTS:
            with self.subTest(name=name):
                self.assertEqual(commands.count(name + '.py'), 1)
                self.assertNotIn(name + '.py', ROOT_CHECK)
        # The feeder bandwidth and the hotspot tests read the prepared root, so they stay per product.
        for name in ('u30pro_screen_bandwidth.py', 'u30pro_apsta_channels.py', 'u30pro_fullmac_interface_owner.py'):
            with self.subTest(name=name):
                self.assertEqual(ROOT_CHECK.count(name), 1)
                self.assertNotIn(name, commands)
        self.assertIn('export top repo native testdir test_busybox cc', NATIVE)
        self.assertRegex(NATIVE, r'set -eu\n')


@unittest.skipUnless(os.name == 'posix', '/bin/sh runs the checks')
class RunChecks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)

    def test_checks_run_at_once_and_each_prints_as_one_block(self):
        checks = [(f'c{i}', f'echo {i}-start; sleep 1; echo {i}-end') for i in range(4)]
        out = io.StringIO()
        started = time.monotonic()
        self.assertEqual(RUNNER['run_all'](checks, 4, out, poll=0.05), [])
        self.assertLess(time.monotonic() - started, 3)
        text = out.getvalue()
        for i in range(4):
            self.assertRegex(text, rf'=== c{i}: passed in \d+ s\n{i}-start\n{i}-end\n')

    def test_a_failure_starts_nothing_new_and_is_named(self):
        marker = self.dir/'started'
        checks = [('ok', 'true'), ('bad', 'echo broken >&2; exit 3'), ('later', f'touch {marker}')]
        out = io.StringIO()
        self.assertEqual(RUNNER['run_all'](checks, 1, out, poll=0.05), ['bad'])
        self.assertFalse(marker.exists())
        self.assertIn('=== bad: FAILED (exit 3) in', out.getvalue())
        self.assertIn('broken', out.getvalue())
        self.assertIn('Not started after the failure: later', out.getvalue())

    def test_running_checks_finish_after_a_failure(self):
        marker = self.dir/'finished'
        checks = [('slow', f'sleep 1; touch {marker}'), ('bad', 'exit 1'), ('later', 'true')]
        out = io.StringIO()
        self.assertEqual(RUNNER['run_all'](checks, 2, out, poll=0.05), ['bad'])
        self.assertTrue(marker.exists())
        self.assertIn('=== slow: passed', out.getvalue())

    def test_checks_see_the_exported_environment(self):
        os.environ['PARALLEL_CHECK_VALUE'] = 'seen'
        self.addCleanup(os.environ.pop, 'PARALLEL_CHECK_VALUE', None)
        out = io.StringIO()
        self.assertEqual(RUNNER['run_all']([('env', 'echo "$PARALLEL_CHECK_VALUE"')], 2, out, poll=0.05), [])
        self.assertIn('seen\n', out.getvalue())


if __name__ == '__main__':
    unittest.main()
