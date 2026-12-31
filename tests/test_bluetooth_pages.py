# SPDX-License-Identifier: MIT
"""Runs the Bluetooth pages' tests, which are Node programs of their own, with the suite."""
import shutil
import subprocess
import unittest

from helpers import TOP


@unittest.skipUnless(shutil.which('node'), 'needs Node.js')
class Pages(unittest.TestCase):
    def page(self, name):
        done = subprocess.run(['node', str(TOP / 'tests' / name)], capture_output=True, encoding='utf-8', timeout=120)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_settings(self):
        self.page('test_bluetooth_ui.js')

    def test_events(self):
        self.page('test_bluetooth_events_ui.js')


if __name__ == '__main__':
    unittest.main()
