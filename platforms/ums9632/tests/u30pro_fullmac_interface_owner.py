"""Run the packaged interface chooser with carrier-down, owned APs.

Reads common.uc of the prepared root, as patched by openwrt/patch-hostapd-sae.py and packed by the build, so
test-u30pro-root.py runs it for each product. tests/test_wifi_sae_policy.py checks both platforms' edit without a
root, but not a hotspot and a relay that both own an interface.
"""
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest

TOP = Path(__file__).resolve().parents[1]
_, _, LAYOUT = runpy.run_path(str(TOP/'tools/build-settings.py'))['settings']()
ROOT = Path(LAYOUT['maintenance'])


@unittest.skipUnless(ROOT.exists(), 'prepared target root')
class InterfaceOwner(unittest.TestCase):
    def test_paused_ap_and_disconnected_sta_are_not_reused(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'tmp', prefix='fullmac-owner-') as folder:
            folder = Path(folder)
            common = (ROOT/'usr/share/hostap/common.uc').read_text()
            chooser = common.split('function find_reusable_wdev', 1)[1].split('function wdev_set_radio_mask', 1)[0]
            test = '''
let fullmac = true, devices = [], files = {};
function __phy_is_fullmac(phy) { return fullmac; }
let nl80211 = { const: {}, request: function() { return devices; } };
function readfile(path) { return files[path]; }
'''+'function find_reusable_wdev'+chooser+'''
function check(expected) {
    let result = find_reusable_wdev(0);
    if (result != expected) die(`expected ${expected}, got ${result}`);
}
devices = [{ifname:'wlan0'}, {ifname:'wlan1'}, {ifname:'idle'}];
files = {
 '/sys/class/net/wlan0/flags':'0x1003', // AP: admin UP, carrier DOWN during scan.
 '/sys/class/net/wlan0/operstate':'down',
 '/sys/class/net/wlan1/flags':'0x1003', // STA: admin UP, not associated yet.
 '/sys/class/net/wlan1/operstate':'down',
 '/sys/class/net/idle/flags':'0x1002', // Unowned, administratively DOWN.
 '/sys/class/net/idle/operstate':'down',
};
check('idle');
devices = [{ifname:'wlan0'}, {ifname:'wlan1'}];
check(null);
devices = [{ifname:'vanished'}, {ifname:'idle'}];
check('idle');
fullmac = false;
check(null);
print('PASS real fullmac chooser: paused AP, disconnected STA, idle VIF, vanished VIF, softmac\\n');
'''
            (folder/'test.uc').write_text(test)
            result = subprocess.run(['docker', 'run', '--rm', '--pull', 'never',
                '--network', 'none', '--platform', 'linux/arm64',
                '-v', str(ROOT)+':/target', '--entrypoint', '/bin/sh',
                LAYOUT['rootfs_image'], '-ec',
                'chroot /target /usr/bin/ucode /tmp/'+folder.name+'/test.uc'],
                text=True, capture_output=True, timeout=40)
            self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
            self.assertIn('PASS real fullmac chooser', result.stdout)
            print(result.stdout, end='')


if __name__ == '__main__':
    unittest.main()
