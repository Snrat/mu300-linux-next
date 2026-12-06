"""The device-side vendor staging script and the release audit of a public root filesystem.

Both were tested in test_generic_device_payload.py through the host Python installer, which G5 retired (the
Go engine stages the vendor files now, internal/service/device_vendor.go). What they test stays: the script
tools/mu300-vendor-from-device.sh copies a staged vendor tree into the root it installs, and
installer/backend/boot_payload.py's audit refuses a release that carries a device's private files.
"""
import hashlib
import io
import os
from pathlib import Path
import runpy
import stat
import subprocess
import tarfile
import tempfile
import unittest

TOP = Path(__file__).resolve().parents[1]
PRO = TOP / 'platforms/ums9632'


class VendorStage(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def stage(self):
        """A staged vendor tree as the installer leaves it on the device: the tree in a private (0700) folder,
        its own directories searchable, and its checksum list beside it."""
        stage = self.root / 'stage'
        stage.mkdir(mode=0o700)
        vendor = stage / 'vendor'
        (vendor / 'lib/firmware').mkdir(parents=True)
        (vendor / 'opt/mu300/android/linkerconfig').mkdir(parents=True)
        (vendor / 'lib/firmware/wcnmodem.bin').write_bytes(b'wcn')
        (vendor / 'opt/mu300/android/linkerconfig/ld.config.txt').write_bytes(b'')
        vendor.chmod(0o700)
        for path in vendor.rglob('*'):
            path.chmod(0o755 if path.is_dir() else 0o644)
        lines = [f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(vendor).as_posix()}\n'
                 for p in sorted(vendor.rglob('*')) if p.is_file()]
        (stage / 'vendor.sha256').write_text(''.join(lines))
        return stage

    @unittest.skipUnless(os.name == 'posix', 'the device script runs in a POSIX shell')
    def test_private_vendor_stage_keeps_rootfs_directory_modes(self):
        # R0.1 on a U30 Air: the 0700 stage gave its mode to the installed /, /lib and /opt, so
        # ubusd (user ubus) could not load the C library and procd never left its ubus state.
        stage = self.stage()
        env = {**os.environ, 'MU300_VENDOR_STAGE': str(stage / 'vendor'),
               'MU300_VENDOR_SHA': hashlib.sha256((stage / 'vendor.sha256').read_bytes()).hexdigest()}
        for top, platform in ((TOP, 'mu300'), (PRO, 'u30pro')):
            with self.subTest(platform=platform):
                rootfs = self.root / ('rootfs-' + platform)
                (rootfs / 'lib/firmware').mkdir(parents=True)
                (rootfs / 'opt').mkdir()
                for path in (rootfs, rootfs / 'lib', rootfs / 'lib/firmware', rootfs / 'opt'):
                    path.chmod(0o755)
                result = subprocess.run(['sh', str(TOP / 'tools/mu300-vendor-from-device.sh'), str(rootfs), 'openwrt'],
                                        env={**env, 'MU300_PLATFORM': platform}, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual((rootfs / 'lib/firmware/wcnmodem.bin').read_bytes(), b'wcn')
                for path in (rootfs, rootfs / 'lib', rootfs / 'lib/firmware', rootfs / 'opt', rootfs / 'opt/mu300',
                             rootfs / 'opt/mu300/android'):
                    self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o755, path)
        # A staged directory others cannot search is refused before the rootfs is touched.
        (stage / 'vendor/lib').chmod(0o700)
        rootfs = self.root / 'rootfs-refused'
        result = subprocess.run(['sh', str(TOP / 'tools/mu300-vendor-from-device.sh'), str(rootfs), 'openwrt'],
                                env=env, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('staged vendor directory is not searchable: lib', result.stderr)
        self.assertFalse(rootfs.exists())


class ReleaseAudit(unittest.TestCase):
    def test_release_audit_rejects_early_boot_android_or_board_blobs(self):
        audit = runpy.run_path(str(TOP / 'installer/backend/boot_payload.py'))['audit_public_rootfs']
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


if __name__ == '__main__':
    unittest.main()
