"""The traffic page while the accounting service does not answer (after kanoqwq/u30pro_openwrt fac292048): what was shown
of the card stays with a warning, nothing unknown is called "unlimited", and Save and Clear wait for the settings of the
card. traffic_page.js runs the real page in Node; traffic_slot_browser.py, run by hand, looks at it in a browser."""
import subprocess
import unittest

from helpers import TOP, requires


class TrafficPage(unittest.TestCase):
    @requires('node', why='the page over a small DOM')
    def test_without_an_answer(self):
        r = subprocess.run(['node', str(TOP / 'tests/traffic_page.js')], capture_output=True, text=True, encoding='utf-8', timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('PASS', r.stdout)


if __name__ == '__main__':
    unittest.main()
