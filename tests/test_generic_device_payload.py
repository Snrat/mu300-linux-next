"""Exercise the actual on-device-payload protocol without attaching hardware."""
import hashlib
import io
import json
from pathlib import Path
import runpy
import shutil
import stat
import struct
import subprocess
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
import os
from unittest.mock import patch
import zlib

TOP = Path(__file__).resolve().parents[1]
PRO = TOP/'platforms/ums9632'
BACKEND = TOP/'installer/backend'
CODEC_SOURCE = TOP/'installer/runtime/luci-app-unisoc-ota/root/usr/lib/unisoc-ota/boot.py'
CODEC = runpy.run_path(str(CODEC_SOURCE))
SOURCE = runpy.run_path(str(BACKEND/'device_payload.py'))

PROFILES = {
    'mu300': ('MU5352', 'MU5352', 'ums9620'),
    'u30pro': ('MU5358D', 'MU5358', 'ums9632'),
    'f50pro': ('MU3356', 'F50 Pro', 'ums9632'),
}
STOCK = bytearray(64 << 20)
STOCK[:8] = b'ANDROID!'
struct.pack_into('<I', STOCK, 40, 4)
STOCK[-64:-60] = b'AVBf'
struct.pack_into('>QQQ', STOCK, len(STOCK)-52, 4096, 4096, 4096)


def live(slot):
    block = bytearray(32)
    block[:4] = ('_'+slot).encode()+bytes(2)
    block[4:8] = b'BCAB'
    block[8:10] = b'\x01\x02'
    struct.pack_into('<I', block, 28, zlib.crc32(block[:28]))
    return bytes(block)


def vendor_tar(incomplete=False):
    output = io.BytesIO()
    files = {
        'vendor/bin/modem_control': b'modem',
        'apex/com.android.runtime/bin/linker64': b'linker',
        'linkerconfig/ld.config.txt': b'',
        'dev-properties/property_info': b'private',
    }
    if incomplete:
        del files['vendor/bin/modem_control']
    with tarfile.open(fileobj=output, mode='w') as archive:
        for name, data in files.items():
            entry = tarfile.TarInfo('opt/mu300/android/'+name)
            entry.size = len(data)
            archive.addfile(entry, io.BytesIO(data))
    return output.getvalue()


class Android:
    p = '/data/local/tmp/mu300-desktop-000000000000'
    t = p+'/work'
    xml = b'<modem><path /></modem>'

    def __init__(self, args, profile, broken=False):
        self.args, self.profile, self.broken = args, profile, broken
        self.slot, self.linux, self.serial, self.model = 'a', 'b', 'device-test', profile
        self.events = []
        self.uploads = {}
        self.vendor = vendor_tar(broken)

    def shell(self, command, **kwargs):
        if command.startswith('getprop ro.product.model'):
            return '\n'.join(PROFILES[self.profile])
        if command.startswith('getprop ro.build'):
            return 'fixture/build/1'
        if command.startswith('blockdev --getsize64'):
            return str(64 << 20)
        if command.startswith('set -eu; umask'):
            self.events.append('vendor-preflight')
            self.preflight = command
            if self.profile != 'mu300' and self.broken:
                raise ValueError('AIC8800 input missing')
            return 'a'*64 + '  vendor.sha256'
        if command.startswith('stat') and command.endswith('.xml'):
            return str(len(self.xml))
        if command.startswith('stat'):
            return str(len(self.vendor))
        if command.startswith('rm -f'):
            return ''
        if command.startswith('if [ -b /dev/block/mmcblk1p1'):
            return '/dev/block/mmcblk1p1'
        if command.startswith('cat /sys/class/block/'):
            return '4194304'
        if command.startswith('sha256sum'):
            return 'f'*64+'  image'
        raise AssertionError(command)

    def read(self, command, expected_size=None):
        # The desktop reader refuses unsized reads above 16 MiB, so every payload read states its size.
        if command.startswith('cat /dev/block/by-name/boot_'):
            self.events.append('stock-boot')
            data = bytes(STOCK)
        elif command.endswith('.xml'):
            data = self.xml
        elif command.endswith('/vendor.tar'):
            data = self.vendor
        else:
            raise AssertionError(command)
        if expected_size != len(data):
            raise AssertionError(f'{command}: read of {len(data)} bytes stated {expected_size}')
        return data

    def push(self, path, name):
        if not Path(path).is_file():
            raise AssertionError(path)
        self.events.append(name)

    def live(self):
        return live(self.slot)

    def storage(self):
        return {'ROOT': 'testp7', 'CID': 'fixture-cid'}

    def backup(self, path, storage):
        self.native_backup = path
        self.events.append('backup')

    def prepare_payload(self, *args, **kwargs):
        self.events.append('upload')

    def put(self, value, name):
        self.events.append(name)
        self.uploads[name] = value

    def run(self, command, **kwargs):
        self.events.append(command)

    def flash(self, image, bc):
        self.events.append('flash')
        self.final = image
        self.control = bc


