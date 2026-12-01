"""Removal with Fusion format 3 packages, and package errors that never offer a reset.

Format 3 ships payload/boot-components.bin instead of boot-linux.img. Removal
binds those components to the device's own stock Android boot, as installation
does, then appends the one-shot worker. All device access is simulated: the
fixtures below reuse test_uninstall/test_uninstall_evidence and only record the
commands that a real device would receive. Nothing here is a hardware check.
"""
import hashlib
import io
import json
from pathlib import Path
import runpy
import shutil
import struct
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import test_uninstall as fx
import test_uninstall_evidence as evidence
import test_expand_space as expansion
from backend import expand_space
from backend.boot_payload import COMPONENTS_PATH, GENERIC
from backend.package import PackageFileError, inspect_package
from backend.service import Service
from backend.state import Context
from backend.uninstall import prepare, persist, Uninstaller
from backend.uninstall_boot import archives, build, entries
from backend.uninstall_growth import PreservationUnavailable, base_boot, growth_tools

CODEC_SOURCE = Path(__file__).resolve().parents[1]/'runtime/luci-app-unisoc-ota/root/usr/lib/unisoc-ota/boot.py'
CODEC = runpy.run_path(str(CODEC_SOURCE))
KERNEL = b'G'*6000
INIT = (b'#!/bin/busybox sh\npersist() {\n    echo log\n}\nload_board_modules\n'
        b'ROOT_OFFSET=27762098176\nmount_userdata\n')
NATIVE_INIT = (b"#!/bin/busybox sh\n# U30PRO-MU300 storage bootstrap\nload_board_modules\n"
               b"log 'stage=storage-ready'\nmount_root\n")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def stock_boot():
    """A stock-like Android boot v4: the fixture boot without the Linux command line."""
    raw=bytearray(fx.boot('mu300'));raw[44:1580]=b'console=ttyS1 androidboot.hardware=ums512'.ljust(1536,b'\0')
    return bytes(raw)


def fusion_package(parent, *, init=INIT):
    """A minimal Fusion format 3 package, verified by the real inspect_package."""
    root=Path(tempfile.mkdtemp(prefix='fusion-',dir=parent));(root/'payload').mkdir();(root/'desktop').mkdir()
    components=CODEC['generic_payload'](KERNEL,CODEC['overlay']({'init':(init,0o100755)}))
    files={COMPONENTS_PATH:components,'payload/mu300-openwrt.tar.gz':b'rootfs','payload/busybox':b'busybox',
           'payload/rootfs-critical.sha256':b'','payload/rootfs.requirements':b''}
    for name,data in files.items():(root/name).write_bytes(data)
    shutil.copyfile(CODEC_SOURCE,root/'desktop/boot-runtime.py')
    for name in ('boot-payload.py','model-compat.py','device-payload.py'):(root/'desktop'/name).write_text('# fixture\n')
    (root/'OpenWrt-Installer.py').write_text('# fixture\n')
    layout={name.removeprefix('payload/'):name for name in files}
    manifest={'format':3,'product':'mu300','kernel':'6.18','boot_payload':dict(GENERIC),'magisk_layout':layout,
              'magisk':{name:digest(data) for name,data in files.items()},
              'desktop':{'desktop/'+n:digest((root/'desktop'/n).read_bytes())
                         for n in ('boot-runtime.py','boot-payload.py','model-compat.py','device-payload.py')}}
    (root/'desktop/manifest.json').write_text(json.dumps(manifest))
    return inspect_package(root)


def removals(store):
    return [r for r in store.list() if r['choices'].get('method')=='uninstall']


def use_package(adapter, package, verified):
    package.update(verified);adapter.package=package;adapter.root=Path(verified['path'])


