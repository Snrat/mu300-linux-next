"""The SMS page's own logic, run under Node.js: what a refresh may change on the page and what it may not, and the
deletion of a whole conversation. The same in a browser, with the real dialogs: tests/sms_conversation_browser.py."""
import shutil
import subprocess
import unittest

from helpers import TOP


@unittest.skipUnless(shutil.which('node'), 'Node.js runs the LuCI view')
class SmsPage(unittest.TestCase):
    def test_page_logic(self):
        result = subprocess.run(['node', str(TOP / 'tests/sms_page.js')], capture_output=True, text=True,
                                encoding='utf-8', timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
