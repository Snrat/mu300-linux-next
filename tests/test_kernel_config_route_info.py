"""MU300's kernel fragment has what wifi-client's station takes from the joined network's RAs: router preference and
Route Information Options, as the stock kernel (kernel/device.config) and the U30 Pro's native-router.config have them.
mu300.uplink-share lets the station take RIOs from /16 to /64 (a wider one names the internet and is not taken) and
denies their routes; without the two options the kernel ignored them, and the joined site's other subnets were not
denied. build.sh's own check (its loop, as test_kernel_config_ignored runs it) refuses a kernel built without them."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

TOP = Path(__file__).resolve().parents[1]
UPSTREAM = TOP / 'upstream'
OPTIONS = ('CONFIG_IPV6_ROUTER_PREF', 'CONFIG_IPV6_ROUTE_INFO')


def fragment():
    return [l for l in (UPSTREAM / 'mu300-mainline.config').read_text(encoding='utf-8').splitlines()
            if l.startswith('CONFIG_')]


class RouteInformation(unittest.TestCase):
    def test_the_fragment_has_them_as_the_references_do(self):
        options = dict(l.split('=', 1) for l in fragment())
        for name in OPTIONS:
            with self.subTest(name):
                self.assertEqual(options.get(name), 'y')
                for reference in (TOP / 'kernel/device.config',
                                  TOP / 'platforms/ums9632/devices/u30pro/native/kernel/ums9632/native-router.config'):
                    self.assertIn(f'{name}=y\n', reference.read_text(encoding='utf-8'), reference)
        # ROUTE_INFO depends on ROUTER_PREF, both on IPV6
        self.assertEqual(options.get('CONFIG_IPV6'), 'y')

    @unittest.skipUnless(shutil.which('bash') and shutil.which('grep'), 'bash and grep required')
    def test_the_build_refuses_a_kernel_without_them(self):
        source = (UPSTREAM / 'build.sh').read_text(encoding='utf-8')
        loop = source[source.index('\nbad=\n') + 1:source.index('\n# on failure show the compiler')]

        def check(config):
            with tempfile.TemporaryDirectory(prefix='mu300-config-rio-') as tmp:
                root = Path(tmp)
                (root / 'out').mkdir()
                (root / 'out/.config').write_text(config)
                shutil.copy(UPSTREAM / 'mu300-mainline.config', root / 'mu300-mainline.config')
                shutil.copy(UPSTREAM / 'config-ignored.txt', root / 'config-ignored.txt')
                script = 'set -eo pipefail\nPORT="$PWD"\nO="$PWD/out"\n' + loop
                return subprocess.run(['bash', '-c', script], cwd=root, capture_output=True, text=True,
                                      encoding='utf-8', errors='replace')

        # a kernel's .config: each option once, as the fragment sets it
        options = dict(l.split('=', 1) for l in fragment())
        whole = ''.join(f'{k}={v}\n' for k, v in options.items())
        result = check(whole)
        self.assertEqual(result.returncode, 0, result.stderr)
        without = ''.join(f'{k}={v}\n' for k, v in options.items() if k not in OPTIONS)
        result = check(without)
        self.assertNotEqual(result.returncode, 0)
        for name in OPTIONS:
            self.assertIn(f'NOT SET: {name} want y got unset', result.stderr)


if __name__ == '__main__':
    unittest.main()