class GenericRemoval(unittest.TestCase):
    """Real codec, real worker image, simulated device (NoOriginalRecord fixture)."""
    def setUp(self):
        self.case=evidence.NoOriginalRecord();self.case.setUp();self.addCleanup(self.case.tearDown)

    def configure(self, slot='a', *, init=INIT, template=None):
        case=self.case;case.configure('mu300',slot);f=case.fixture
        self.slot,self.other=slot,('b' if slot=='a' else 'a')
        self.verified=fusion_package(f.temp.name,init=init)
        use_package(f.adapter,f.package,self.verified)
        self.template=stock_boot() if template is None else template
        self.template_reads=[]
        original_read,original_shell=f.adb.read.side_effect,f.adb.shell.side_effect
        def read(command,expected_size=None):
            if command.startswith('cat /dev/block/by-name/boot_'):
                self.template_reads.append(command)
                if command != 'cat /dev/block/by-name/boot_'+slot:raise AssertionError('template from the Linux slot')
                # Like transport.Adb.read: unsized reads stop at 16 MiB.
                if (expected_size is None and len(self.template) > 16 << 20 or
                        expected_size is not None and expected_size != len(self.template)):
                    raise ValueError('Binary read size mismatch')
                return self.template
            if command.startswith('dd if=/dev/block/mmcblk0 '):
                return case.before[1] if ' skip=' in command else case.before[0]
            return original_read(command)
        def shell(command,**kwargs):
            if command.startswith(('umask 077; mkdir -p ','set -eu;')):
                self.critical.append((command,kwargs));return ''
            if command == 'blockdev --getsize64 /dev/block/by-name/boot_'+slot:
                return str(len(self.template))
            return original_shell(command,**kwargs)
        self.critical=[]
        f.adb.read=Mock(side_effect=read);f.adb.shell=Mock(side_effect=shell);f.adb.call=Mock()
        return f

    def plan(self, consent=None):
        f=self.case.fixture
        with patch('backend.uninstall.growth_tools',return_value={'openwrt-uninstall/tools/fixture':b'tool'}):
            plan,meta,files=prepare(f.adapter,self.case.store,f.device,consent)
        r=self.case.store.create(f.package,f.device,{'method':'uninstall'},plan)
        ctx=Context(self.case.store,r,lambda *_:None);persist(ctx,meta,files)
        return ctx

    def test_inspected_package_names_the_payloads_that_removal_reads(self):
        f=self.configure()
        self.assertEqual(self.verified['boot_payload'],GENERIC)
        self.assertIn(COMPONENTS_PATH,self.verified['payloads'])
        self.assertIn('desktop/boot-runtime.py',self.verified['payloads'])
        self.assertFalse((Path(self.verified['path'])/'payload/boot-linux.img').exists())
        base=base_boot(f.adapter,self.template)
        self.assertEqual(base,CODEC['generic_image'](self.template,(Path(self.verified['path'])/COMPONENTS_PATH).read_bytes()))

    def test_plan_binds_components_to_the_active_stock_boot_without_writes(self):
        for slot in ('a','b'):
            with self.subTest(slot=slot):
                f=self.configure(slot);ctx=self.plan()
                self.assertEqual(self.template_reads,['cat /dev/block/by-name/boot_'+slot])
                self.assertIn(('blockdev --getsize64 /dev/block/by-name/boot_'+slot,),
                              [call.args for call in f.adb.shell.call_args_list])
                self.assertEqual(ctx.record['plan']['data_action'],'grow-ext4')
                self.assertFalse(ctx.record['plan']['wipe'])
                self.assertEqual(self.critical,[])
                self.assertFalse(any('of=' in call.args[0] for call in f.adb.shell.call_args_list))

    def test_arm_builds_the_one_shot_boot_from_components_and_the_backed_up_android_boot(self):
        for slot in ('a','b'):
            with self.subTest(slot=slot):
                f=self.configure(slot);ctx=self.plan();self.template_reads.clear()
                def backup(_):
                    folder=ctx.directory/'backup';folder.mkdir()
                    fx.write_sparse(folder/('boot_'+slot+'.bin'),self.template)
                    fx.write_sparse(folder/('boot_'+self.other+'.bin'),self.case.boot)
                    (folder/'misc.bin').write_bytes(bytes(2048)+fx.android_bc(slot)+bytes(2016))
                f.adapter.backup=Mock(side_effect=backup)
                with patch('backend.uninstall.growth_tools',return_value={'openwrt-uninstall/tools/fixture':b'tool'}),\
                     patch('backend.uninstall.push_chunks'):
                    Uninstaller(None,ctx,f.adapter).arm(f.device)
                # The template came from the verified backup, not another device read.
                self.assertEqual(self.template_reads,[])
                self.assertEqual(ctx.record['effects']['uninstall-arm']['state'],'done')
                image=(ctx.directory/'uninstall/boot-uninstall.img').read_bytes()
                self.assertEqual(len(image),64 << 20)
                self.assertEqual(ctx.record['uninstall_boot_sha256'],digest(image))
                kernel,ram=struct.unpack_from('<II',image,8)
                self.assertEqual(image[4096:4096+kernel],KERNEL)
                self.assertEqual(image[44:1580].split(b'\0',1)[0],b'loglevel=5 openwrt.uninstall=1')
                # The device's own AVB metadata is retained, as in installation.
                _,old_at,old_size=struct.unpack_from('>QQQ',self.template,len(self.template)-52)
                _,new_at,new_size=struct.unpack_from('>QQQ',image,len(image)-52)
                self.assertEqual(image[new_at:new_at+new_size],self.template[old_at:old_at+old_size])
                start=4096+((kernel+4095)&~4095)
                files={n:b for archive in archives(image[start:start+ram]) for n,b,_ in entries(archive)}
                self.assertIn(b'exec /bin/busybox sh /openwrt-uninstall/worker.sh',files['init'])
                self.assertNotIn(b'mount_userdata',files['init'])
                self.assertIn(b':grow-ext4:',files['openwrt-uninstall/request'])
                self.assertEqual(files['openwrt-uninstall/tools/fixture'],b'tool')
                self.assertEqual(files['openwrt-uninstall/before-first'],self.case.before[0])
                writes=[command for command,_ in self.critical if command.startswith('set -eu;')]
                self.assertEqual(len(writes),1)
                self.assertIn('of=/dev/block/by-name/boot_'+self.other,writes[0])
                self.assertNotIn('of=/dev/block/by-name/boot_'+slot+' ',writes[0])
                self.assertIn(digest(image),writes[0])
                self.assertNotIn('wipe_data',writes[0])
                f.adb.call.assert_called_once_with('reboot') # Simulated only.

    def test_native_components_get_the_native_hook_and_android_slot(self):
        f=self.configure('b',init=NATIVE_INIT)
        image=build(base_boot(f.adapter,self.template),'mu300',{'openwrt-uninstall/request':b'x\n'},android_slot='b')
        kernel,ram=struct.unpack_from('<II',image,8);start=4096+((kernel+4095)&~4095)
        files={n:b for archive in archives(image[start:start+ram]) for n,b,_ in entries(archive)}
        self.assertEqual(files['etc/mu300-android-slot'],b'b\n')
        self.assertEqual(files['etc/mu300-desktop-root-mode'],b'prepare\n')
        self.assertNotIn(b'mount_root',files['init'])

    def test_missing_or_changed_components_are_errors_not_reset_offers(self):
        for change in ('missing','changed','codec'):
            with self.subTest(change=change):
                f=self.configure();root=Path(self.verified['path'])
                if change=='missing':(root/COMPONENTS_PATH).unlink()
                if change=='changed':(root/COMPONENTS_PATH).write_bytes(b'changed')
                if change=='codec':(root/'desktop/boot-runtime.py').write_text('generic_image = None\n')
                # Encrypted with no growth route: a real reason that would
                # otherwise reach the format prompt.
                f.device.update(encrypted=True,encryption_state='encrypted',encryption_type='file')
                consent=Mock(return_value=True)
                with self.assertRaises(PackageFileError):prepare(f.adapter,self.case.store,f.device,consent)
                consent.assert_not_called()
                self.assertEqual(removals(self.case.store),[])
                self.assertEqual(self.critical,[])

    def test_unusable_stock_boot_is_an_error_not_a_reset_offer(self):
        linux=bytearray(stock_boot());linux[44:1580]=b'loglevel=5'.ljust(1536,b'\0')
        for case,template,message in (('linux boot',bytes(linux),'stock boot template'),
                                      ('partition size',stock_boot()[:32 << 20],'Unsupported size')):
            with self.subTest(case=case):
                f=self.configure(template=template)
                consent=Mock(return_value=True)
                with self.assertRaisesRegex(ValueError,message):
                    prepare(f.adapter,self.case.store,f.device,consent)
                consent.assert_not_called()
                self.assertEqual(removals(self.case.store),[])

    def test_genuine_evidence_still_needs_explicit_consent_with_format_3(self):
        f=self.configure();f.device.update(encrypted=None,encryption_state='unknown')
        with self.assertRaises(PreservationUnavailable) as caught:self.plan()
        self.assertIn('encrypt',str(caught.exception))
        ctx=self.plan(lambda fingerprint:fingerprint==caught.exception.fingerprint)
        self.assertTrue(ctx.record['plan']['wipe'])
        self.assertEqual(ctx.record['plan']['data_action'],'reset')


