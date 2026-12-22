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
            # (as the staging before --no-backup-if-mismatch did it: at an offset, GNU patch kept hostapd.uc.orig)
            subprocess.run(['patch','--batch','--fuzz=0','-p1','-d',tmp,'-i',str(PATCH)],check=True,capture_output=True)
            self.assertTrue(target.with_name('hostapd.uc.orig').is_file())
            receipt=root/'shared-patches.json'
            receipt.write_text(json.dumps({PATCH.name:{'patch':module['digest'](PATCH),'result':module['digest'](target)}}))
            module['stage'](root,PATCH.parent,receipt)
            # that backup does not reach the image, and the band patch made none
            self.assertEqual(sorted(p.name for p in target.parent.iterdir()),['hostapd.uc'])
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
            # both apply at an offset here, which made GNU patch keep hostapd.uc.orig: no backup now
            self.assertEqual(sorted(p.name for p in target.parent.iterdir()),['hostapd.uc'])
            self.assertEqual(module['leftovers'](root),[])
            before=target.read_bytes();saved=receipt.read_bytes()
            source=patch_dir/BAND_PATCH.name
            source.write_text(source.read_text()+'\n')
            with self.assertRaises(ValueError):module['stage'](root,patch_dir,receipt)
            self.assertEqual(target.read_bytes(),before)
            self.assertEqual(receipt.read_bytes(),saved)

    def test_patch_leftovers_stop_the_build_and_the_root_check(self):
        module=runpy.run_path(str(PATCH.parents[1].parent/'tools/stage-wifi-patches.py'))
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);target=root/'usr/share/ucode/wifi/hostapd.uc';target.parent.mkdir(parents=True)
            target.write_text(SOURCE.replace('CIPHER',''))
            receipt=root/'shared-patches.json'
            module['stage'](root,PATCH.parent,receipt)
            before=target.read_bytes();saved=receipt.read_bytes()
            for name in ('hostapd.uc.rej','hostapd.uc~'):
                stray=target.with_name(name);stray.write_text('x')
                self.assertEqual(module['leftovers'](root),[name])
                with self.assertRaisesRegex(ValueError,'Patch leftovers'):module['stage'](root,PATCH.parent,receipt)
                self.assertTrue(stray.exists())
                self.assertEqual((target.read_bytes(),receipt.read_bytes()),(before,saved))
                stray.unlink()
            # the generator's neighbours stay
            other=target.with_name('common.uc');other.write_text('x')
            module['stage'](root,PATCH.parent,receipt)
            self.assertTrue(other.exists())
        # the release's root check refuses them as well
        check=(TOP/'tools/test-u30pro-root.py').read_text(encoding='utf-8')
        self.assertIn("assert not scope['leftovers'](ROOT)",check)


if __name__ == '__main__':
    unittest.main()
