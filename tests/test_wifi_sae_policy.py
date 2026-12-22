"""The SC2355 firmware-SAE settings: what the OpenWrt AP generator gets from openwrt/hostapd-unisoc.uc (PMF, the
hunting-and-pecking SAE method, group 19 only, no RSN Override; other drivers and WPA2 untouched) and the Unisoc
check hostapd runs before it starts the AP (openwrt/patch-hostapd-sae.py).

OpenWrt 25.12.6 defaults sae_groups to "19 20 21" (wifi-scripts 2e905e0ca5), which the check refuses, and the check
read hostapd's -1 terminated list as a second group, so even group 19 alone was refused: no WPA3 hotspot started
on the U30 Air (2026-12-08)."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

from helpers import TOP, ucode

TEST = TOP / 'openwrt/tests/wifi-sae.uc'
PATCHES = ('openwrt/patch-hostapd-sae.py', 'platforms/ums9632/openwrt/patch-hostapd-sae.py')


class SaePolicy(unittest.TestCase):
    @unittest.skipUnless(ucode(), 'ucode required')
    def test_generation_policy(self):
        result = subprocess.run(ucode() + [str(TEST)], capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('PASS: actual ucode SAE/PMF generation policy', result.stdout)

    @unittest.skipUnless(shutil.which('cc'), 'Requires a native C compiler')
    def test_hostapd_group_check_reads_the_terminated_list(self):
        # hostapd_parse_intlist ends sae_groups with -1: group 19 alone is {19, -1} and must pass; a second group
        # or another first one is refused. Both platforms carry the same check.
        checks = set()
        for rel in PATCHES:
            text = (TOP / rel).read_text(encoding='utf-8')
            found = re.search(r'\(hapd->conf->sae_groups\[0\] != 19 \|\| hapd->conf->sae_groups\[1\][^)]*\)', text)
            self.assertIsNotNone(found, rel)
            checks.add(found.group(0))
        self.assertEqual(len(checks), 1)
        refused = checks.pop().replace('hapd->conf->sae_groups', 'g')
        code = ('#include <assert.h>\nstatic int refused(const int *g) { return ' + refused + '; }\n'
                'int main(void) {\n'
                '\tstatic const int alone[] = {19, -1}, three[] = {19, 20, 21, -1}, other[] = {20, -1};\n'
                '\tassert(!refused(alone));\n\tassert(refused(three));\n\tassert(refused(other));\n\treturn 0;\n}\n')
        with tempfile.TemporaryDirectory() as d:
            source, binary = Path(d) / 'check.c', Path(d) / 'check'
            source.write_text(code)
            subprocess.run(['cc', '-std=c11', '-Wall', '-Werror', '-o', str(binary), str(source)], check=True)
            subprocess.run([str(binary)], check=True)

    def test_both_platforms_carry_the_same_hook(self):
        for name in ('hostapd-unisoc.uc', 'openwrt-25.12-hostapd.patch'):
            self.assertEqual((TOP / 'openwrt' / name).read_bytes(), (TOP / 'platforms/ums9632/openwrt' / name).read_bytes(), name)
        self.assertIn(b"config.sae_groups ??= '19';", (TOP / 'openwrt/hostapd-unisoc.uc').read_bytes())


if __name__ == '__main__':
    unittest.main()
