"""Native boot containers on ordinary files; no connected device access.

The differential-OTA binder and its companion transactions (bind, native_prepare,
native_commit, ...) were removed in phase F; fusion-update builds native containers
with native_images (tests/test_fusion_update.py).
"""
import hashlib
from pathlib import Path
import stat
import struct
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
# G5 retired the host installer: its modules come from the frozen copy (installer/conformance/frozen.py)
import runpy
runpy.run_path(str(Path(__file__).resolve().parents[1]/'conformance/frozen.py'))['backend']()

from backend.native_boot import codec
from backend.model_compat import mu300_android, mu300_runtime

boot = codec()


def framed(payload, size=1 << 20):
    payload += bytes(-len(payload) % 4096)
    metadata = b'AVB0'+bytes(252)
    footer = struct.pack('>4sIIQQQ28s',b'AVBf',1,0,len(payload),len(payload),len(metadata),bytes(28))
    return payload+metadata+bytes(size-len(payload)-len(metadata)-64)+footer


def image(kernel=b'KERNEL',ram=b'RAM',size=1 << 20):
    header=bytearray(4096);header[:8]=b'ANDROID!'
    struct.pack_into('<II',header,8,len(kernel),len(ram))
    struct.pack_into('<I',header,20,1584);struct.pack_into('<I',header,40,4)
    header[44:55]=b'loglevel=5\0'
    return framed(bytes(header)+kernel+bytes(-len(kernel)%4096)+ram,size)


def vendor(ram=b'OLD',dtb=b'THIS-UNIT-DTB',config=b'actual-bootconfig'):
    header=bytearray(4096);header[:8]=b'VNDRBOOT'
    struct.pack_into('<II',header,8,4,4096);struct.pack_into('<I',header,24,len(ram))
    struct.pack_into('<I',header,2100,len(dtb));struct.pack_into('<4I',header,2112,108,1,108,len(config))
    table=struct.pack('<III',len(ram),0,1)+bytes(96)
    return framed(bytes(header)+ram+bytes(-len(ram)%4096)+dtb+bytes(-len(dtb)%4096)+table+bytes(-len(table)%4096)+config)


def native_init(android='b',text=b''):
    content=(b'#!/bin/sh\n# U30PRO-MU300 storage bootstrap\n'+text+
             b"\nlog 'stage=switch-root platform=u30pro'\nexec switch_root /newroot /sbin/init\n")
    return boot.overlay({'init':(content,stat.S_IFREG|0o755),
        'etc/mu300-android-slot':((android+'\n').encode(),stat.S_IFREG|0o644),
        'etc/mu300-desktop-root-mode':(b'part\n',stat.S_IFREG|0o644)})


