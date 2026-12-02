"""U30 Pro and F50 Pro first boot follow the same hotspot rule as the other models: no fixed password, no shipped name."""
import re
import runpy
import unittest
from pathlib import Path

from helpers import BIN
import test_model_name as shared
TOP = Path(__file__).resolve().parents[1]  # this platform directory

SCAN = ('tools', 'devices', 'rootfs', 'openwrt', 'desktop')


class ProDefaults(unittest.TestCase):
    def test_the_shipped_wireless_config_with_a_fixed_key_is_gone(self):
        self.assertFalse((TOP / 'devices/u30pro/overlay/etc/config/wireless').exists())
        self.assertTrue((TOP / 'devices/u30pro/overlay/etc/config/network').is_file())

    def test_the_root_checks_refuse_a_shipped_wireless_config(self):
        # The overlay file was gone from the tree, but a retained prepared root still carried it into R0.5 and B1.
        text = (TOP / 'tools/test-u30pro-root.py').read_text(encoding='utf-8')
        self.assertIn("assert not (ROOT/'etc/config/wireless').exists()", text)

    def test_no_fixed_password_is_left_in_the_platform_tree(self):
        found = []
        for top in SCAN:
            for path in (TOP / top).rglob('*'):
                if path.is_file() and path.suffix in ('', '.py', '.sh', '.json', '.md', '.uc', '.js', '.conf') and path.stat().st_size < 2 << 20:
                    try:
                        if 'openwrt1234' in path.read_text(encoding='utf-8'):
                            found.append(str(path.relative_to(TOP)))
                    except (UnicodeDecodeError, OSError):
                        pass
        self.assertEqual(found, [])

    def test_the_package_ships_no_hotspot_name_or_password(self):
        text = (TOP / 'tools/u30pro-package.py').read_text(encoding='utf-8')
        line = next(l for l in text.splitlines() if "'hotspot.conf'" in l)
        self.assertNotIn('SSID', line)
        self.assertNotIn('PSK', line)
        self.assertNotIn('-OpenWrt', text)

    def test_product_hostnames_are_the_model_names_of_the_device_library(self):
        profile = runpy.run_path(str(TOP / 'tools/ums9632-profile.py'))['selected']
        self.assertEqual(profile('u30pro')['hostname'], 'U30Pro')
        self.assertEqual(profile('f50pro')['hostname'], 'F50Pro')
        names = {name for _, _, _, name in shared.MODELS}
        self.assertLessEqual({'U30Pro', 'F50Pro', 'M3Pro'}, names)

    def test_the_package_checks_its_hostname_against_the_model(self):
        text = (TOP / 'tools/u30pro-package.py').read_text(encoding='utf-8')
        self.assertIn("{'u30pro':'U30Pro','f50pro':'F50Pro'}[MODEL['id']]", text)
        # the hostname itself is 90-mu300's first-setup default (the model name lib/model-name.sh reads from
        # /etc/mu300/model); 99-u30pro no longer writes it, so an update keeps the hostname the user chose
        self.assertNotIn("hostname='", text)
        first = (TOP.parents[1] / 'openwrt/overlay/etc/uci-defaults/90-mu300').read_text(encoding='utf-8')
        self.assertIn("set system.@system[0].hostname='$model_name'", first)


class ProWifiConfig(shared.FakeRoot):
    def test_generated_ap_keeps_the_two_options_the_old_overlay_carried(self):
        (self.root / 'etc' / 'config').mkdir()
        (self.root / 'sys' / 'class' / 'ieee80211' / 'phy0').mkdir(parents=True)
        (self.root / 'etc' / 'openwrt_release').write_text('DISTRIB_ID=OpenWrt\n')
        (self.root / 'etc' / 'mu300' / 'platform').write_text('u30pro\n')
        self.stub('uci', shared.UCI)
        self.stub('wifi', 'exit 0')
        for shell in self.each_shell():
            (self.tmp / 'uci.batch').unlink(missing_ok=True)
            (self.root / 'etc' / 'mu300' / 'wifi-configured').unlink(missing_ok=True)
            (self.root / 'etc' / 'mu300' / 'hotspot.conf').write_text('BAND=5\nCHANNEL=36\nCOUNTRY=CN\n')
            r = self.script(shell, BIN / 'openwrt-wifi-config', **self.device('u30pro', 'u30pro'))
            self.assertEqual(r.returncode, 0, r.stderr)
            batch = (self.tmp / 'uci.batch').read_text()
            self.assertIn("set wireless.ap0.ssid='U30Pro-ABCD'\n", batch)
            self.assertIn("set wireless.ap0.bss_load_update_period='0'\n", batch)
            self.assertIn("set wireless.ap0.disassoc_low_ack='0'\n", batch)
            self.assertIn("set wireless.radio0.htmode='HE80'\n", batch)
            self.assertRegex(re.search(r"set wireless\.ap0\.key='(.*)'", batch).group(1), shared.PSK)


if __name__ == '__main__':
    unittest.main()
