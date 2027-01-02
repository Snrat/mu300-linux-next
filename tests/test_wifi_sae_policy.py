"""The SC2355 firmware-SAE settings: what the OpenWrt AP generator gets from openwrt/hostapd-unisoc.uc (PMF, the
hunting-and-pecking SAE method, group 19 only, no RSN Override; other drivers and WPA2 untouched) and the Unisoc
check hostapd runs before it starts the AP (openwrt/patch-hostapd-sae.py).

OpenWrt 25.12.6 defaults sae_groups to "19 20 21" (wifi-scripts 2e905e0ca5), which the check refuses, and the check
read hostapd's -1 terminated list as a second group, so even group 19 alone was refused: no WPA3 hotspot started
on the U30 Air (2026-12-08)."""
from pathlib import Path
import re
import runpy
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


# OpenWrt v25.12.6's /usr/share/hostap/common.uc around the function both platforms edit
REUSE = """function find_reusable_wdev(phyidx)
{
	if (!__phy_is_fullmac(phyidx))
		return null;

	let data = nl80211.request(
		nl80211.const.NL80211_CMD_GET_INTERFACE,
		nl80211.const.NLM_F_DUMP,
		{ wiphy: phyidx });
	for (let res in data)
		if (trim(readfile(`/sys/class/net/${res.ifname}/operstate`)) == "down")
			return res.ifname;
	return null;
}
"""
CHECK = """
let fullmac = true, devices = [], files = {};
function __phy_is_fullmac(phy) { return fullmac; }
let nl80211 = { const: {}, request: function() { return devices; } };
function readfile(path) { return files[path]; }
%s
function check(names, expected) {
	devices = map(names, (n) => ({ ifname: n }));
	let result = find_reusable_wdev(0);
	if (result != expected) die(`${names}: expected ${expected}, got ${result}`);
}
files = {
	'/sys/class/net/wlan0/flags': '0x1003', '/sys/class/net/wlan0/operstate': 'down',	// up, its beacons paused by a scan
	'/sys/class/net/idle/flags': '0x1002', '/sys/class/net/idle/operstate': 'down',		// nobody's
};
check([ 'wlan0' ], null);
check([ 'wlan0', 'idle' ], 'idle');
check([ 'gone', 'idle' ], 'idle');
fullmac = false;
check([ 'idle' ], null);
print('PASS');
"""


class ReusableInterface(unittest.TestCase):
    def patched(self, rel, function):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'common.uc'
            path.write_text(REUSE + 'function wdev_set_radio_mask(name, mask)\n{\n}\n\nexport { phy_is_fullmac, phy_open };\n', encoding='utf-8', newline='\n')
            edit = runpy.run_path(str(TOP / rel))[function]
            edit(path)
            once = path.read_text(encoding='utf-8')
            edit(path)
            self.assertEqual(once, path.read_text(encoding='utf-8'), 'a second run changes nothing')
            return once[:once.index('\n}\n') + 3]

    def test_a_paused_hotspot_is_not_taken_on_either_platform(self):
        """The SC2355 build had the UMS9632 edit only because both builds share a buildroot; now it is its own."""
        mu300, pro = (self.patched(rel, name) for rel, name in zip(PATCHES, ('patch_reusable_wdev', 'patch_fullmac')))
        self.assertEqual(mu300, pro)
        if not ucode():
            self.skipTest('ucode required')
        run = lambda text: subprocess.run(ucode() + ['-e', CHECK % text], capture_output=True, text=True, timeout=60)
        r = run(mu300)
        self.assertEqual((r.returncode, r.stdout), (0, 'PASS'), r.stderr)
        self.assertIn('expected null, got wlan0', run(REUSE).stderr, 'OpenWrt\'s own function takes it')

    def test_each_build_starts_wifi_scripts_from_the_release_tag(self):
        for rel in PATCHES:
            text = (TOP / rel).with_name('build-hostapd-inner.sh').read_text(encoding='utf-8')
            reset = text.index('rm -rf "$H" "$W"\ngit checkout -q HEAD -- "$H" "$W"\n')
            self.assertLess(reset, text.index('patch-hostapd-sae.py wifi'))
            self.assertLess(reset, text.index('PKG_RELEASE:=1001'))
        self.assertNotIn('phy_supports_ap_sta_mcc', (TOP / PATCHES[0]).read_text(encoding='utf-8'))


# OpenWrt v25.12.6's /usr/share/ucode/wifi/supplicant.uc, the part of setup_sta() that writes the key
STATION_KEY = """	switch(config.auth_type) {
	case 'psk':
	case 'psk2':
	case 'sae':
	case 'psk-sae':
		if (config.mode != 'mesh')
			iface.wpa_key_mgmt(config);

		if (config.mode == 'mesh' || config.auth_type == 'sae')
			config.sae_password = `"${config.key}"`;
		else
			config.psk = `"${config.key}"`;

		break;
	}
"""
STATION_CHECK = """
let iface = { wpa_key_mgmt: function() {} };
function keys(config) {
%s
	return [ config.psk, config.sae_password ];
}
let raw = '0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef', passphrase = substr(raw, 1);
function check(mode, auth_type, key, psk, sae) {
	let got = keys({ mode, auth_type, key });
	if (got[0] !== psk || got[1] !== sae) die(`${mode} ${auth_type} ${length(key)}: ${got}`);
}
for (let auth in [ 'psk', 'psk2', 'psk-sae' ]) {
	check('sta', auth, passphrase, `"${passphrase}"`, null);
	check('sta', auth, '12345678', '"12345678"', null);
	check('sta', auth, raw, raw, null);
}
check('sta', 'sae', raw, null, `"${raw}"`);		// an SAE password is any text
check('mesh', 'psk2', raw, null, `"${raw}"`);
print('PASS');
"""


class StationKey(unittest.TestCase):
    def test_a_key_of_64_digits_is_not_a_passphrase_on_either_platform(self):
        """A saved network whose key is the PSK itself was never joined (Wireless page; OpenWrt c1ce215cb)."""
        patched = set()
        for rel in PATCHES:
            with tempfile.TemporaryDirectory() as d:
                path = Path(d) / 'supplicant.uc'
                path.write_text(STATION_KEY, encoding='utf-8', newline='\n')
                edit = runpy.run_path(str(TOP / rel))['patch_station_key']
                edit(path)
                once = path.read_text(encoding='utf-8')
                edit(path)
                self.assertEqual(once, path.read_text(encoding='utf-8'), 'a second run changes nothing')
                patched.add(once)
            self.assertIn("patch_station_key(ucode / 'supplicant.uc')", (TOP / rel).read_text(encoding='utf-8'))
        self.assertEqual(len(patched), 1)
        if not ucode():
            self.skipTest('ucode required')
        run = lambda text: subprocess.run(ucode() + ['-e', STATION_CHECK % text], capture_output=True, text=True, timeout=60)
        r = run(patched.pop())
        self.assertEqual((r.returncode, r.stdout), (0, 'PASS'), r.stderr)
        self.assertIn('sta psk 64', run(STATION_KEY).stderr, 'OpenWrt v25.12.6 quotes it')


if __name__ == '__main__':
    unittest.main()
