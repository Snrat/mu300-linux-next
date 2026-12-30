"""Exercise the universal install envelope (bundle format 2) with synthetic model releases: the release
edition with the host programs, and the portable edition the conformance reference runs from."""
import hashlib
import io
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zlib
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = runpy.run_path(str(ROOT / 'tools/fusion-bundle.py'))
HOST = BUNDLE['HOST']
REFERENCE = runpy.run_path(str(ROOT / 'installer/conformance/make_bundle.py'))
# the portable edition's Python entry, which reads these bundles: G5 retired it, the conformance bundle keeps it
# frozen (installer/conformance/frozen.py), and these tests still read the bundles with it
FROZEN = runpy.run_path(str(ROOT / 'installer/conformance/frozen.py'))
INSTALL = runpy.run_path(str(FROZEN['src']('tools/fusion-install.py')))
COMPONENTS = BUNDLE['COMPONENTS']
CANONICAL = runpy.run_path(str(ROOT / 'tools/rootfs-archive.py'))
MATCH = runpy.run_path(str(FROZEN['src']('installer/backend/model_compat.py')))['mu300_android']
VERSION = 'fusion-0.1.0-fixture'
COMMIT = 'a' * 40
TREE = 'e' * 40
ROOTFS = 'payload/mu300-openwrt.tar.gz'
PLATFORM = {'mu300': 'ums9620', 'u30pro': 'ums9632', 'f50pro': 'ums9632'}


def identity(model, board, platform):
    return dict(zip(INSTALL['PROPERTIES'], (model, board, platform)))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def rootfs(profile, directory):
    """A canonical root filesystem: shared, platform and product members and two hard links."""
    entries = [('etc', None), ('etc/shared.conf', b'same everywhere\n'), ('usr', None), ('usr/bin', None),
               ('usr/bin/tool', b'#!/bin/sh\necho tool\n'), ('etc/platform.conf', PLATFORM[profile].encode()),
               ('etc/mu300', None), ('etc/mu300/model', profile.encode() + b'\n')]
    if profile != 'mu300':
        entries += [('opt', None), ('opt/pro', None), ('opt/pro/screen', b'native screen\n')]
    path = directory / f'{profile}-rootfs.tar.gz'
    with tarfile.open(path, 'w:gz', format=tarfile.PAX_FORMAT) as archive:
        for name, data in reversed(entries):
            info = tarfile.TarInfo('./' + name)
            info.mtime = 1795974462.5
            if data is None:
                info.type, info.mode = tarfile.DIRTYPE, 0o755
                archive.addfile(info)
            else:
                info.size, info.mode = len(data), 0o755 if name.startswith('usr/bin') else 0o644
                archive.addfile(info, io.BytesIO(data))
        for link, target in (('usr/bin/tool-link', 'usr/bin/tool'), ('etc/model-link', 'etc/mu300/model')):
            info = tarfile.TarInfo(link)
            info.type, info.linkname, info.mode = tarfile.LNKTYPE, target, 0o644
            archive.addfile(info)
    CANONICAL['canonicalize'](path, 1796000000)
    return path.read_bytes()