class NativeCodec(unittest.TestCase):


    def test_f50pro_model_binding_preserves_magic_stock_dtb_and_is_idempotent(self):
        ram=native_init()+boot.overlay({'etc/mu300-model':(b'f50pro\n',stat.S_IFREG|0o644)})
        canonical=image(b'NEW',ram)
        templates={'boot':image(),'vendor_boot':vendor(),'init_boot':image(b'',b'ANDROID')}
        for _ in range(3):
            outputs=boot.native_images(canonical,templates)
            self.assertEqual(outputs['boot'][44:55],b'loglevel=5\0')
            args=outputs['vendor_boot'][28:2076].split(b'\0',1)[0].split()
            self.assertEqual(args.count(b'u30pro_sim_mux.layout=mu3356'),1)
            self.assertEqual(args.count(b'u30pro_ump965x_fgu.battery_present=0'),1)
            self.assertEqual(args.count(b'u30pro_sgm41513.battery_present=0'),1)
            self.assertEqual(args.count(b'f50pro_external_power_only=1'),1)
            self.assertEqual(boot.native_vendor_parts(outputs['vendor_boot'])[1:3],
                             (b'THIS-UNIT-DTB',b'actual-bootconfig'))
            templates=outputs
        # An explicitly selected U30 Pro product restores only owned parameters.
        u30=image(b'NEW',native_init()+boot.overlay({'etc/mu300-model':(b'u30pro\n',stat.S_IFREG|0o644)}))
        restored=boot.native_images(u30,templates)
        self.assertNotIn(b'battery_present=0',restored['vendor_boot'][28:2076])
        self.assertNotIn(b'layout=mu3356',restored['vendor_boot'][28:2076])
        self.assertNotIn(b'f50pro_external_power_only=',restored['vendor_boot'][28:2076])

    def test_native_product_marker_is_not_an_arbitrary_parameter_injection(self):
        bad=native_init()+boot.overlay({'etc/mu300-model':(b'f50pro unsafe=1\n',stat.S_IFREG|0o644)})
        with self.assertRaisesRegex(ValueError,'product marker'):
            boot.native_images(image(b'NEW',bad),{'boot':image(),'vendor_boot':vendor(),'init_boot':image(b'',b'ANDROID')})

    def test_shared_codec_preserves_device_dtb_config_and_empties_android_init(self):
        templates={'boot':image(),'vendor_boot':vendor(),'init_boot':image(b'',b'ANDROID')}
        actual=boot.native_images(image(b'NEW',b'NEW-RAM'),templates)
        self.assertEqual(boot.native_boot_parts(actual['boot']),(b'NEW',b'NEW-RAM'))
        self.assertEqual(boot.native_vendor_parts(actual['vendor_boot'])[1:3],(b'THIS-UNIT-DTB',b'actual-bootconfig'))
        self.assertEqual(boot.native_vendor_parts(actual['vendor_boot'])[0],b'NEW-RAM')
        self.assertEqual(list(boot.entries(next(boot.archives(boot.native_boot_parts(actual['init_boot'])[1])))),[])

    def test_u30pro_model_identity_is_package_specific_and_unknown_still_warns(self):
        self.assertEqual(mu300_android('MU5358','MU5358','ums9632','u30pro'),('u30pro',None))
        self.assertIsNotNone(mu300_android('MU5358','MU5358','ums9632')[1])
        self.assertIsNotNone(mu300_android('unknown','variant','ums9632','u30pro')[1])
        self.assertIsNone(mu300_runtime('u30pro','u30pro'))
        self.assertIsNotNone(mu300_runtime('u30pro'))
        self.assertIsNone(mu300_runtime('f50'))


    def test_malformed_footer_fragment_table_and_overflow_are_rejected(self):
        templates={'boot':image(),'vendor_boot':vendor(),'init_boot':image(b'',b'ANDROID')}
        for problem in ('footer','table','extent'):
            bad=bytearray(templates['vendor_boot'])
            if problem=='footer':bad[-64:-60]=b'BAD!'
            elif problem=='table':struct.pack_into('<I',bad,2116,2)
            else:struct.pack_into('<I',bad,24,1 << 30)
            with self.subTest(problem=problem),self.assertRaises(ValueError):
                boot.native_images(image(),dict(templates,vendor_boot=bad))