class PackageErrors(unittest.TestCase):
    """E5 and format 2 MU300: missing package files stop removal planning."""
    def setUp(self):
        self.fx=fx.Journal();self.fx.setUp();self.addCleanup(self.fx.tearDown)
        evidence_patch=patch('backend.uninstall.inspect_installation',side_effect=lambda adapter,*a,**kw:fx.fixture_proof(adapter.kind))
        evidence_patch.start();self.addCleanup(evidence_patch.stop)

    def direct(self, family, filesystem='ext4', *, encrypted=False):
        """Unencrypted direct ext4/F2FS: preservation would otherwise succeed."""
        self.fx.configure(family)
        if encrypted:self.fx.device.update(encrypted=True,encryption_state='encrypted',encryption_type='file')
        else:self.fx.device.update(encrypted=False,encryption_state='unencrypted',encryption_type='')
        self.fx.adb.shell=Mock(side_effect=lambda command,**_:'/dev/block/mmcblk0p4' if command.startswith('readlink') else str(28*fx.GIB//512))
        self.fx.adb.read=Mock(return_value=fx.superblock(28*fx.GIB,filesystem))
        return self.fx

    def boot_path(self):
        return Path(self.fx.package['path'])/next(iter(self.fx.package['payloads']))

    def test_missing_or_changed_package_boot_never_offers_formatting(self):
        for family in ('e5','mu300'):
            for encrypted in (False,True):
                for change in ('missing','changed'):
                    with self.subTest(family=family,encrypted=encrypted,change=change):
                        f=self.direct(family,encrypted=encrypted)
                        if change=='missing':self.boot_path().unlink()
                        else:self.boot_path().write_bytes(b'changed')
                        consent=Mock(return_value=True)
                        with patch('backend.uninstall.growth_tools',return_value={'openwrt-uninstall/tools/fixture':b'tool'}),\
                             self.assertRaises(PackageFileError):
                            prepare(f.adapter,f.store,f.device,consent)
                        consent.assert_not_called()
                        self.assertEqual(removals(f.store),[])
                        self.assertFalse(any('of=' in call.args[0] for call in f.adb.shell.call_args_list))

    def test_missing_or_changed_growth_tools_are_package_errors(self):
        f=self.direct('mu300')
        repair=Path(f.package['path'])/'desktop/files/boot/repair'
        consent=Mock(return_value=True)
        with self.assertRaisesRegex(PackageFileError,'tool list'):prepare(f.adapter,f.store,f.device,consent)
        repair.mkdir(parents=True);(repair/'sbin').mkdir()
        (repair/'sbin/resize2fs').write_bytes(b'tool')
        (repair/'manifest.json').write_text(json.dumps({'sha256':{'sbin/resize2fs':'0'*64}}))
        with self.assertRaisesRegex(PackageFileError,'checksum'):prepare(f.adapter,f.store,f.device,consent)
        (repair/'manifest.json').write_text(json.dumps({'sha256':{'sbin/e2fsck':'0'*64}}))
        with self.assertRaisesRegex(PackageFileError,'Missing maintenance tool'):prepare(f.adapter,f.store,f.device,consent)
        (repair/'manifest.json').write_text(json.dumps({'sha256':{'../escape':'0'*64}}))
        with self.assertRaisesRegex(PackageFileError,'Unsafe'):prepare(f.adapter,f.store,f.device,consent)
        consent.assert_not_called()
        # E5 ext4 tools are a verified payload of their own.
        f=self.direct('e5')
        with self.assertRaisesRegex(PackageFileError,'ext4-tools.tar'):prepare(f.adapter,f.store,f.device,consent)
        consent.assert_not_called()
        self.assertEqual(removals(f.store),[])

    def test_incompatible_tools_remain_preservation_evidence(self):
        f=self.direct('mu300')
        with patch('backend.uninstall.growth_tools',side_effect=ValueError('Package lacks compatible filesystem tools')),\
             self.assertRaises(PreservationUnavailable):
            prepare(f.adapter,f.store,f.device)

    def test_local_errors_during_preservation_checks_are_not_evidence(self):
        for error in (OSError('local disk'),KeyError('volume')):
            with self.subTest(error=type(error).__name__):
                f=self.direct('mu300');consent=Mock(return_value=True)
                with patch('backend.uninstall.growth_tools',side_effect=error),self.assertRaises(type(error)):
                    prepare(f.adapter,f.store,f.device,consent)
                consent.assert_not_called()

    def test_service_reports_the_package_error_without_a_format_prompt(self):
        f=self.direct('mu300',encrypted=True);self.boot_path().unlink()
        service=Service('.',f.store,io.StringIO());service.package=f.package
        f.adapter.probe=Mock(side_effect=lambda *_:f.device)
        original_read=f.adb.read
        f.adb.read=Mock(side_effect=lambda command:bytes(4096) if 'by-name/boot_' in command else original_read(command))
        service.adapters=lambda *_:f.adapter
        with self.assertRaises(PackageFileError):
            service.dispatch({'protocol':1,'command':'plan','params':{'serial':'selected',
                              'choices':{'method':'uninstall'}}})
        self.assertIsNone(service.uninstall_reset_prompt)
        self.assertEqual(removals(f.store),[])


class ExpansionPackageErrors(unittest.TestCase):
    def test_missing_growth_tools_stop_expansion_instead_of_offering_reset(self):
        case=expansion.Workflow();case.setUp();self.addCleanup(case.tearDown)
        consent=Mock(return_value=True)
        # The fixture package has no desktop/files/boot/repair directory.
        with patch.object(expand_space,'growth_tools',side_effect=growth_tools),self.assertRaises(PackageFileError):
            expand_space.prepare(case.adapter,case.device,consent)
        consent.assert_not_called()


if __name__ == '__main__':
    unittest.main()
