"""The packaged kernel's .config against what u30pro-build.py's kernel command configures it with, read by
build_linux.py: the fragments of its profile, then FRAGMENTS and port.config, and the settings the build requires or
excludes. The receipt (u30pro-build.json) ties the Image only to the .config it was built with, so a kernel built before
a fragment changed was packaged as it was (1.3.4 review; MU300: tests/test_container_support.py)."""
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
LINUX = runpy.run_path(str(TOP/'devices/u30pro/native/kernel/ums9632/build_linux.py'))
BUILD = runpy.run_path(str(TOP/'tools/u30pro-build.py'))
# what build_linux.py merges for the release profile (hardware-native-kexec-modem) before u30pro-build.py's fragments
PROFILE_FRAGMENTS = ('minimal', 'stock-mm', 'native-i2c', 'kexec-base', 'native-charger', 'native-adc', 'native-fgu',
                     'native-modem')
package = None
if os.name == 'posix':
    spec = importlib.util.spec_from_file_location('u30pro_package', TOP/'tools/u30pro-package.py')
    package = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(package)


def kernel_command(*extra):
    """u30pro-build.py's kernel command, EXTRA arguments added."""
    return BUILD['kernel_command']({'kernel_objects': Path('/w/release')}, 1) + list(extra)


def build_settings(command=None):
    """What the kernel COMMAND configures, read by build_linux.py: its fragments in merge order (the profile's, then
    --extra-config), how many of them are the profile's, and the .config lines it requires and excludes."""
    build = LINUX['arguments']((command or kernel_command())[2:])
    fragments = LINUX['config_fragments'](build.profile, build.extra_config, build.reset_stage)
    required, excluded = LINUX['config_settings'](build.profile, build.require, build.reset_stage)
    return fragments, len(fragments) - len(build.extra_config), required, excluded


def fragment_text(fragments):
    return [p.read_text(encoding='utf-8') for p in fragments]


@unittest.skipUnless(os.name == 'posix', 'firmware staging runs on Linux')
class KernelConfig(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)/'.config'
        fragments, profile, required, excluded = build_settings()
        self.assertEqual([p.stem for p in fragments[:profile]], list(PROFILE_FRAGMENTS))
        self.assertEqual([p.stem for p in fragments[profile:]], [*BUILD['FRAGMENTS'], 'port'])
        listed = LISTED.read_text(encoding='utf-8')
        # what Kconfig makes of them: the listed names are not there, a listed NAME=VALUE has that value; the build's
        # required lines are there and its excluded ones are not
        self.kernel = AUDIT['fragment_settings'](*fragment_text(fragments), '\n'.join(required), listed)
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
        # port.config's settings count, its '# ... is not set' too
        for key, value, want in (('CONFIG_UNISOC_USB_MUSB_GADGET', 'y', 'n'), ('CONFIG_U30PRO_SIM_MUX', 'n', 'y')):
            with self.subTest(key):
                kept, self.kernel[key] = self.kernel[key], value
                with self.assertRaisesRegex(ValueError, f'{key} want {want} got {value}'):
                    package.kernel_config_check(self.write())
                self.kernel[key] = kept

    def test_the_profile_fragments_count_too(self):
        """build_linux.py merges its profile's own fragments before u30pro-build.py's: a kernel built before one of
        them changed cannot ship either (1.3.4 review: an option added to native-modem.config after the build)."""
        fragments, profile, _, _ = build_settings()
        last = {}
        for path in fragments:
            for key in AUDIT['fragment_settings'](path.read_text(encoding='utf-8')):
                last[key] = path
        for path in fragments[:profile]:
            # an option this fragment sets last, which the kernel has as set
            key, want = next((k, v) for k, v in AUDIT['fragment_settings'](path.read_text(encoding='utf-8')).items()
                             if last[k] == path and v in ('y', 'm', 'n') and self.kernel.get(k) == v)
            with self.subTest(path.name, option=key):
                got = 'y' if want == 'n' else 'n'
                self.kernel[key] = got
                with self.assertRaisesRegex(ValueError, f'{key} want {want} got {got}'):
                    package.kernel_config_check(self.write())
                self.kernel[key] = want

    def test_what_the_build_requires_or_excludes_counts_too(self):
        """build_linux.py's own checks of the configured .config: the lines its profile requires or excludes, which no
        fragment sets, are compared as the build compares them."""
        fragments, _, required, excluded = build_settings()
        set_by_fragments = AUDIT['fragment_settings'](*fragment_text(fragments))
        for key, value, line, message in (('CONFIG_PGTABLE_LEVELS', '4', 'CONFIG_PGTABLE_LEVELS=3', 'Required option dropped'),
                                          ('CONFIG_DMADEVICES', 'y', '# CONFIG_DMADEVICES is not set', 'Required option dropped'),
                                          ('CONFIG_KVM', 'y', 'CONFIG_KVM=y', 'Excluded option set')):
            with self.subTest(key):
                self.assertIn(line, excluded if message.startswith('Excluded') else required)
                self.assertNotIn(key, set_by_fragments)
                kept = self.kernel.get(key)
                self.kernel[key] = value
                with self.assertRaisesRegex(ValueError, re.escape(f'{message}: {line}')):
                    package.kernel_config_check(self.write())
                if kept is None:
                    del self.kernel[key]
                else:
                    self.kernel[key] = kept

    def test_a_required_setting_no_fragment_sets(self):
        """A --require setting of the kernel command counts of itself. Each of u30pro-build.py's REQUIRED repeats a
        fragment's setting today, so losing their handling passed every test (1.3.4 review); this one no fragment sets."""
        command = kernel_command('--require', 'CONFIG_MAGIC_SYSRQ=y')
        fragments, _, required, _ = build_settings(command)
        self.assertNotIn('CONFIG_MAGIC_SYSRQ', AUDIT['fragment_settings'](*fragment_text(fragments)))
        self.assertIn('CONFIG_MAGIC_SYSRQ=y', required)
        with self.assertRaises(ValueError) as caught:
            package.kernel_config_check(self.write(), command)
        self.assertIn('CONFIG_MAGIC_SYSRQ want y got unset', str(caught.exception))
        self.assertIn('Required option dropped: CONFIG_MAGIC_SYSRQ=y', str(caught.exception))
        for wrong in ('# CONFIG_MAGIC_SYSRQ is not set\n', 'CONFIG_MAGIC_SYSRQ=m\n'):
            with self.subTest(wrong), self.assertRaisesRegex(ValueError, 'Required option dropped: CONFIG_MAGIC_SYSRQ=y'):
                package.kernel_config_check(self.write(wrong), command)
        package.kernel_config_check(self.write('CONFIG_MAGIC_SYSRQ=y\n'), command)
        # without it the same kernel is what the release command configures
        package.kernel_config_check(self.write())

    def test_the_listed_options(self):
        lines = LISTED.read_text(encoding='utf-8').splitlines()
        fragments, _, required, _ = build_settings()
        settings = AUDIT['fragment_settings'](*fragment_text(fragments), '\n'.join(required))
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
