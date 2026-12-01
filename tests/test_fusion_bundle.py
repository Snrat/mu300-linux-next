"""Exercise the universal install envelope with synthetic model archives."""
import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = runpy.run_path(str(ROOT / 'tools/fusion-bundle.py'))
INSTALL = BUNDLE['API']
MATCH = runpy.run_path(str(ROOT / 'installer/backend/model_compat.py'))['mu300_android']
VERSION = 'fusion-0.1.0-fixture'
COMMIT = 'a' * 40


def identity(model, board, platform):
    return dict(zip(INSTALL['PROPERTIES'], (model, board, platform)))


class SharedSelection(unittest.TestCase):
    def test_identifies_models_and_refuses_platform_mismatch(self):
        for props, expected in [
            (identity('MU5352', 'MU5352', 'ums9620'), 'mu300'),
            (identity('ZTE U30 Air', 'U30Air', 'ums9620'), 'mu300'),
            (identity('F50', 'F50', 'ums9620'), 'mu300'),
            (identity('MU3351', 'V50', 'ums9620'), 'mu300'),
            (identity('MU5358D', 'MU5358', 'ums9632'), 'u30pro'),
            (identity('F50 Pro', 'MU3356', 'ums9632'), 'f50pro'),
        ]:
            self.assertEqual(INSTALL['variant'](props, MATCH), expected)
        for props in [identity('MU5352', 'MU5352', 'ums9632'),
                      identity('F50 Pro', 'MU3356', 'ums9620'),
                      identity('MU5358', 'MU3356', 'ums9632'),
                      identity('M3', 'M3', 'ums9620'), identity('Unknown', 'Unknown', 'ums9620')]:
            with self.assertRaises(ValueError):
                INSTALL['variant'](props, MATCH)


