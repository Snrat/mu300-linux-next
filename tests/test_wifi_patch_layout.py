"""Each platform's wifi-scripts patches must apply to stock and SAE-patched wifi-scripts."""
import runpy
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

TOP=Path(__file__).resolve().parents[1]
# Each platform's patches, in the order its build applies them. They stay per platform:
# the UMS9632 prepared roots record the digest of each applied patch
# (platforms/ums9632/tools/stage-wifi-patches.py), and the MU300 build's single patch
# lays out hostapd.uc differently, so one shared file would change an image.
PLATFORMS={
    'mu300':(TOP/'openwrt/patches/wifi-scripts-no-dfs.patch',),
    'ums9632':(TOP/'platforms/ums9632/openwrt/patches/wifi-scripts-no-dfs.patch',
               TOP/'platforms/ums9632/openwrt/patches/wifi-scripts-chanlist-band.patch'),
}
SOURCE="""import {
	append, append_raw, append_vars, dump_config, flush_config, set_default,
	wiphy_info, wiphy_band
} from 'wifi.common';
import { validate } from 'wifi.validate';
function device_capabilities(config) {
	let phy = config.phy;
	phy = wiphy_info(phy);
	let band = wiphy_band(phy, config.band);

	phy_capabilities.ht_capa = band.ht_capa ?? 0;
CIPHER}

function generate(config) {
	if (!config)
		die('unknown phy');

	set_device_defaults(config);

	device_log_append(config);
}
"""

@unittest.skipUnless(shutil.which('patch'),'requires GNU patch')
class PatchLayouts(unittest.TestCase):
    def test_stock_and_sae_generators(self):
        for (platform,patches),cipher in [(item,cipher) for item in PLATFORMS.items() for cipher in
                ['', '\tphy_features.cipher_gcmp256 = WLAN_CIPHER_SUITE_GCMP_256 in (phy.cipher_suites ?? []);\n']]:
            with self.subTest(platform=platform,cipher_in_hostapd=bool(cipher)),tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp);p=root/'usr/share/ucode/wifi/hostapd.uc';p.parent.mkdir(parents=True)
                p.write_text(SOURCE.replace('CIPHER',cipher))
                for patch in patches:
                    result=subprocess.run(['patch','--batch','--fuzz=0','-p1','-d',tmp,'-i',str(patch)],capture_output=True,text=True)
                    self.assertEqual(result.returncode,0,patch.name+': '+result.stdout+result.stderr)
                text=p.read_text()
                self.assertEqual(text.count('function device_no_dfs(config)'),1)
                self.assertEqual(text.count('device_no_dfs(config);'),1)
                self.assertEqual(text.count('function device_chanlist_band(config)'),1)
                self.assertEqual(text.count('device_chanlist_band(config);'),1)
                self.assertLess(text.index('device_chanlist_band(config);'),text.index('device_no_dfs(config);'))
                self.assertIn('config.channel = 36;',text)
                self.assertNotRegex(text,r'config\.htmode\s*=(?!=)')

    def test_ums9632_build_stages_its_list(self):
        patches=PLATFORMS['ums9632']
        stage=runpy.run_path(str(TOP/'platforms/ums9632/tools/stage-wifi-patches.py'))
        self.assertEqual(stage['PATCHES'],tuple(p.name for p in patches))
        package=(TOP/'platforms/ums9632/tools/u30pro-package.py').read_text(encoding='utf-8')
        self.assertIn("['stage'](ROOT,TOP/'openwrt/patches',patched)",package)
        self.assertEqual({p.parent for p in patches},{TOP/'platforms/ums9632/openwrt/patches'})
