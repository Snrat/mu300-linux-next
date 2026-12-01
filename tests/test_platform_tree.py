"""A platform directory holds only what differs by platform.

Shared sources live once at the repository root and the platform's build reads
them there. A file under platforms/u30pro with the same path as a root file is
allowed only when it is registered below with its reason, so a copy can neither
come back unnoticed nor stay after its reason is gone. The reasons are recorded in
docs/REFACTOR-RECONCILE.zh-CN.md.
"""
import os
import unittest
from pathlib import Path

TOP = Path(__file__).resolve().parents[1]
PLATFORM = TOP / 'platforms/u30pro'

# The hostapd build unit stays whole per platform: wifi-sae-state.py hashes its
# sibling files, including the platform's own SAE patch (merged after a hardware test).
HOSTAPD = {'openwrt/' + name for name in (
    'build-hostapd.sh', 'build-hostapd-inner.sh', 'hostapd.Dockerfile', 'patch-hostapd-sae.py',
    'hostapd-unisoc-sae.h', 'hostapd-unisoc.sh', 'hostapd-unisoc.uc', 'wifi-sae-state.py')}
# The UMS9632 prepared roots record the digest of each applied wifi-scripts patch, and
# the MU300 build's single patch lays out hostapd.uc differently (test_wifi_patch_layout).
WIFI_PATCH = {'openwrt/patches/wifi-scripts-no-dfs.patch'}
# The SIPA driver interfaces differ between UMS9620 and UMS9632.
SIPA = {'tests/fixtures/sipa_completion.c', 'tests/fixtures/sipa_receive_buffers.c'}
# The platform tests import the shared helpers through this entry.
ENTRY = {'tests/helpers.py'}
# desktop/ retires with the desktop installer path in phase D; its tests go with it.
DESKTOP_TESTS = {'tests/test_desktop_binary_io.py'}
# Still to reconcile in phase C5; this set only shrinks.
C5 = {
    'AGENTS.md', 'README.md',
    'docs/AGENT-BUILD.zh-CN.md', 'docs/BUILD.md', 'docs/DATA-ROAMING-20261103.zh-CN.md', 'docs/FINDINGS.md',
    'docs/FUSION-RELEASE.zh-CN.md', 'docs/INCOMING-CALL-ALERTS.zh-CN.md', 'docs/LOCAL-BUILD.zh-CN.md',
    'docs/NATIVE-KERNEL-APK.zh-CN.md', 'docs/PRODUCT-FORM.zh-CN.md', 'docs/U30AIR-CHARGER-BOOT-20261019.zh-CN.md',
    'docs/WIFI-CONFIG-PRESERVATION.zh-CN.md',
    'tests/dashboard_sim.js',
    'tests/dashboard_usb_state_layout.py', 'tests/roaming_target.sh', 'tests/test_build_release.py',
    'tests/test_button_events.py', 'tests/test_buttons_delivery.py', 'tests/test_charge_boot.py',
    'tests/test_publish_completed.py', 'tests/test_shell_thermal_logging.py',
    'tests/test_update.py',
}
REGISTERED = HOSTAPD | WIFI_PATCH | SIPA | ENTRY | DESKTOP_TESTS | C5
SKIP = {'__pycache__', '.cache', 'build'}


def platform_files():
    for directory, names, files in os.walk(PLATFORM):
        names[:] = [n for n in names if n not in SKIP]
        for name in files:
            yield (Path(directory) / name).relative_to(PLATFORM).as_posix()


class PlatformTree(unittest.TestCase):
    def test_only_registered_files_share_a_path_with_the_root(self):
        shared = {p for p in platform_files() if (TOP / p).is_file() and not p.startswith('desktop/')}
        self.assertEqual(sorted(shared - REGISTERED), [], 'copy of a shared file: delete it or register its reason')
        self.assertEqual(sorted(REGISTERED - shared), [], 'registered file is gone: drop it from the list')

    def test_no_links_or_repository_control_files(self):
        for p in platform_files():
            self.assertFalse((PLATFORM / p).is_symlink(), p)
        for name in ('.gitattributes', '.gitignore', '.gitmodules', '.github', 'installer', 'upstream'):
            self.assertFalse(os.path.lexists(PLATFORM / name), name)

    def test_root_rules_cover_the_platform_paths(self):
        attributes = (TOP / '.gitattributes').read_text(encoding='utf-8')
        self.assertIn('\nplatforms/u30pro/devices/u30pro/overlay/** text eol=lf\n', attributes)
        ignore = (TOP / '.gitignore').read_text(encoding='utf-8')
        self.assertIn('\n/tools/build-layout.local.json\n', ignore)
        self.assertIn('\n!/platforms/u30pro/devices/u30pro/native/kernel/ums9632/overlay/drivers/firmware/\n', ignore)


if __name__ == '__main__':
    unittest.main()
