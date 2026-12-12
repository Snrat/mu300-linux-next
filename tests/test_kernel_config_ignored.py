"""build.sh's check of the config fragment against the kernel's .config: config-ignored.txt lets an option pass only
when the kernel has no such symbol at all (7.3 folded PROC_SYSCTL into SYSCTL). Runs the real loop on a sample
.config, without a kernel."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

TOP = Path(__file__).resolve().parents[1]
UPSTREAM = TOP / 'upstream'


@unittest.skipUnless(shutil.which('bash') and shutil.which('grep'), 'bash and grep required')
class ConfigIgnored(unittest.TestCase):
    def check(self, config, ignored=None, fragment='CONFIG_PROC_SYSCTL=y\nCONFIG_SYSCTL=y\n'):
        source = (UPSTREAM / 'build.sh').read_text()
        loop = source[source.index('\nbad=\n') + 1:source.index('\n# on failure show the compiler')]
        with tempfile.TemporaryDirectory(prefix='mu300-config-check-') as tmp:
            root = Path(tmp)
            (root / 'out').mkdir()
            (root / 'out/.config').write_text(config)
            (root / 'mu300-mainline.config').write_text(fragment)
            if ignored is not None:
                (root / 'config-ignored.txt').write_text(ignored)
            script = 'set -eo pipefail\nPORT="$PWD"\nO="$PWD/out"\n' + loop
            return subprocess.run(['bash', '-c', script], cwd=root, capture_output=True, text=True,
                                  encoding='utf-8', errors='replace')

    def test_a_kernel_without_the_symbol_passes_only_when_listed(self):
        config = 'CONFIG_PROC_FS=y\nCONFIG_SYSCTL=y\n'        # 7.3
        result = self.check(config)
        self.assertNotEqual(0, result.returncode)
        self.assertIn('NOT SET: CONFIG_PROC_SYSCTL want y got unset', result.stderr)
        self.assertEqual(0, self.check(config, '# reason\nCONFIG_PROC_SYSCTL\n').returncode)

    def test_a_kernel_that_knows_the_symbol_is_checked(self):
        result = self.check('# CONFIG_PROC_SYSCTL is not set\nCONFIG_SYSCTL=y\n', 'CONFIG_PROC_SYSCTL\n')
        self.assertNotEqual(0, result.returncode)
        self.assertIn('NOT SET: CONFIG_PROC_SYSCTL', result.stderr)
        self.assertEqual(0, self.check('CONFIG_PROC_SYSCTL=y\nCONFIG_SYSCTL=y\n', 'CONFIG_PROC_SYSCTL\n').returncode)

    def test_the_replacement_is_still_required(self):
        result = self.check('CONFIG_PROC_FS=y\n', 'CONFIG_PROC_SYSCTL\n')
        self.assertNotEqual(0, result.returncode)
        self.assertIn('NOT SET: CONFIG_SYSCTL want y got unset', result.stderr)

    def test_listed_options_of_the_repository(self):
        # what config-ignored.txt may list: options of the fragment, with a reason above them
        lines = (UPSTREAM / 'config-ignored.txt').read_text().splitlines()
        names = [l for l in lines if l.startswith('CONFIG_')]
        fragment = {l.split('=', 1)[0] for l in (UPSTREAM / 'mu300-mainline.config').read_text().splitlines()
                    if l.startswith('CONFIG_')}
        self.assertEqual(['CONFIG_PROC_SYSCTL'], names)
        self.assertLessEqual(set(names), fragment)
        self.assertIn('CONFIG_SYSCTL', fragment)
        self.assertTrue(lines[0].startswith('#'))
        self.assertTrue(all(l.startswith(('#', 'CONFIG_')) for l in lines if l))


if __name__ == '__main__':
    unittest.main()
