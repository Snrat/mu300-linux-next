"""The packaged kernel's .config against what u30pro-build.py configures it with: its fragments, port.config and
required settings. The receipt (u30pro-build.json) ties the Image only to the .config it was built with, so a kernel
built before a fragment changed was packaged as it was (1.3.4 review; MU300: tests/test_container_support.py)."""
import importlib.util
import json
import os
from pathlib import Path
import re
import runpy
import tempfile
import unittest
from unittest import mock

TOP = Path(__file__).resolve().parents[1]
REPO = TOP.parents[1]  # repository root: shared sources
AUDIT = runpy.run_path(str(REPO/'upstream/audit-bundle.py'))
LISTED = TOP/'devices/u30pro/kernel-config-ignored.txt'
package = None
if os.name == 'posix':
    spec = importlib.util.spec_from_file_location('u30pro_package', TOP/'tools/u30pro-package.py')
    package = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(package)


def build_settings():
    """The fragments and required settings of the kernel build's command line, in its order."""
    command = runpy.run_path(str(TOP/'tools/u30pro-build.py'))['kernel_command']({'kernel_objects': Path('/w/release')}, 1)
    port = TOP/'devices/u30pro/native/kernel/ums9632'
    fragments = [Path(v) if Path(v).is_absolute() else port/v for o, v in zip(command, command[1:]) if o == '--extra-config']
    required = [v for o, v in zip(command, command[1:]) if o == '--require']
    return fragments, required


@unittest.skipUnless(os.name == 'posix', 'firmware staging runs on Linux')
class KernelConfig(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)/'.config'
        fragments, required = build_settings()
        self.assertIn(TOP/'devices/u30pro/native/kernel/ums9632/native-router.config', fragments)
        listed = LISTED.read_text(encoding='utf-8')
        # what Kconfig makes of them: the listed names are not there, a listed NAME=VALUE has that value
        self.kernel = AUDIT['fragment_settings'](*(p.read_text(encoding='utf-8') for p in fragments), '\n'.join(required), listed)
        for name in AUDIT['ignored_options'](listed):
            del self.kernel[name]

    def write(self, extra=''):
        self.path.write_text(''.join(f'# {k} is not set\n' if v == 'n' else f'{k}={v}\n' for k, v in self.kernel.items())
                             + extra)
        return self.path

    def test_a_kernel_configured_from_the_current_fragments_passes(self):
        package.kernel_config_check(self.write())

    def test_a_kernel_built_before_a_fragment_changed_cannot_ship(self):
        self.kernel['CONFIG_IPV6_ROUTER_PREF'] = 'n'
        del self.kernel['CONFIG_IPV6_ROUTE_INFO']   # Kconfig does not show it without ROUTER_PREF
        with self.assertRaises(ValueError) as caught:
            package.kernel_config_check(self.write())
        self.assertIn('CONFIG_IPV6_ROUTER_PREF want y got n, CONFIG_IPV6_ROUTE_INFO want y got unset', str(caught.exception))
        self.assertIn('rebuild the kernel', str(caught.exception))
        # port.config's '# ... is not set' and a required setting count too
        for key, value, want in (('CONFIG_UNISOC_USB_MUSB_GADGET', 'y', 'n'), ('CONFIG_U30PRO_SIM_MUX', 'n', 'y')):
            with self.subTest(key):
                kept, self.kernel[key] = self.kernel[key], value
                with self.assertRaisesRegex(ValueError, f'{key} want {want} got {value}'):
                    package.kernel_config_check(self.write())
                self.kernel[key] = kept

    def test_the_listed_options(self):
        lines = LISTED.read_text(encoding='utf-8').splitlines()
        fragments, required = build_settings()
        settings = AUDIT['fragment_settings'](*(p.read_text(encoding='utf-8') for p in fragments), '\n'.join(required))
        entries = [l for l in lines if l.startswith('CONFIG_')]
        self.assertTrue(entries)
        self.assertTrue(all(l.startswith(('#', 'CONFIG_')) for l in lines if l))
        for number, line in enumerate(lines):
            if line.startswith('CONFIG_'):
                # an option the build sets, under a reason
                self.assertIn(re.match(r'CONFIG_\w+', line)[0], settings, line)
                above = next(l for l in reversed(lines[:number]) if not l.startswith('CONFIG_'))
                self.assertTrue(above.startswith('# '), line)
        # a name alone passes only while the kernel has no such symbol
        with self.assertRaisesRegex(ValueError, 'CONFIG_ARM_CPUIDLE want y got n'):
            package.kernel_config_check(self.write('# CONFIG_ARM_CPUIDLE is not set\n'))
        # NAME=VALUE is the value the kernel must have
        self.kernel['CONFIG_CRYPTO_CAMELLIA'] = 'm'
        with self.assertRaisesRegex(ValueError, 'CONFIG_CRYPTO_CAMELLIA want y got m'):
            package.kernel_config_check(self.write())

    def test_packaging_checks_the_kernel_it_takes(self):
        objects = Path(self.tmp.name)/'release'
        (objects/'arch/arm64/boot').mkdir(parents=True)
        (objects/'arch/arm64/boot/Image').write_bytes(b'Image')
        overlay = TOP/'devices/u30pro/native/kernel/ums9632/overlay'

        def built(config):
            (objects/'.config').write_text(config.read_text())
            (objects/'u30pro-build.json').write_text(json.dumps({
                'version': package.INPUTS['kernel'] + '-u30pro-p1',
                'image_sha256': package.digest(objects/'arch/arm64/boot/Image'),
                'config_sha256': package.digest(objects/'.config'),
                'source_overlay': {str(p.relative_to(overlay)): package.digest(p) for p in overlay.rglob('*') if p.is_file()}}))
        with mock.patch.object(package, 'KERNEL', objects):
            built(self.write())
            package.verified_kernel()
            self.kernel['CONFIG_IPV6_ROUTER_PREF'] = 'n'
            built(self.write())   # its own receipt matches: the kernel was built so
            with self.assertRaisesRegex(ValueError, 'CONFIG_IPV6_ROUTER_PREF want y got n'):
                package.verified_kernel()


if __name__ == '__main__':
    unittest.main()
