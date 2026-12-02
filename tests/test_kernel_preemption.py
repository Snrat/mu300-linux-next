"""The mainline kernel names its preemption model; build.sh stops if Kconfig falls back to its default."""
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from helpers import TOP

FRAGMENT = TOP / 'upstream/mu300-mainline.config'
MODELS = ('PREEMPT_NONE', 'PREEMPT_VOLUNTARY', 'PREEMPT', 'PREEMPT_LAZY', 'PREEMPT_RT')


def settings(text):
    return dict(re.findall(r'^CONFIG_(\w+)=(.*)$', text, re.M))


class Fragment(unittest.TestCase):
    def test_lazy_model_with_runtime_switch(self):
        wanted = settings(FRAGMENT.read_text())
        self.assertEqual(wanted.get('PREEMPT_LAZY'), 'y')
        self.assertEqual(wanted.get('PREEMPT_DYNAMIC'), 'y')
        # the Kconfig default stays out explicitly, and no second model competes in the choice
        self.assertEqual(wanted.get('PREEMPT_NONE'), 'n')
        self.assertEqual([m for m in MODELS if wanted.get(m) == 'y'], ['PREEMPT_LAZY'])

    def test_stock_reference_is_preemptible(self):
        # kernel/f50-stock-B09.config is the F50 B09 /proc/config.gz; FINDINGS 33: the U30 Air B14 config differs
        # from it only in battery symbols
        stock = settings((TOP / 'kernel/f50-stock-B09.config').read_text())
        self.assertEqual(stock.get('PREEMPT'), 'y')
        self.assertEqual(stock.get('HZ'), '250')


@unittest.skipUnless(shutil.which('bash'), 'bash required')
class BuildCheck(unittest.TestCase):
    """Run build.sh's own "options Kconfig did not take" loop against a configuration."""

    def check(self, edit):
        source = (TOP / 'upstream/build.sh').read_text()
        loop = source[source.index('bad=\n'):source.index('# on failure show')]
        config = {k: v for k, v in settings(FRAGMENT.read_text()).items() if v != 'n'}
        edit(config)
        with tempfile.TemporaryDirectory(prefix='mu300-preempt-') as tmp:
            root = Path(tmp)
            (root / 'mu300-mainline.config').write_bytes(FRAGMENT.read_bytes())
            (root / '.config').write_text(''.join(f'CONFIG_{k}={v}\n' for k, v in config.items()))
            script = 'set -eo pipefail\nPORT="$PWD"\nO="$PWD"\n' + loop
            return subprocess.run(['bash', '-c', script], cwd=root, capture_output=True, text=True)

    def test_fragment_as_built_passes(self):
        result = self.check(lambda config: None)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_kconfig_default_model_stops_the_build(self):
        def default(config):
            del config['PREEMPT_LAZY'], config['PREEMPT_DYNAMIC']
            config['PREEMPT_NONE'] = 'y'
        result = self.check(default)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('NOT DISABLED: CONFIG_PREEMPT_NONE', result.stderr)
        self.assertIn('NOT SET: CONFIG_PREEMPT_LAZY want y got unset', result.stderr)
        self.assertIn('NOT SET: CONFIG_PREEMPT_DYNAMIC want y got unset', result.stderr)


if __name__ == '__main__':
    unittest.main()
