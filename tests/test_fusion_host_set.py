"""The host programs of a Fusion bundle (tools/fusion-host-set.py), with stand-ins for Go, CI and platform-tools."""
import hashlib
import io
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
HOST = runpy.run_path(str(ROOT / 'tools/fusion-host-set.py'))
TREE = 'e' * 40
COMMIT = 'c' * 40


def sha(data):
    return hashlib.sha256(data).hexdigest()


def platform_tools(names):
    data = io.BytesIO()
    with ZipFile(data, 'w') as z:
        for name in names:
            z.writestr('platform-tools/' + name, f'{name} bytes'.encode())
        z.writestr('platform-tools/fastboot', b'not taken')
    return data.getvalue()


class HostSet(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix='fusion-host-test-'))
        self.addCleanup(lambda: __import__('shutil').rmtree(self.temp, ignore_errors=True))
        # a checkout with the three pins, and the archives they pin
        self.root = self.temp / 'checkout'
        (self.root / 'installer/engine').mkdir(parents=True)
        self.downloads = self.temp / 'downloads'
        self.downloads.mkdir()
        archives = {'windows': ('win', ['adb.exe', 'AdbWinApi.dll', 'AdbWinUsbApi.dll', 'NOTICE.txt']),
                    'macos': ('darwin', ['adb', 'NOTICE.txt']), 'linux': ('linux', ['adb', 'NOTICE.txt'])}
        for platform, (os_name, names) in archives.items():
            data = platform_tools(names)
            name = f'platform-tools_r37.0.1-{os_name}.zip'
            (self.downloads / name).write_bytes(data)
            pin = {'version': '37.0.1', 'url': 'https://dl.google.com/android/repository/' + name, 'sha256': sha(data)}
            (self.root / HOST['PINS'][platform]).write_text(json.dumps(pin), encoding='utf-8')
        self.ci = self.temp / 'ci'
        for platform, artifact in HOST['CI'].items():
            self.artifact(platform, artifact)
        self.compiled = []

    def artifact(self, platform, artifact, tree=TREE, ldflags='-s -w'):
        folder = self.ci / artifact
        folder.mkdir(parents=True, exist_ok=True)
        sums = []
        for name in HOST['PROGRAMS'][platform]:
            data = f'{name} program'.encode()
            (folder / name).write_bytes(data)
            sums.append(f'{sha(data)}  {name}\n')
        (folder / 'SHA256SUMS').write_text(''.join(sums), encoding='ascii')
        source = {'commit': COMMIT, 'engine_tree': tree, 'go': 'go1.25.0', 'ldflags': ldflags}
        if ldflags is None:
            del source['ldflags']
        (folder / 'source.json').write_text(json.dumps(source))

    def compile(self, engine, output, goos, package, gui=False):
        self.assertEqual((goos, engine), ('windows', self.root / 'installer/engine'))
        self.compiled.append((package, gui))
        output.write_bytes(f'{package} for windows'.encode())

    def build(self, **changes):
        options = dict(root=self.root, identity=(TREE, COMMIT), compile=self.compile)
        options.update(changes)
        return HOST['build'](self.temp / 'work', self.ci, self.downloads, **options)

    def test_build_and_check(self):
        target = self.build()
        self.assertEqual(target, self.temp / 'work/artifacts/fusion-host' / TREE[:7])
        self.assertEqual(self.compiled, [('./cmd/fusion-installer', True), ('./cmd/fusion-install', False)])
        record = HOST['check'](target, TREE, HOST['pins'](self.root))
        self.assertEqual(sorted(record['files']), sorted(HOST['files']()))
        self.assertEqual((record['engine_commit'], record['ldflags']), (COMMIT, '-s -w'))
        self.assertEqual(set(record['ci']), {'macos', 'linux'})
        self.assertEqual((target / 'tools/linux/adb').read_bytes(), b'adb bytes')
        self.assertEqual((target / 'tools/ADB-NOTICE.txt').read_bytes(), b'NOTICE.txt bytes')
        self.assertEqual((target / 'Fusion-Installer-macos').read_bytes(), b'Fusion-Installer-macos program')
        self.assertFalse((target / 'tools/fastboot').exists())
        for name in HOST['EXECUTABLE']:
            self.assertTrue((target / name).stat().st_mode & 0o100 or __import__('os').name == 'nt', name)
        with self.assertRaisesRegex(ValueError, 'not replaced'):
            self.build()

    def test_check_refuses(self):
        target = self.build()
        pins = HOST['pins'](self.root)
        with self.assertRaisesRegex(ValueError, 'built from installer/engine'):
            HOST['check'](target, 'f' * 40, pins)
        with self.assertRaisesRegex(ValueError, 'other platform-tools'):
            HOST['check'](target, TREE, dict(pins, linux=dict(pins['linux'], version='38')))
        (target / 'extra.txt').write_text('x')
        with self.assertRaisesRegex(ValueError, 'extra.txt'):
            HOST['check'](target, TREE, pins)
        (target / 'extra.txt').unlink()
        (target / 'fusion-install.exe').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'fusion-install.exe in the host set differs'):
            HOST['check'](target, TREE, pins)
        (target / 'fusion-install.exe').unlink()
        with self.assertRaisesRegex(ValueError, 'missing'):
            HOST['check'](target, TREE, pins)
        with self.assertRaisesRegex(ValueError, 'No host set'):
            HOST['check'](self.temp, TREE, pins)

    def test_ci_artifacts_must_match_the_tree_and_their_sums(self):
        self.artifact('linux', 'fusion-installer-linux', tree='f' * 40)
        with self.assertRaisesRegex(ValueError, 'fusion-installer-linux was built from installer/engine f'):
            self.build()
        self.artifact('linux', 'fusion-installer-linux')
        (self.ci / 'fusion-installer-macos/fusion-install-macos').write_bytes(b'other')
        with self.assertRaisesRegex(ValueError, 'differs from its SHA256SUMS'):
            self.build()
        self.artifact('macos', 'fusion-installer-macos')
        (self.ci / 'fusion-installer-macos/notes.txt').write_text('x')
        with self.assertRaisesRegex(ValueError, 'does not hold exactly'):
            self.build()
        (self.ci / 'fusion-installer-macos/notes.txt').unlink()
        # the release programs are linked without symbols: an artifact linked otherwise, or from before the flags
        # were recorded, is refused
        self.artifact('linux', 'fusion-installer-linux', ldflags='')
        with self.assertRaisesRegex(ValueError, "linked with '', not '-s -w'"):
            self.build()
        self.artifact('linux', 'fusion-installer-linux', ldflags=None)
        with self.assertRaisesRegex(ValueError, 'not a source record'):
            self.build()
        (self.ci / 'fusion-installer-linux/source.json').unlink()
        with self.assertRaisesRegex(ValueError, 'run fetch-ci'):
            self.build()
        self.assertFalse((self.temp / 'work/artifacts/fusion-host' / TREE[:7]).exists())

    def test_platform_tools_must_match_their_pins(self):
        (self.downloads / 'platform-tools_r37.0.1-linux.zip').write_bytes(platform_tools(['adb']))
        with self.assertRaisesRegex(ValueError, 'differs from the pinned SHA-256'):
            self.build()
        (self.downloads / 'platform-tools_r37.0.1-linux.zip').unlink()
        with self.assertRaisesRegex(ValueError, 'download https://dl.google.com/'):
            self.build()

    def test_a_failed_build_leaves_nothing(self):
        def broken(engine, output, goos, package, gui=False):
            raise ValueError('compiler failed')
        with self.assertRaisesRegex(ValueError, 'compiler failed'):
            self.build(compile=broken)
        self.assertEqual(list((self.temp / 'work/artifacts/fusion-host').iterdir()), [])

    def test_go_build_links_without_symbols(self):
        calls = []
        with patch.object(HOST['subprocess'], 'run', side_effect=lambda args, **kw: calls.append((args, kw))):
            HOST['go_build'](Path('/engine'), Path('/out/Fusion-Installer.exe'), 'windows', './cmd/fusion-installer', gui=True)
            HOST['go_build'](Path('/engine'), Path('/out/fusion-install.exe'), 'windows', './cmd/fusion-install')
        self.assertEqual([args[:5] for args, _ in calls], [['go', 'build', '-trimpath', '-ldflags', '-s -w -H windowsgui'],
                                                            ['go', 'build', '-trimpath', '-ldflags', '-s -w']])
        self.assertEqual({(kw['env']['GOOS'], kw['env']['CGO_ENABLED'], kw['cwd']) for _, kw in calls},
                         {('windows', '0', Path('/engine'))})

    def test_repository_pins(self):
        pins = HOST['pins']()
        self.assertEqual(set(pins), {'windows', 'macos', 'linux'})
        self.assertEqual({pin['version'] for pin in pins.values()}, {'37.0.1'})


if __name__ == '__main__':
    unittest.main()