def tar_listing(data):
    raw = zlib.decompress(data, 31)
    with tarfile.open(fileobj=io.BytesIO(raw), mode='r:') as archive:
        return {m.name: (m.type, m.linkname, archive.extractfile(m).read() if m.isfile() else None)
                for m in archive.getmembers()}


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

    def fixture(self, profile, commit=COMMIT, extra=None, label=None):
        path = self.root / f'{label or profile}.zip'
        archive_bytes = rootfs(profile, self.root)
        listing = f'{sha(archive_bytes)}  mu300-openwrt.tar.gz\n{sha(b"boot")}  boot-components.bin\n'.encode()
        meta = {'format': 3, 'magisk': {ROOTFS: sha(archive_bytes), 'payload/payload.sha256': sha(listing)},
                'magisk_layout': {'mu300-openwrt.tar.gz': ROOTFS, 'payload.sha256': 'payload/payload.sha256'},
                'desktop': {}}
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
            archive.writestr('shared.txt', 'the same in every release')
            archive.writestr(ROOTFS, archive_bytes)
            archive.writestr('payload/payload.sha256', listing)
            if extra:
                archive.writestr(extra, 'bad')
        return path

    def host_set(self):
        """A host set of installer/engine TREE with stand-in programs, and the identity it is checked with."""
        folder = self.root / 'host'
        if not folder.exists():
            files = {}
            for name in HOST['files']():
                path = folder / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(f'host program {name}'.encode())
                files[name] = sha(path.read_bytes())
            record = {'format': 1, 'engine_tree': TREE, 'engine_commit': COMMIT, 'platform_tools': HOST['pins'](),
                      'ci': {}, 'files': files}
            (folder / 'host-set.json').write_text(json.dumps(record))
        return folder, (TREE, HOST['pins']())

    def assemble(self, inputs, directory, verify=lambda *_: None, editions=('windows',), **options):
        """{edition: path} of the release bundles EDITIONS (one computer's by default) in DIRECTORY."""
        host, identity = self.host_set()
        return BUNDLE['assemble'](inputs, directory, VERSION, verify, host=host, identity=identity,
                                  editions=editions, **options)

    def extract(self, archive, name):
        directory = self.root / name
        with ZipFile(archive) as zip_file:
            zip_file.extractall(directory)
        return directory

    def build(self):
        inputs = {target: self.fixture(target) for target in BUNDLE['TARGETS']}
        checked = []
        archive = self.assemble(inputs, self.root / 'release',
                                lambda target, path: checked.append((target, Path(path))))['windows']
        self.assertEqual(archive.name, f'MU300-{VERSION}-windows-x64.zip')
        self.assertEqual(checked[:3], list(inputs.items()))
        # Every product is recomposed from the written bundle and verified again.
        self.assertEqual([t for t, _ in checked[3:]], list(BUNDLE['TARGETS']))
        self.assertTrue(all('.fusion-check-' in str(p) for _, p in checked[3:]))
        return inputs, archive, self.extract(archive, 'bundle')

    def build_reference(self, **options):
        """The portable edition the conformance reference runs from (installer/conformance/make_bundle.py)."""
        inputs = {target: self.fixture(target) for target in BUNDLE['TARGETS']}
        archive = REFERENCE['reference_bundle'](inputs, self.root / 'Reference.zip', VERSION, **options)
        return inputs, archive, self.extract(archive, 'reference')

    def test_one_archive_prepares_only_the_profile_detected_by_adb(self):
        inputs, path, directory = self.build_reference()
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
        command = [sys.executable, str(directory / 'Fusion-Install.py'), '--adb', str(adb), '--extract-only']
        result = subprocess.run(command, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(result.returncode, 0, 'an unsigned bundle is refused by default')
        self.assertIn('--allow-unsigned', result.stderr)
        self.assertFalse((directory / 'Fusion-f50pro-installer').exists())
        result = subprocess.run(command + ['--allow-unsigned'], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('origin is not verified', result.stdout)
        selected = directory / 'Fusion-f50pro-installer'
        self.assertEqual((selected / 'payload.txt').read_text(), 'f50pro')
        self.assertFalse((directory / 'Fusion-u30pro-installer').exists())
        self.assertFalse((directory / 'Fusion-mu300-installer').exists())
        # The composed tree is the release with only the archive and its two hash records rewritten.
        with ZipFile(inputs['f50pro']) as release:
            original = {n: release.read(n) for n in release.namelist()}
        composed = {p.relative_to(selected).as_posix(): p.read_bytes() for p in selected.rglob('*') if p.is_file()}
        self.assertEqual(set(composed), set(original))
        changed = {n for n in original if composed[n] != original[n]}
        self.assertEqual(changed, {ROOTFS, 'payload/payload.sha256', 'desktop/manifest.json'})
        self.assertEqual(tar_listing(composed[ROOTFS]), tar_listing(original[ROOTFS]))
        manifest = json.loads(composed['desktop/manifest.json'])
        self.assertEqual(manifest['magisk'][ROOTFS], sha(composed[ROOTFS]))
        self.assertEqual(manifest['magisk']['payload/payload.sha256'], sha(composed['payload/payload.sha256']))
        self.assertIn(f'{sha(composed[ROOTFS])}  mu300-openwrt.tar.gz', composed['payload/payload.sha256'].decode())
        # A changed component is refused before anything is prepared.
        catalog = json.loads((directory / 'fusion-bundle.json').read_text())
        part = catalog['payloads']['u30pro']['rootfs']['parts'][1]
        (directory / 'components' / part).write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'checksum mismatch|size'):
            INSTALL['prepare'](directory, 'u30pro', self.root / 'tampered', allow_unsigned=True)
        self.assertFalse((self.root / 'tampered').exists())

    def test_files_and_root_filesystem_parts_are_stored_once(self):
        inputs, path, directory = self.build()
        catalog = json.loads((directory / 'fusion-bundle.json').read_text())
        rows = catalog['payloads']
        parts = {t: rows[t]['rootfs']['parts'] for t in rows}
        # header, shared, platform (both Pro), product, tar end, trailer
        self.assertEqual(len({p[0] for p in parts.values()}), 1, 'one gzip header')
        self.assertEqual(len({p[1] for p in parts.values()}), 1, 'one shared part')
        self.assertEqual(parts['u30pro'][2], parts['f50pro'][2], 'the UMS9632 products share their platform part')
        self.assertEqual(len({p[-2] for p in parts.values()}), 1, 'one tar end')
        self.assertEqual(len({p[-1] for p in parts.values()}), 3, 'each product has its own trailer')
        shared = [f['sha256'] for t in rows for f in rows[t]['files'] if f['path'] == 'shared.txt']
        self.assertEqual(len(set(shared)), 1)
        with ZipFile(path) as archive:
            stored = [n for n in archive.namelist() if n.startswith('components/')]
        self.assertEqual(len(stored), len(set(stored)))
        self.assertEqual({n.removeprefix('components/') for n in stored}, set(catalog['components']))
        self.assertFalse(any(n.startswith('payloads/') for n in archive.namelist()))
        for target in BUNDLE['TARGETS']:
            data = b''.join((directory / 'components' / p).read_bytes() for p in parts[target])
            # One ordinary gzip stream: streaming readers see every member, not just the first part.
            with tarfile.open(fileobj=io.BytesIO(data), mode='r|gz') as stream:
                names = [m.name for m in stream]
            with ZipFile(inputs[target]) as release:
                self.assertEqual(sorted(names), sorted(tar_listing(release.read(ROOTFS))))
            # Parents come before their children, hard links after their targets.
            for i, name in enumerate(names):
                parent = name.rpartition('/')[0]
                self.assertTrue(not parent or names.index(parent) < i, name)
            self.assertLess(names.index('etc/mu300/model'), names.index('etc/model-link'))
            self.assertLess(names.index('usr/bin/tool'), names.index('usr/bin/tool-link'))

    def test_a_release_is_a_bundle_per_computer_and_the_device_update(self):
        inputs = {target: self.fixture(target) for target in BUNDLE['TARGETS']}
        checked = []
        written = self.assemble(inputs, self.root / 'release', lambda target, path: checked.append(target),
                                editions=tuple(BUNDLE['EDITIONS']))
        self.assertEqual({e: p.name for e, p in written.items()}, {
            'windows': f'MU300-{VERSION}-windows-x64.zip', 'macos': f'MU300-{VERSION}-macos-arm64.zip',
            'linux': f'MU300-{VERSION}-linux-x64.zip', 'device': f'MU300-{VERSION}-device-update.zip'})
        # the releases are checked and layered once, and every bundle's products are composed and checked again
        self.assertEqual(checked, list(BUNDLE['TARGETS']) * 5)
        host, _ = self.host_set()
        record = json.loads((host / 'host-set.json').read_text())
        catalogs = {}
        for edition, path in written.items():
            self.assertTrue(path.with_name(path.name + '.sha256').is_file())
            with ZipFile(path) as archive:
                names = set(archive.namelist())
                catalog = catalogs[edition] = json.loads(archive.read('fusion-bundle.json'))
                self.assertEqual(catalog['installer_set'], edition)
                guide = archive.read('START-HERE.md').decode()
                # the allowed signers the programs embed, for tools/fusion-sign.py
                self.assertEqual(archive.read('fusion-signers'),
                                 (ROOT / 'installer/engine/internal/sig/fusion-signers').read_bytes())
                if edition == 'device':
                    # no host program: a device's online update downloads this bundle whole
                    self.assertNotIn('host', catalog)
                    self.assertFalse(names & HOST['host_names']())
                    self.assertFalse(any(n.startswith('tools/') for n in names))
                    self.assertIn('windows-x64', guide)
                    continue
                # this computer's programs and ADB under their bundle names, listed in the signed catalog
                mapping = HOST['SYSTEM_FILES'][edition]
                self.assertEqual(catalog['host'], {n: record['files'][s] for n, s in mapping.items()})
                for name, source in mapping.items():
                    member = archive.getinfo(name)
                    self.assertEqual(archive.read(member), (host / source).read_bytes())
                    self.assertEqual(bool(member.external_attr >> 16 & 0o111), source in HOST['EXECUTABLE'], name)
                others = set().union(*(HOST['SYSTEM_FILES'][s] for s in BUNDLE['SYSTEMS'] if s != edition))
                self.assertFalse((names & others) - set(mapping), edition)
                self.assertNotIn('host-set.json', names)
        self.assertEqual(set(catalogs['windows']['host']), {
            'Fusion-Installer.exe', 'fusion-install.exe', 'tools/adb.exe', 'tools/AdbWinApi.dll',
            'tools/AdbWinUsbApi.dll', 'tools/ADB-NOTICE.txt'})
        self.assertEqual(set(catalogs['macos']['host']), {
            'Fusion-Installer', 'fusion-install', 'tools/macos/adb', 'tools/macos/ADB-NOTICE.txt'})
        self.assertEqual(set(catalogs['linux']['host']), {
            'Fusion-Installer', 'fusion-install', 'tools/linux/adb', 'tools/linux/ADB-NOTICE.txt'})
        # the same firmware in all four
        firmware = {e: {k: c[k] for k in ('version', 'source_commit', 'components', 'payloads', 'updater')}
                    for e, c in catalogs.items()}
        self.assertEqual(len({json.dumps(f, sort_keys=True) for f in firmware.values()}), 1)
        # an existing bundle is never replaced, and nothing is written then
        with self.assertRaisesRegex(ValueError, 'will not be overwritten'):
            self.assemble(inputs, self.root / 'release', editions=('linux', 'device'))
        # the device update needs no host set
        device = BUNDLE['assemble'](inputs, self.root / 'device-only', VERSION, lambda *_: None, editions=('device',))
        self.assertEqual(list(device), ['device'])
        with self.assertRaisesRegex(ValueError, 'need a host set'):
            BUNDLE['assemble'](inputs, self.root / 'no-host', VERSION, lambda *_: None, editions=('macos',))
        with self.assertRaisesRegex(ValueError, 'Choose the bundles'):
            BUNDLE['assemble'](inputs, self.root / 'other', VERSION, lambda *_: None, editions=('android',))

    def test_a_computers_bundle_carries_its_programs_and_the_updater(self):
        inputs, output, directory = self.build()
        with ZipFile(output) as archive:
            names = archive.namelist()
            catalog = json.loads(archive.read('fusion-bundle.json'))
            self.assertEqual(catalog['installer_set'], 'windows')
            # no Python entry or installer backend: the Go programs replace them
            for name in ('Fusion-Install.py', 'Start-Fusion.cmd', 'fusion_driver.py', 'fusion_remote.py'):
                self.assertNotIn(name, names)
            self.assertFalse(any(n.startswith('installer/') for n in names))
            # the device updater an update over SSH uploads, listed in the signed catalog
            self.assertEqual(set(catalog['updater']), set(BUNDLE['updater_files']()))
            for name, source in BUNDLE['updater_files']().items():
                member = archive.getinfo('fusion-update/' + name)
                self.assertEqual(archive.read(member), (ROOT / source).read_bytes())
                self.assertEqual(catalog['updater'][name], hashlib.sha256(archive.read(member)).hexdigest())
                executable = name in ('fusion-update', 'mu300-update', 'fusion_update.py')
                self.assertEqual(bool(member.external_attr >> 16 & 0o111), executable, name)
            guide = archive.read('START-HERE.md').decode()
            for text in ('Windows x64', 'Fusion-Installer.exe', 'fusion-install.exe', 'device-update'):
                self.assertIn(text, guide)
            self.assertNotIn('xattr', guide)
        for edition, text in (('macos', 'xattr -dr com.apple.quarantine'), ('macos', 'Apple 芯片'),
                              # macOS 15 no longer opens an unnotarized program by Control-click
                              ('macos', '隐私与安全性'), ('macos', 'Privacy & Security'), ('linux', 'udev')):
            self.assertIn(text, BUNDLE['guide'](edition))
        # the products composed from it are the releases, with no host program
        for target in BUNDLE['TARGETS']:
            with ZipFile(inputs[target]) as release:
                self.assertFalse(set(release.namelist()) & HOST['host_names']())

    def test_release_bundle_refuses_a_stale_host_set_and_products_with_host_programs(self):
        inputs = {target: self.fixture(target) for target in BUNDLE['TARGETS']}
        host, (tree, pins) = self.host_set()
        with self.assertRaisesRegex(ValueError, 'built from installer/engine'):
            BUNDLE['assemble'](inputs, self.root / 'stale', VERSION, lambda *_: None, host=host,
                               identity=('f' * 40, pins), editions=('linux',))
        (host / 'fusion-install.exe').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'differs from its record'):
            self.assemble(inputs, self.root / 'changed', editions=('macos',))
        self.assertFalse((self.root / 'stale').exists() or (self.root / 'changed').exists())
        shutil.rmtree(host)
        for extra in ('OpenWrt-Installer.exe', 'tools/adb.exe', 'Fusion-Installer-linux', 'Fusion-Installer',
                      'fusion-install', 'tools/backend/x.exe'):
            with self.subTest(extra=extra):
                inputs['f50pro'] = self.fixture('f50pro', label='mixed', extra=extra)
                with self.assertRaisesRegex(ValueError, 'carries a host program'):
                    self.assemble(inputs, self.root / 'mixed')
        # a product needs its release description
        complete = self.fixture('f50pro', label='complete')
        incomplete = complete.with_name('incomplete-f50pro.zip')
        with ZipFile(complete) as source, ZipFile(incomplete, 'w') as target:
            for info in source.infolist():
                if info.filename != 'desktop/release.json':
                    target.writestr(info, source.read(info))
        inputs['f50pro'] = incomplete
        with self.assertRaisesRegex(ValueError, 'Release description missing'):
            self.assemble(inputs, self.root / 'incomplete')

    def test_reference_bundle_runs_the_python_entry_with_host_adb(self):
        inputs, output, directory = self.build_reference()
        with ZipFile(output) as archive:
            catalog = json.loads(archive.read('fusion-bundle.json'))
            self.assertEqual(catalog['installer_set'], 'portable')
            self.assertEqual(catalog['adb'], {})
            self.assertEqual(set(catalog['payloads']), set(inputs))
            self.assertNotIn('host', catalog)
            self.assertNotIn('Fusion-Installer.exe', archive.namelist())
            self.assertIn('Start-Fusion.cmd', archive.namelist())
            self.assertIn('fusion_components.py', archive.namelist())
            # The data-keeping install and removal run the installer backend from these files.
            self.assertIn('fusion_driver.py', archive.namelist())
            for name in REFERENCE['backend_files']():
                self.assertEqual(archive.read('installer/' + name), FROZEN['src']('installer/' + name).read_bytes())
            # --update/--rollback: the SSH side and the device updater it uploads (phase F)
            self.assertEqual(archive.read('fusion_remote.py'), FROZEN['src']('tools/fusion_remote.py').read_bytes())
            self.assertIn('fusion_index.py', archive.namelist())
            self.assertEqual(set(catalog['updater']), set(BUNDLE['updater_files']()))
            guide = archive.read('START-HERE.md').decode()
            self.assertIn('--install', guide)
            self.assertIn('--update', guide)
            self.assertIn('保留 Android 数据', guide)
            launcher = archive.read('Start-Fusion.cmd')
            # The py launcher is optional on Windows: fall back to python, both checked for 3.11+.
            self.assertLess(launcher.index(b'py -3 -c'), launcher.index(b'python -c'))
            self.assertEqual(launcher.count(b'sys.version_info < (3, 11)'), 2)
            self.assertIn(b'exit /b 1', launcher)
            self.assertTrue(launcher.isascii())
            self.assertNotIn(b'\n', launcher.replace(b'\r\n', b''))
        selected, signer = INSTALL['prepare'](directory, 'f50pro', self.root/'selected', allow_unsigned=True)
        self.assertIsNone(signer)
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

    def test_rejects_mixed_builds_swapped_products_and_traversal(self):
        outputs = self.root / 'release'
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
                    self.assemble({**inputs, 'u30pro': path}, outputs)
                self.assertFalse(outputs.exists())
        # A catalog that names a path outside the installer is refused before writing.
        _, _, directory = self.build_reference()
        catalog_path = directory / 'fusion-bundle.json'
        catalog = json.loads(catalog_path.read_text())
        catalog['payloads']['u30pro']['files'][0]['path'] = '../escaped'
        catalog_path.write_text(json.dumps(catalog))
        with self.assertRaisesRegex(ValueError, 'Unsafe'):
            INSTALL['prepare'](directory, 'u30pro', self.root / 'unsafe-dir', allow_unsigned=True)
        self.assertFalse((self.root / 'unsafe-dir').exists())
        self.assertFalse((self.root / 'escaped').exists())

    @unittest.skipUnless(shutil.which('ssh-keygen'), 'needs OpenSSH ssh-keygen')
    def test_signed_bundle_names_its_signer_and_any_change_is_refused(self):
        key = self.root / 'release-key'
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', 'test', '-f', str(key)], check=True,
                       stdin=subprocess.DEVNULL)
        signers = self.root / 'fusion-signers'
        public = ' '.join(key.with_suffix('.pub').read_text().split()[:2])
        signers.write_text('# test only\nfusion-test namespaces="mu300-fusion-bundle" ' + public + '\n')
        inputs = {target: self.fixture(target) for target in BUNDLE['TARGETS']}
        with patch.dict(BUNDLE['sign'].__globals__, {'SIGNERS_FILE': signers}):
            output = REFERENCE['reference_bundle'](inputs, self.root / 'signed.zip', VERSION, signing_key=key,
                                                   bundler=BUNDLE)
            # A key the installer does not list is refused before anything is published.
            other = self.root / 'other-key'
            subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(other)], check=True,
                           stdin=subprocess.DEVNULL)
            with self.assertRaisesRegex(ValueError, 'not an allowed'):
                REFERENCE['reference_bundle'](inputs, self.root / 'other.zip', VERSION, signing_key=other,
                                              bundler=BUNDLE)
            self.assertFalse((self.root / 'other.zip').exists())
        directory = self.root / 'signed'
        with ZipFile(output) as archive:
            archive.extractall(directory)
            self.assertEqual(archive.read('fusion-signers'), signers.read_bytes())
        selected, signer = INSTALL['prepare'](directory, 'mu300', self.root / 'selected')
        self.assertEqual(signer, 'fusion-test')
        self.assertTrue((selected / 'payload.txt').is_file())
        # Changing the catalog breaks the signature: refused even when unsigned bundles are allowed.
        catalog = directory / 'fusion-bundle.json'
        catalog.write_bytes(catalog.read_bytes().replace(b'"portable"', b'"all"'))
        with self.assertRaisesRegex(ValueError, 'does not match'):
            INSTALL['prepare'](directory, 'mu300', self.root / 'changed', allow_unsigned=True)
        self.assertFalse((self.root / 'changed').exists())


if __name__ == '__main__':
    unittest.main()