class NativeInstaller(unittest.TestCase):
    def test_full_native_kernel_release_uses_the_actual_series(self):
        from backend.mu300_update import kernel_series
        for value,wanted in (('7.2','7.2.'),('6.18','6.18.'),('6.12.94-u30pro-p1','6.12.'),('6.12.94+native','6.12.')):
            self.assertEqual(kernel_series(value),wanted)
        with self.assertRaises(ValueError):kernel_series('7.2; command')

    def test_read_only_route_proves_matching_ramdisks_and_rejects_mixed_cohorts(self):
        import re
        canonical=image(b'NEW',native_init())
        parts=boot.native_images(canonical,{'boot':image(),'vendor_boot':vendor(),'init_boot':image(b'',b'ANDROID')})
        def region(command):
            name=re.search(r'by-name/(boot|vendor_boot|init_boot)_[ab]',command)[1]
            first=int(re.search(r'skip=(\d+)',command)[1]);count=int(re.search(r'count=(\d+)',command)[1])
            return parts[name][first*4096:(first+count)*4096]
        def shell(command):
            name=re.search(r'by-name/(boot|vendor_boot|init_boot)_[ab]',command)[1]
            if command.startswith('blockdev'):return str(len(parts[name]))
            length=int(re.search(r'head -c (\d+)',command)[1])
            return hashlib.sha256(region(command)[:length]).hexdigest()+'  -'
        for slot in ('a','b'):
            self.assertEqual(boot.native_inspect_route(region,shell,slot)['slot'],slot)
        bad=bytearray(parts['vendor_boot']);bad[4096]^=1;parts['vendor_boot']=bad
        with self.assertRaisesRegex(ValueError,'inconsistent'):boot.native_inspect_route(region,shell,'b')

    def test_ssh_preparation_is_binary_checked_and_preserves_actual_dtb(self):
        from backend.native_boot import prepare_ssh
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp);canonical=folder/'boot.img';canonical.write_bytes(image(b'NEW',native_init()))
            originals={'vendor_boot':vendor(),'init_boot':image(b'',b'ANDROID')}
            def info(client,command):
                name='vendor_boot' if 'vendor_boot' in command else 'init_boot'
                return str(len(originals[name])//512)+'\n'+hashlib.sha256(originals[name]).hexdigest()+'  partition'
            def read(client,command,count):
                self.assertNotIn('of=',command)
                name='vendor_boot' if 'vendor_boot' in command else 'init_boot'
                self.assertEqual(count,len(originals[name]));return originals[name]
            outputs,manifest=prepare_ssh(None,info,read,canonical,'a',folder)
            self.assertEqual(manifest.read_text().splitlines()[0],'U30PRO-BOOT-V1 a')
            self.assertEqual(boot.native_vendor_parts(outputs['vendor_boot'].read_bytes())[1],b'THIS-UNIT-DTB')
            self.assertNotIn('boot',outputs)
            with self.assertRaisesRegex(ValueError,'readback'):
                prepare_ssh(None,info,lambda *args:b'corrupt',canonical,'b',folder)

    def test_native_uninstall_uses_storage_before_root_and_keeps_maintenance_flag(self):
        from backend.uninstall_boot import build,archives,entries
        init=b"#!/bin/sh\n# U30PRO-MU300 storage bootstrap\nlog 'stage=wait-storage'\nlog 'stage=storage-ready'\nDO_NOT_MOUNT_ROOT\n"
        ram=boot.overlay({'init':(init,stat.S_IFREG|0o755)})
        source=image(b'KERNEL',ram,64 << 20)
        for slot in ('a','b'):
            updated=build(source,'mu300',{},android_slot=slot)
            members={name:data for archive in archives(boot.native_boot_parts(updated)[1]) for name,data,mode in entries(archive)}
            self.assertNotIn(b'DO_NOT_MOUNT_ROOT',members['init'])
            self.assertIn(b'openwrt-uninstall/worker.sh',members['init'])
            self.assertEqual(members['etc/mu300-android-slot'],(slot+'\n').encode())
            self.assertEqual(members['etc/mu300-desktop-root-mode'],b'prepare\n')
            templates={'boot':image(),'vendor_boot':vendor(),'init_boot':image(b'',b'ANDROID')}
            result=boot.native_images(updated,templates)
            self.assertIn(b'openwrt.uninstall=1',result['boot'][44:1580])
            self.assertEqual(boot.native_boot_parts(result['boot'])[1],boot.native_vendor_parts(result['vendor_boot'])[0])

    def test_uninstall_overrides_a_bound_root_mode_for_post_removal_retries(self):
        from backend.uninstall_boot import build,archives,entries
        init=b"#!/bin/sh\n# U30PRO-MU300 storage bootstrap\nlog 'stage=storage-ready'\nDO_NOT_MOUNT_ROOT\n"
        for previous in (b'part\n',b'sd\n'):
            ram=boot.overlay({'init':(init,stat.S_IFREG|0o755),
                'etc/mu300-desktop-root-mode':(previous,stat.S_IFREG|0o644)})
            updated=build(image(b'KERNEL',ram,64 << 20),'mu300',{},android_slot='b')
            members={name:data for archive in archives(boot.native_boot_parts(updated)[1]) for name,data,mode in entries(archive)}
            self.assertEqual(members['etc/mu300-desktop-root-mode'],b'prepare\n')
            self.assertNotIn(b'DO_NOT_MOUNT_ROOT',members['init'])


if __name__=='__main__':unittest.main(verbosity=2)