class UniversalBundle(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='test-fusion-bundle-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def fixture(self, profile, commit=COMMIT, extra=None, label=None, *, windows=False, portable=False):
        path = self.root / f'{label or profile}.zip'
        names = BUNDLE['ADB_FILES'] + BUNDLE['NATIVE_FILES']
        if windows:
            names = INSTALL['HOST_ADB']['win32'] + ('OpenWrt-Installer.exe', 'tools/backend/openwrt-backend.exe')
        if portable:
            names = ()
        adb = {name: f'ADB {name}'.encode() for name in names}
        meta = {'desktop': {name: hashlib.sha256(data).hexdigest() for name, data in adb.items()}}
        if profile != 'mu300':
            meta.update(platform='u30pro', product=profile)
        release = {'source_commit': commit, 'source_dirty': False, 'profile': profile,
                   'private_version': VERSION + '-r20261128.fixture',
                   'image_version': f'{profile}-{VERSION}-r20261128.fixture',
                   'kernel_release': '6.18.54' if profile == 'mu300' else '6.18.54-u30pro-p1'}
        with ZipFile(path, 'w') as archive:
            archive.writestr('desktop/manifest.json', json.dumps(meta))
            archive.writestr('desktop/release.json', json.dumps(release))
            archive.writestr('payload.txt', profile)
            if portable:
                archive.writestr('OpenWrt-Installer.py', 'print("portable installer fixture")\n')
                archive.writestr('desktop/installer.py', '')
            for name, data in adb.items():
                archive.writestr(name, data)
            if extra:
                archive.writestr(extra, 'bad')
        return path

    def build(self):
        inputs = {target: self.fixture(target) for target in BUNDLE['TARGETS']}
        checked = []
        archive = BUNDLE['assemble'](inputs, self.root / 'Universal.zip', VERSION,
                                     lambda target, path: checked.append((target, path)))
        self.assertEqual(dict(checked), inputs)
        directory = self.root / 'bundle'
        with ZipFile(archive) as zip_file:
            zip_file.extractall(directory)
        return archive, directory

    def test_one_archive_prepares_only_the_profile_detected_by_adb(self):
        path, directory = self.build()
        self.assertTrue(path.with_name(path.name + '.sha256').is_file())
        adb = self.root / 'fake-adb'
        adb.write_text("""#!/bin/sh
case "$*" in
  devices) printf 'List of devices attached\nfixture\tdevice\n';;
  '-s fixture shell getprop ro.product.model') echo 'F50 Pro';;
  '-s fixture shell getprop ro.product.device') echo MU3356;;
  '-s fixture shell getprop ro.board.platform') echo ums9632;;
  *) exit 5;;
esac
""")
        adb.chmod(0o755)
        result = subprocess.run([sys.executable, str(directory / 'Fusion-Install.py'),
                                 '--adb', str(adb), '--extract-only'],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        selected = directory / 'Fusion-f50pro-installer'
        self.assertEqual((selected / 'payload.txt').read_text(), 'f50pro')
        self.assertFalse((directory / 'Fusion-u30pro-installer').exists())
        self.assertFalse((directory / 'Fusion-mu300-installer').exists())
        (directory / 'payloads/u30pro.zip').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'integrity'):
            INSTALL['find_payload'](directory, 'u30pro')

    def test_android_import_retains_the_raw_bundle_for_device_selection(self):
        path, _ = self.build()
        directory = self.root / 'android'
        imports = directory / 'imports'
        transfer = imports / 'picked-document'
        transfer.mkdir(parents=True)
        downloaded = transfer / path.name
        downloaded.write_bytes(path.read_bytes())
        installer = ROOT / 'installer'
        paths = [str(installer), str(installer/'mobile/python'), *sys.path]
        with patch.object(sys, 'path', paths):
            from android_host.runtime import Runtime
            runtime = Runtime.__new__(Runtime)
            runtime.directory = directory
            retained = Path(runtime.import_package(downloaded))
        self.assertEqual(retained.parent, imports / INSTALL['digest'](path))
        self.assertEqual(retained.read_bytes(), path.read_bytes())
        self.assertFalse(transfer.exists())
        self.assertFalse((directory / 'packages').exists())

    def test_windows_bundle_omits_native_mac_and_android_from_every_layer(self):
        inputs = {target: self.fixture(target, windows=True) for target in BUNDLE['TARGETS']}
        output = self.root/'windows.zip'
        BUNDLE['assemble'](inputs, output, VERSION, lambda *_: None, windows_only=True)
        with ZipFile(output) as archive:
            catalog = json.loads(archive.read('fusion-bundle.json'))
            self.assertEqual(catalog['installer_set'], 'windows')
            self.assertEqual(set(catalog['adb']), set(INSTALL['HOST_ADB']['win32']))
            self.assertIn('OpenWrt-Installer.exe', archive.namelist())
            for name in ('OpenWrt-Tools.apk', 'OpenWrt-Installer-macOS.command'):
                self.assertNotIn(name, archive.namelist())
                self.assertNotIn(name.encode(), archive.read('START-HERE.md'))
        inputs['f50pro'] = self.fixture('f50pro', label='mixed-edition')
        with self.assertRaisesRegex(ValueError, 'excluded native installer'):
            BUNDLE['assemble'](inputs, self.root/'invalid.zip', VERSION, lambda *_: None, windows_only=True)

    def test_portable_bundle_uses_python_and_host_adb_on_each_desktop_os(self):
        inputs = {target: self.fixture(target, portable=True) for target in BUNDLE['TARGETS']}
        output = self.root/'portable.zip'
        BUNDLE['assemble'](inputs, output, VERSION, lambda *_: None, portable=True)
        with ZipFile(output) as archive:
            catalog = json.loads(archive.read('fusion-bundle.json'))
            self.assertEqual(catalog['installer_set'], 'portable')
            self.assertEqual(catalog['adb'], {})
            self.assertEqual(set(catalog['payloads']), set(inputs))
            self.assertNotIn('OpenWrt-Installer.exe', archive.namelist())
            self.assertNotIn('OpenWrt-Tools.apk', archive.namelist())
            self.assertIn('Start-Fusion.cmd', archive.namelist())
            launcher = archive.read('Start-Fusion.cmd')
            # The py launcher is optional on Windows: fall back to python, both checked for 3.11+.
            self.assertLess(launcher.index(b'py -3 -c'), launcher.index(b'python -c'))
            self.assertEqual(launcher.count(b'sys.version_info < (3, 11)'), 2)
            self.assertIn(b'exit /b 1', launcher)
            self.assertTrue(launcher.isascii())
            self.assertNotIn(b'\n', launcher.replace(b'\r\n', b''))
        selected = INSTALL['prepare'](inputs['f50pro'], self.root/'selected')
        for platform in ('win32', 'darwin', 'linux'):
            with self.subTest(platform=platform), patch.object(sys, 'platform', platform), \
                    patch('shutil.which', return_value='/fixture/adb') as which, \
                    patch('subprocess.run') as run:
                adb = INSTALL['adb_program'](None, portable=True)
                which.assert_called_once_with('adb')
                run.return_value.returncode = 17
                self.assertEqual(INSTALL['launch'](selected, adb, 'fixture', portable=True), 17)
                args, kwargs = run.call_args
                self.assertEqual(args[0], [sys.executable, str(selected/'OpenWrt-Installer.py'),
                                           '--adb', '/fixture/adb', '--serial', 'fixture'])
                self.assertEqual(kwargs['env']['ANDROID_SERIAL'], 'fixture')
        inputs['f50pro'] = self.fixture('f50pro', label='incomplete')
        with self.assertRaisesRegex(ValueError, 'Python installer entry missing'):
            BUNDLE['assemble'](inputs, self.root/'incomplete.zip', VERSION, lambda *_: None, portable=True)
        inputs['f50pro'] = self.fixture('f50pro', label='mixed', portable=True, extra='OpenWrt-Installer.exe')
        with self.assertRaisesRegex(ValueError, 'contains a native installer'):
            BUNDLE['assemble'](inputs, self.root/'mixed.zip', VERSION, lambda *_: None, portable=True)

    def test_rejects_mixed_builds_swapped_products_and_traversal(self):
        outputs = self.root / 'release.zip'
        inputs = {target: self.fixture(target) for target in BUNDLE['TARGETS']}
        cases = [
            (inputs['f50pro'], 'Wrong profile'),
            (self.fixture('u30pro', commit='b' * 40, label='mixed'), 'Wrong profile'),
            (self.fixture('u30pro', extra='../escaped', label='traversal'), 'Unsafe'),
            (self.fixture('u30pro', extra='dir/NUL.txt', label='reserved'), 'Unsafe'),
        ]
        for path, error in cases:
            with self.subTest(path=path.name):
                with self.assertRaisesRegex(ValueError, error):
                    BUNDLE['assemble']({**inputs, 'u30pro': path}, outputs, VERSION, lambda *_: None)
                self.assertFalse(outputs.exists())
        with self.assertRaisesRegex(ValueError, 'Unsafe'):
            INSTALL['prepare'](cases[2][0], self.root / 'unsafe-dir')
        self.assertFalse((self.root / 'unsafe-dir').exists())
        self.assertFalse((self.root / 'escaped').exists())
