"""The portable entry names missing host modules, and the CLI shows a helper's own exit reason."""
import io
from pathlib import Path
import runpy
import unittest
from contextlib import redirect_stdout
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
INSTALL = runpy.run_path(str(ROOT / 'tools/fusion-install.py'))


class PortableHost(unittest.TestCase):
    def test_missing_lz4_stops_with_the_pip_command(self):
        with mock.patch('importlib.util.find_spec', return_value=None):
            with self.assertRaisesRegex(ValueError, r'lz4.*pip install --user lz4 paramiko'):
                INSTALL['host_requirements']()

    def test_present_lz4_passes(self):
        with mock.patch('importlib.util.find_spec', return_value=object()):
            INSTALL['host_requirements']()


class CliExitReason(unittest.TestCase):
    def run_cli(self, tree, exc):
        cli = runpy.run_path(str(ROOT / tree / 'desktop/installer.py'), run_name='desktop_installer_test')
        cli['run_cli'].__globals__['main'] = mock.Mock(side_effect=exc)
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli['run_cli'](['--no-pause'])
        return code, out.getvalue()

    def test_a_helper_reason_is_shown_instead_of_invalid_arguments(self):
        for tree in ('.', 'platforms/ums9632'):
            with self.subTest(tree=tree):
                code, text = self.run_cli(tree, SystemExit("need the 'lz4' command or the lz4 Python module"))
                self.assertEqual(code, 1)
                self.assertIn("need the 'lz4' command", text)
                self.assertNotIn('Invalid arguments', text)

    def test_argparse_number_still_reports_invalid_arguments(self):
        code, text = self.run_cli('.', SystemExit(2))
        self.assertEqual(code, 2)
        self.assertIn('Invalid arguments', text)


if __name__ == '__main__':
    unittest.main()
