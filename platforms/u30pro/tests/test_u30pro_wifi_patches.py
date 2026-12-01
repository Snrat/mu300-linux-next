"""stage-wifi-patches.py: a prepared root takes each reviewed Wi-Fi patch once, checked by its receipt.

The patch files are this platform's (tests/test_wifi_patch_layout.py PLATFORMS['ums9632'] says why).
"""
import json
import runpy
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401  (puts the shared tests on sys.path)
from test_wifi_patch_layout import SOURCE

TOP = Path(__file__).resolve().parents[1]  # this platform directory
PATCH = TOP / 'openwrt/patches/wifi-scripts-no-dfs.patch'
BAND_PATCH = PATCH.with_name('wifi-scripts-chanlist-band.patch')


@unittest.skipUnless(shutil.which('patch'), 'requires GNU patch')
class StageWifiPatches(unittest.TestCase):
    def test_prepared_root_migrates_once_and_checks_composed_receipts(self):
        module=runpy.run_path(str(PATCH.parents[1].parent/'tools/stage-wifi-patches.py'))
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);target=root/'usr/share/ucode/wifi/hostapd.uc';target.parent.mkdir(parents=True)
            target.write_text(SOURCE.replace('CIPHER',''))
            subprocess.run(['patch','--batch','--fuzz=0','-p1','-d',tmp,'-i',str(PATCH)],check=True,capture_output=True)
            receipt=root/'shared-patches.json'
            receipt.write_text(json.dumps({PATCH.name:{'patch':module['digest'](PATCH),'result':module['digest'](target)}}))
            module['stage'](root,PATCH.parent,receipt)
            before=target.read_bytes();saved=receipt.read_bytes()
            module['stage'](root,PATCH.parent,receipt)
            self.assertEqual(target.read_bytes(),before)
            self.assertEqual(receipt.read_bytes(),saved)
            records=json.loads(saved)
            self.assertEqual(records[PATCH.name]['result'],records[BAND_PATCH.name]['result'])
            target.write_text(target.read_text()+'\n// unreviewed change\n')
            changed=target.read_bytes()
            with self.assertRaises(ValueError):module['stage'](root,PATCH.parent,receipt)
            self.assertEqual(target.read_bytes(),changed)

    def test_fresh_root_and_changed_patch_source(self):
        module=runpy.run_path(str(PATCH.parents[1].parent/'tools/stage-wifi-patches.py'))
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);target=root/'usr/share/ucode/wifi/hostapd.uc';target.parent.mkdir(parents=True)
            target.write_text(SOURCE.replace('CIPHER',''))
            patch_dir=root/'patches';patch_dir.mkdir()
            for source in (PATCH,BAND_PATCH):shutil.copyfile(source,patch_dir/source.name)
            receipt=root/'shared-patches.json'
            module['stage'](root,patch_dir,receipt)
            before=target.read_bytes();saved=receipt.read_bytes()
            source=patch_dir/BAND_PATCH.name
            source.write_text(source.read_text()+'\n')
            with self.assertRaises(ValueError):module['stage'](root,patch_dir,receipt)
            self.assertEqual(target.read_bytes(),before)
            self.assertEqual(receipt.read_bytes(),saved)


if __name__ == '__main__':
    unittest.main()
