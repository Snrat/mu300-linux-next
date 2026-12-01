"""Native GUI coordinator tests with a device-free ADB transport."""
import hashlib
from io import BytesIO, StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.boot_payload import COMPONENTS_PATH, GENERIC, boot_member
from backend.service import Service
from backend.state import Store

REVISION = '3'*40
PROPERTIES = {
    'air': ('MU5352', 'MU5352', 'ums9620'),
    'pro': ('MU5358D', 'MU5358', 'ums9632'),
    'f50': ('MU3356', 'F50 Pro', 'ums9632'),
}


def checksum(data):
    return hashlib.sha256(data).hexdigest()


def native(profile, extra=None):
    rows = {name: name.encode() for name in (
        'payload/mu300-openwrt.tar.gz', 'payload/busybox',
        'payload/rootfs-critical.sha256', 'payload/rootfs.requirements', COMPONENTS_PATH)}
    checks = {name: checksum(data) for name, data in rows.items()}
    release = json.dumps({'profile': profile, 'source_commit': REVISION,
                          'image_version': profile+'-mock'}).encode()
    rows.update({'OpenWrt-Installer.py': b'# test entry', 'desktop/release.json': release})
    manifest = {'format': 3, 'kernel': '6.18' if profile == 'mu300' else '6.12', 'magisk': checks,
                'magisk_layout': {Path(name).name: name for name in checks}, 'boot_payload': GENERIC}
    if profile != 'mu300':
        manifest.update(platform='u30pro', product=profile)
        rows.update({'desktop/native_u30pro.py': b'test', 'desktop/boot-runtime.py': b'test'})
    for name in ('desktop/boot-payload.py','desktop/model-compat.py',
                 'desktop/device-payload.py','desktop/boot-runtime.py'):
        rows[name] = b'test'
    manifest['desktop'] = {name: checksum(data) for name, data in rows.items() if name not in checks}
    output = BytesIO()
    with zipfile.ZipFile(output, 'w') as z:
        for name, data in rows.items():
            z.writestr(name, data)
        z.writestr('desktop/manifest.json', json.dumps(manifest))
        if extra:
            z.writestr(extra, 'unsafe')
    return output.getvalue()


class Adb:
    def __init__(self, directory, serial=None):
        self.serial = serial

    def devices(self):
        return [{'serial': serial, 'state': 'device'} for serial in PROPERTIES]

    def properties(self):
        return dict(zip(('ro.product.model', 'ro.product.device', 'ro.board.platform'), PROPERTIES[self.serial]))


class NativeFusion(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.directory = Path(work.name)
        self.service = Service(self.directory, Store(self.directory/'state'), StringIO())

    def bundle(self, selected_override=None, corrupt=False):
        """A format 2 bundle (fusion_components.py): every file stored once, one root filesystem part each."""
        path = self.directory/'fusion.zip'
        files = {name: native(name) for name in ('mu300', 'u30pro', 'f50pro')}
        if selected_override:
            files['f50pro'] = selected_override
        stored, payloads = {}, {}
        for name, data in files.items():
            listed, rootfs = [], None
            with zipfile.ZipFile(BytesIO(data)) as release:
                for row in release.infolist():
                    content = release.read(row)
                    if row.filename == 'payload/mu300-openwrt.tar.gz':
                        rootfs = content
                        continue
                    stored[checksum(content)] = content
                    listed.append({'path': row.filename, 'sha256': checksum(content), 'mode': 0o644})
            stored[checksum(rootfs)] = rootfs
            payloads[name] = {'kernel_release': '6.18.54', 'image_version': name+'-mock', 'files': listed,
                              'rootfs': {'sha256': checksum(rootfs), 'bytes': len(rootfs), 'parts': [checksum(rootfs)]}}
        catalog = {'format': 2, 'version': 'fusion-test', 'source_commit': REVISION, 'installer_set': 'portable',
                   'adb': {}, 'components': {key: {'bytes': len(data)} for key, data in stored.items()},
                   'payloads': payloads}
        broken = payloads['f50pro']['rootfs']['parts'][0] if corrupt else None
        with zipfile.ZipFile(path, 'w') as bundle:
            bundle.writestr('fusion-bundle.json', json.dumps(catalog))
            for key, data in stored.items():
                bundle.writestr('components/'+key, b'wrong'.ljust(len(data), b'!') if key == broken else data)
        return path

    def request(self, command, **params):
        # These synthetic bundles are unsigned; the package command must allow that explicitly.
        if command == 'package':
            params.setdefault('allow_unsigned', True)
        with patch('backend.service.Adb', Adb):
            return self.service.dispatch({'protocol': 1, 'command': command, 'params': params})

    def test_one_native_entry_resolves_all_three_products_and_binds_serial(self):
        archive = self.bundle()
        with self.assertRaisesRegex(ValueError, 'authorized'):
            self.request('package', path=str(archive))
        for serial, profile in [('air', 'mu300-family'), ('pro', 'u30pro'), ('f50', 'f50pro')]:
            result = self.request('package', path=str(archive), serial=serial)
            self.assertEqual((result['profile'], result['selection_serial']), (profile, serial))
            self.assertEqual(result['boot_payload'], GENERIC)
            with self.assertRaisesRegex(ValueError, 'again'):
                self.request('probe', serial='wrong')
        self.assertEqual(len(list((self.directory/'state/fusion-packages').iterdir())), 3)

    def test_corrupt_wrong_product_and_unsafe_member_are_rejected(self):
        cases = [
            ({"corrupt": True}, "checksum"),
            ({'selected_override': native('u30pro')}, 'another product'),
            ({'selected_override': native('f50pro', '../bad')}, 'Unsafe'),
        ]
        for opts, message in cases:
            with self.subTest(opts=list(opts)):
                with self.assertRaisesRegex(ValueError, message):
                    self.request('package', path=str(self.bundle(**opts)), serial='f50')
        self.assertFalse(list((self.directory/'state/fusion-packages').iterdir()))

    def test_unsigned_bundle_needs_explicit_permission(self):
        with self.assertRaisesRegex(ValueError, 'not signed'):
            self.request('package', path=str(self.bundle()), serial='f50', allow_unsigned=False)
        cache = self.directory/'state/fusion-packages'
        self.assertFalse(cache.exists() and list(cache.iterdir()))
        self.assertIsNone(self.request('package', path=str(self.bundle()), serial='f50')['signer'])

    def test_generic_descriptor_rejects_legacy_boot_alias(self):
        legacy = {'format': 2, 'magisk_layout': {'boot-linux.img': 'payload/boot-linux.img'}}
        self.assertEqual(boot_member(legacy), 'payload/boot-linux.img')
        with self.assertRaisesRegex(ValueError, 'format'):
            boot_member({**legacy, 'boot_payload': GENERIC})