class GenericDevice(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root/'payload').mkdir()
        (self.root/'desktop').mkdir()
        self.ram = CODEC['overlay']({'init': (b'fixture', 0o100755)})
        self.components = CODEC['generic_payload'](b'fixture kernel', self.ram)
        (self.root/'payload/boot-components.bin').write_bytes(self.components)
        for source, target in [
            (CODEC_SOURCE, 'boot-runtime.py'), (BACKEND/'boot_payload.py', 'boot-payload.py'),
            (BACKEND/'device_payload.py', 'device-payload.py'), (BACKEND/'model_compat.py', 'model-compat.py'),
        ]:
            shutil.copyfile(source, self.root/'desktop'/target)
        for name in ('mu300-vendor-from-device.sh', 'u30pro-map.tsv'):
            (self.root/'payload'/name).write_text('fixture')

    def build_fixture(self, top, profile):
        dest = self.root/'desktop'
        assets = dest/'files/boot'
        assets.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(top/'desktop/boot_image.py', dest/'boot_image.py')
        shutil.copyfile(TOP/'boot/build-boot-image.py', assets/'build-boot-image.py')
        init = top/'boot/init' if profile == 'mu300' else top/'devices/u30pro/init'
        shutil.copyfile(init, assets/'original-init')
        for name in ('storage.sh','storage-lib.sh','internal-ext4.sh','part-prepare.sh','part-progress.sh',
                     'install-part.sh','ext4-geometry.sh','mu300-gpt'):
            (assets/name).write_text('fixture')
        (assets/'repair').mkdir(exist_ok=True)
        (assets/'repair/manifest.json').write_text(json.dumps({'sha256': {}}))
        paths = {name: 'payload/'+name for name in ('mu300-vendor-from-device.sh','u30pro-map.tsv','boot-components.bin')}
        for name in ('android-bootchain.sh','bootchain.sh','configure.sh'):
            (dest/name).write_text('fixture')
        shutil.copyfile(TOP/'tools/android-install.sh',self.root/'payload/android-install.sh')
        (self.root/'payload/payload.sha256').write_text('0'*64+'  boot-components.bin\n')
        paths.update({name: 'payload/'+name for name in ('android-install.sh','payload.sha256')})
        manifest = {'format': 3, 'kernel': '6.18' if profile == 'mu300' else '6.12',
                    'product': profile, 'boot_payload': {'format': 1, 'path': 'payload/boot-components.bin'},
                    'magisk_layout': paths, 'magisk': {'payload/boot-components.bin': hashlib.sha256(self.components).hexdigest()},
                    'desktop':{}}
        if profile != 'mu300':
            manifest['platform'] = 'u30pro'
            # Simulate native validation with a stub. The independent Pro boot
            # adapter suite covers the real DTB and boot container codecs.
            (dest/'native_u30pro.py').write_text('def flash(a,*args,**kw):\n    assert kw == {"dry_run":True}\n    a.events.append("native-validation")\n')
            (assets/'native-u30pro').touch()
        elif (assets/'native-u30pro').exists():
            (assets/'native-u30pro').unlink()
        (dest/'manifest.json').write_text(json.dumps(manifest))
        return manifest

    def run_reinstall(self, profile, broken=False, tf=False):
        top = TOP if profile == 'mu300' else PRO
        manifest = self.build_fixture(top, profile)
        installer = runpy.run_path(str(top/'desktop/installer.py'))['install']
        args = SimpleNamespace(boot_openwrt=False, resume=False, tf=tf, reinstall_part=True, data=False,
                               backup_dir=str(self.root), apn='', grow_fs=True)
        target = Android(args, profile, broken)
        with patch.dict(installer.__globals__, {'Android': lambda args: target,
                 'confirm': lambda _: target.events.append('confirm'),
                 'settings': lambda *_: 'fixture'}):
            if broken:
                with self.assertRaisesRegex(ValueError, 'incomplete|AIC8800'):
                    installer(args, self.root, manifest)
            else:
                self.assertEqual(installer(args, self.root, manifest).state, 'success')
        return target

    def test_reinstall_binds_stock_and_vendor_before_writing(self):
        for profile in PROFILES:
            with self.subTest(profile=profile):
                target = self.run_reinstall(profile)
                self.assertLess(target.events.index('stock-boot'), target.events.index('vendor-preflight'))
                self.assertLess(target.events.index('vendor-preflight'), target.events.index('upload'))
                if profile != 'mu300':
                    self.assertLess(target.events.index('native-validation'), target.events.index('upload'))
                self.assertEqual(target.events[-1], 'flash')
                result = CODEC['metadata'](target.final, 'mu300', lambda name: name.startswith('android/'))
                if profile == 'mu300':
                    self.assertEqual(result['android/dev/__properties__/property_info'][0], b'private')
                else:
                    self.assertFalse(result)
                self.assertEqual(target.control[:2], b'_b')

    def test_missing_vendor_files_stop_before_partition_or_boot(self):
        for profile in PROFILES:
            with self.subTest(profile=profile):
                target = self.run_reinstall(profile, broken=True)
                self.assertNotIn('flash', target.events)
                self.assertNotIn('upload', target.events)
                self.assertNotIn('confirm', target.events)

    def test_tf_preflight_failure_never_formats_or_rebinds_boot(self):
        for profile in PROFILES:
            with self.subTest(profile=profile):
                target = self.run_reinstall(profile, broken=True, tf=True)
                self.assertNotIn('confirm', target.events)
                self.assertNotIn('upload', target.events)
                self.assertNotIn('flash', target.events)

    def test_tf_worker_receives_private_boot_and_matching_checksum(self):
        for profile in PROFILES:
            with self.subTest(profile=profile):
                target = self.run_reinstall(profile, tf=True)
                worker = next(i for i, event in enumerate(target.events) if 'tf-install-worker.sh' in event)
                self.assertLess(target.events.index('vendor-preflight'), worker)
                private = target.uploads['boot-linux.img']
                want = hashlib.sha256(private).hexdigest()
                self.assertEqual(target.uploads['payload.sha256'], want+'  boot-linux.img\n')
                if profile != 'mu300':
                    self.assertLess(target.events.index('native-validation'),worker)
                    self.assertEqual(target.events[-1], 'flash')

    def test_cached_vendor_staging_is_verified_before_target_copy(self):
        stage = self.root/'private'
        stage.mkdir()
        data = stage/'fixture.bin'
        data.write_bytes(b'verified')
        checks = Path(str(stage)+'.sha256')
        checks.write_text(hashlib.sha256(data.read_bytes()).hexdigest()+'  ./fixture.bin\n')
        env = {**os.environ, 'MU300_VENDOR_STAGE': str(stage),
               'MU300_VENDOR_SHA': hashlib.sha256(checks.read_bytes()).hexdigest()}
        for top, platform in ((TOP,'mu300'), (PRO,'u30pro')):
            dest = self.root/platform
            command = ['sh', str(TOP/'tools/mu300-vendor-from-device.sh'), str(dest), 'openwrt']
            result = subprocess.run(command, env={**env, 'MU300_PLATFORM':platform},
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((dest/'fixture.bin').read_bytes(), b'verified')
        data.write_bytes(b'corrupt')
        failed = self.root/'failed'
        result = subprocess.run(['sh', str(TOP/'tools/mu300-vendor-from-device.sh'), str(failed),
                                 'openwrt'], env=env, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(failed.exists())

    def test_private_vendor_stage_keeps_rootfs_directory_modes(self):
        # R0.1 on a U30 Air: the 0700 stage gave its mode to the installed /, /lib and /opt, so
        # ubusd (user ubus) could not load the C library and procd never left its ubus state.
        target = self.run_reinstall('mu300')
        stage = self.root/'stage'
        stage.mkdir(mode=0o700)
        (stage/'mu300-vendor-from-device.sh').write_text(
            'mkdir -p "$1/lib/firmware" "$1/opt/mu300/android/linkerconfig"\n'
            'printf wcn > "$1/lib/firmware/wcnmodem.bin"\n'
            ': > "$1/opt/mu300/android/linkerconfig/ld.config.txt"\n'
            'printf %s "$TMPDIR" > "$1/../tmpdir"\n')
        result = subprocess.run(['sh', '-c', target.preflight.replace(Android.p, str(stage))],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(stat.S_IMODE((stage/'vendor').stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((stage/'vendor/lib').stat().st_mode), 0o755)
        self.assertEqual(stat.S_IMODE((stage/'vendor/opt/mu300/android/linkerconfig/ld.config.txt').stat().st_mode),
                         0o644)
        # the subset tar is written in a private directory, which is gone afterwards
        self.assertEqual((stage/'tmpdir').read_text(), str(stage/'vendor-tmp'))
        self.assertFalse((stage/'vendor-tmp').exists())
        env = {**os.environ, 'MU300_VENDOR_STAGE': str(stage/'vendor'),
               'MU300_VENDOR_SHA': hashlib.sha256((stage/'vendor.sha256').read_bytes()).hexdigest()}
        for top, platform in ((TOP, 'mu300'), (PRO, 'u30pro')):
            with self.subTest(platform=platform):
                rootfs = self.root/('rootfs-'+platform)
                (rootfs/'lib/firmware').mkdir(parents=True)
                (rootfs/'opt').mkdir()
                for path in (rootfs, rootfs/'lib', rootfs/'lib/firmware', rootfs/'opt'):
                    path.chmod(0o755)
                result = subprocess.run(['sh', str(TOP/'tools/mu300-vendor-from-device.sh'), str(rootfs), 'openwrt'],
                                        env={**env, 'MU300_PLATFORM': platform}, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual((rootfs/'lib/firmware/wcnmodem.bin').read_bytes(), b'wcn')
                for path in (rootfs, rootfs/'lib', rootfs/'lib/firmware', rootfs/'opt', rootfs/'opt/mu300',
                             rootfs/'opt/mu300/android'):
                    self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o755, path)
        # A staged directory others cannot search is refused before the rootfs is touched.
        (stage/'vendor/lib').chmod(0o700)
        rootfs = self.root/'rootfs-refused'
        result = subprocess.run(['sh', str(TOP/'tools/mu300-vendor-from-device.sh'), str(rootfs), 'openwrt'],
                                env=env, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('staged vendor directory is not searchable: lib', result.stderr)
        self.assertFalse(rootfs.exists())

    def test_release_audit_rejects_early_boot_android_or_board_blobs(self):
        audit = runpy.run_path(str(BACKEND/'boot_payload.py'))['audit_public_rootfs']
        for name in ('opt/mu300/android/vendor/bin/modem_control',
                     'lib/firmware/wcnmodem.bin',
                     'opt/mu300/vendor/u30pro/modem/modem_cp_info.xml'):
            output = io.BytesIO()
            with tarfile.open(fileobj=output, mode='w:gz') as archive:
                member = tarfile.TarInfo(name)
                member.size = 7
                archive.addfile(member, io.BytesIO(b'private'))
            output.seek(0)
            with self.assertRaisesRegex(ValueError, 'vendor data'):
                audit(output)

    def test_verified_reinstall_resume_never_replays_root_write(self):
        profile = 'mu300'
        manifest = self.build_fixture(TOP, profile)
        installer = runpy.run_path(str(TOP/'desktop/installer.py'))['install']
        args = SimpleNamespace(boot_openwrt=False, resume=False, tf=False, reinstall_part=True, data=False,
                               backup_dir=str(self.root), apn='', grow_fs=True)
        target = Android(args, profile)
        identity = {'stock_sha256': hashlib.sha256(STOCK).hexdigest(),
                    'build': 'fixture/build/1', 'profile': profile}
        record = {'effects': {'root-part-write': {'state': 'done'}}, 'generic_device': identity}
        gui = SimpleNamespace(validate_plan=lambda *args, **kwargs:None,
                              ctx=SimpleNamespace(record=record,store=SimpleNamespace(save=lambda _:None)))
        with patch.dict(installer.__globals__, {'Android': lambda args: target, 'GUI':gui,
                                                'confirm': lambda _:None}):
            self.assertEqual(installer(args, self.root, manifest).state, 'success')
        self.assertTrue(target.events[-1] == 'flash')
        self.assertFalse(any('android-image.sh' in event or 'android-write-part.sh' in event for event in target.events))

    def test_invalid_payload_and_mismatched_resume_identity_stop(self):
        for malformed in (self.components[:-1], b'ANDROID!'+self.components[8:]):
            with self.assertRaisesRegex(ValueError, 'header'):
                CODEC['generic_parts'](malformed)
        with self.assertRaisesRegex(ValueError, 'changed'):
            SOURCE['verify_identity']({'stock_sha256': 'a'}, {'stock_sha256': 'b'})

    def test_resume_checks_existing_storage_and_slot_binding(self):
        valid = {'CID':'storage', 'NODE':'mmcblk0p30', 'START':32, 'SIZE':16}
        record = {'target':16, 'need':8, 'serial':'unit-a', 'android_slot':'a',
                  'storage':valid,'token':'a'*32}
        proof = ('MU300-PART-PREPARED-V2 '+record['token']).encode()
        validate = runpy.run_path(str(TOP/'desktop/installer.py'))['validate_resume']
        validate(valid,record,'a','unit-a',(48,8),proof)
        for actual, slot, serial in [(valid,'a','unit-b'), (valid,'b','unit-a'),
                                      ({**valid, 'CID':'other'},'a','unit-a')]:
            with self.assertRaisesRegex(ValueError, 'device/slot'):
                validate(actual,record,slot,serial,(48,8),proof)
