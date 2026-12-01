"""The signed release index (fusion-index.json) and tools/fusion-release.py, with real ssh-keygen keys.

The index is what the device updater trusts: only the release key, for the index namespace,
may sign it, and every byte of the bundle it names must match it.
"""
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / 'installer/backend'
RELEASE = runpy.run_path(str(ROOT / 'tools/fusion-release.py'))
INDEX = runpy.run_path(str(BACKEND / 'fusion_index.py'))
SIGNATURE = runpy.run_path(str(BACKEND / 'fusion_signature.py'))
VERSION = 'fusion-1.1.0'
COMMIT = 'a' * 40
NOTES = {'zh': '去掉差分 OTA，加入在线更新。', 'en': 'Removes the differential OTA and adds online updates.'}


def keygen(path):
    subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', 'test', '-f', str(path)],
                   check=True, stdin=subprocess.DEVNULL)
    return ' '.join(path.with_suffix('.pub').read_text().split()[:2])


def ssh_sign(key, namespace, target):
    subprocess.run(['ssh-keygen', '-q', '-Y', 'sign', '-f', str(key), '-n', namespace, str(target)],
                   check=True, stdin=subprocess.DEVNULL, capture_output=True)
    return target.with_name(target.name + '.sig')


@unittest.skipUnless(shutil.which('ssh-keygen'), 'needs OpenSSH ssh-keygen')
class ReleaseIndex(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='test-fusion-release-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.key = self.root / 'release-key'
        self.public = keygen(self.key)
        self.signers = ('# test only\nfusion-test namespaces="mu300-fusion-bundle,mu300-fusion-index" '
                        + self.public + '\n')
        self.out = self.root / 'release'
        self.out.mkdir()
        self.bundle = self.signed_bundle(self.out / 'MU300-fusion-1.1.0-universal-portable.zip')

    def catalog(self, version=VERSION):
        build = version + '-r20261210.120000-g' + COMMIT[:8] + '-s' + 'b' * 8
        return {'format': 2, 'version': version, 'source_commit': COMMIT, 'installer_set': 'portable', 'adb': {},
                'components': [], 'payloads': {
                    profile: {'kernel_release': kernel, 'image_version': profile + '-' + build,
                              'release_sha256': 'c' * 64, 'files': []}
                    for profile, kernel in (('mu300', '6.18.54'), ('u30pro', '6.18.0'), ('f50pro', '6.18.0'))}}

    def signed_bundle(self, path, catalog=None, sign=True):
        data = json.dumps(catalog or self.catalog(), sort_keys=True).encode()
        catalog_file = self.root / ('catalog-' + path.stem + '.json')
        catalog_file.write_bytes(data)
        with ZipFile(path, 'x') as archive:
            archive.writestr('fusion-bundle.json', data)
            archive.writestr('payload.bin', b'fixture payload')
            if sign:
                archive.writestr('fusion-bundle.json.sig', ssh_sign(self.key, 'mu300-fusion-bundle', catalog_file).read_text())
        path.with_name(path.name + '.sha256').write_text(
            hashlib.sha256(path.read_bytes()).hexdigest() + '  ' + path.name + '\n')
        return path

    def write(self, **kwargs):
        return RELEASE['write_index'](self.bundle, NOTES, '2026-12-10', self.out, signers=self.signers, **kwargs)

    def test_index_signed_for_its_namespace_is_checked_with_the_bundle(self):
        index_file = self.write()
        index = INDEX['parse'](index_file.read_bytes())
        self.assertEqual(index['version'], VERSION)
        self.assertEqual(index['bundle'], {'name': self.bundle.name, 'bytes': self.bundle.stat().st_size,
                                           'sha256': hashlib.sha256(self.bundle.read_bytes()).hexdigest(),
                                           'installer_set': 'portable'})
        self.assertEqual(set(index['models']), {'mu300', 'u30pro', 'f50pro'})
        self.assertEqual(index['notes'], NOTES)
        ssh_sign(self.key, 'mu300-fusion-index', index_file)
        checked, signer, bundle_signer = RELEASE['check'](self.out, signers=self.signers)
        self.assertEqual((checked['version'], signer, bundle_signer), (VERSION, 'fusion-test', 'fusion-test'))
        # OpenSSH itself accepts the same signature and signers line.
        signers = self.root / 'allowed'
        signers.write_text(self.signers)
        with index_file.open('rb') as stream:
            result = subprocess.run(['ssh-keygen', '-Y', 'verify', '-f', str(signers), '-I', 'fusion-test',
                                     '-n', 'mu300-fusion-index', '-s', str(index_file) + '.sig'],
                                    stdin=stream, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_signature_for_another_purpose_or_key_is_refused(self):
        index_file = self.write()
        # The bundle namespace (or the bundle's own signature) cannot vouch for an index.
        ssh_sign(self.key, 'mu300-fusion-bundle', index_file)
        with self.assertRaisesRegex(ValueError, 'another purpose'):
            RELEASE['check'](self.out, signers=self.signers)
        index_file.with_name(index_file.name + '.sig').unlink()
        ssh_sign(self.key, 'mu300-fusion-index', index_file)
        # A key listed only for bundles is not an index key.
        with self.assertRaisesRegex(ValueError, 'not an allowed'):
            RELEASE['check'](self.out, signers=self.signers.replace(',mu300-fusion-index', ''))
        other = self.root / 'other-key'
        other_public = keygen(other)
        with self.assertRaisesRegex(ValueError, 'not an allowed'):
            RELEASE['check'](self.out, signers='x namespaces="mu300-fusion-index" ' + other_public + '\n')
        expired = self.signers.replace('mu300-fusion-index"', 'mu300-fusion-index",valid-before="20261201"')
        with self.assertRaisesRegex(ValueError, 'expired'):
            RELEASE['check'](self.out, signers=expired, now=datetime(2026, 12, 10, tzinfo=timezone.utc))

    def test_changed_index_bundle_or_checksum_is_refused(self):
        index_file = self.write()
        ssh_sign(self.key, 'mu300-fusion-index', index_file)
        original = index_file.read_bytes()
        index_file.write_bytes(original.replace(b'"fusion-1.1.0"', b'"fusion-1.1.9"', 1))
        with self.assertRaisesRegex(ValueError, 'does not match'):
            RELEASE['check'](self.out, signers=self.signers)
        index_file.write_bytes(original)
        data = self.bundle.read_bytes()
        self.bundle.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        with self.assertRaisesRegex(ValueError, 'size or SHA-256'):
            RELEASE['check'](self.out, signers=self.signers)
        self.bundle.write_bytes(data)
        checksum = self.bundle.with_name(self.bundle.name + '.sha256')
        checksum.write_text('0' * 64 + '  ' + self.bundle.name + '\n')
        with self.assertRaisesRegex(ValueError, 'does not match the bundle'):
            RELEASE['check'](self.out, signers=self.signers)

    def test_unsigned_bundle_or_index_and_existing_files_are_refused(self):
        unsigned = self.signed_bundle(self.root / 'unsigned.zip', sign=False)
        with self.assertRaisesRegex(ValueError, 'not signed'):
            RELEASE['write_index'](unsigned, NOTES, '2026-12-10', self.root / 'u', signers=self.signers)
        self.assertFalse((self.root / 'u').exists())
        self.write()
        with self.assertRaisesRegex(ValueError, 'not signed'):
            RELEASE['check'](self.out, signers=self.signers)
        with self.assertRaisesRegex(ValueError, 'already exists'):
            self.write()

    def test_publish_prints_the_command_unless_confirmed(self):
        index_file = self.write()
        ssh_sign(self.key, 'mu300-fusion-index', index_file)
        output = io.StringIO()
        with patch.object(RELEASE['subprocess'], 'run', side_effect=AssertionError('published without --yes')), \
                patch.dict(RELEASE['check'].__globals__, {'SIGNERS_FILE': self.root / 'allowed'}), \
                redirect_stdout(output):
            (self.root / 'allowed').write_text(self.signers)
            self.assertEqual(RELEASE['main'](['publish', str(self.out)]), 0)
        self.assertIn('add --yes', output.getvalue())
        command = RELEASE['release_command'](self.out, INDEX['parse'](index_file.read_bytes()), 'owner/repo')
        self.assertEqual(command[:8], ['gh', 'release', 'create', VERSION, '--repo', 'owner/repo', '--verify-tag', '--latest'])
        self.assertEqual([Path(p).name for p in command[-4:]],
                         [self.bundle.name, self.bundle.name + '.sha256', 'fusion-index.json', 'fusion-index.json.sig'])


class IndexFormat(unittest.TestCase):
    def index(self, **change):
        catalog = ReleaseIndex.catalog(None)
        data = json.loads(INDEX['build'](catalog, 'MU300-fusion-1.1.0-universal-portable.zip', 100, 'd' * 64,
                                         NOTES, '2026-12-10'))
        data.update(change)
        return json.dumps(data).encode()

    def test_versions_sort_as_releases(self):
        key = INDEX['version_key']
        self.assertLess(key('fusion-1.9.0'), key('fusion-1.10.0'))
        self.assertLess(key('fusion-1.0.0'), key('fusion-1.1.0'))
        self.assertLess(key('fusion-1.1.1-test'), key('fusion-1.1.1'))
        self.assertGreater(key('fusion-1.1.1-test'), key('fusion-1.1.0'))
        for bad in ('1.1.0', 'fusion-1.1', 'fusion-1.1.0-', 'fusion-1.1.0/../x', ''):
            with self.assertRaises(ValueError):
                key(bad)
        self.assertEqual(INDEX['release_version']('fusion-1.0.0-r20261201.153726-g97a7d641-sd28a11b7'), 'fusion-1.0.0')
        self.assertEqual(INDEX['release_version']('fusion-1.1.1-test-r20261210.120000-gabcdef12-s12345678'),
                         'fusion-1.1.1-test')

    def test_bundle_must_be_a_plain_name_and_fields_are_checked(self):
        self.assertEqual(INDEX['parse'](self.index())['version'], VERSION)
        for name in ('../x.zip', 'a/b.zip', 'x.tar', 'https://example.test/x.zip', '.zip'):
            bundle = json.loads(self.index())['bundle']
            bundle['name'] = name
            with self.assertRaisesRegex(ValueError, 'plain ZIP'):
                INDEX['parse'](self.index(bundle=bundle))
        with self.assertRaisesRegex(ValueError, 'newer updater'):
            INDEX['parse'](self.index(format=2))
        with self.assertRaisesRegex(ValueError, 'not a Fusion release index'):
            INDEX['parse'](self.index(kind='other'))
        models = json.loads(self.index())['models']
        models['mu300']['image_version'] = 'mu300-fusion-1.0.0-r20261201.153726-g97a7d641-sd28a11b7'
        with self.assertRaisesRegex(ValueError, 'not from release'):
            INDEX['parse'](self.index(models=models))
        with self.assertRaisesRegex(ValueError, 'not signed'):
            INDEX['load'](self.index(), None, '', SIGNATURE['verify'])


class RepositorySigners(unittest.TestCase):
    def test_release_key_signs_bundles_indexes_and_extensions(self):
        text = (BACKEND / 'fusion-signers').read_text(encoding='utf-8')
        entries = SIGNATURE['allowed_signers'](text)
        self.assertTrue(entries)
        for _, options, _ in entries:
            self.assertEqual(set(options['namespaces'].split(',')),
                             {'mu300-fusion-bundle', 'mu300-fusion-index', 'mu300-fusion-extension',
                              'mu300-fusion-extensions'})
        self.assertEqual(INDEX['NAMESPACE'], 'mu300-fusion-index')
        self.assertNotEqual(INDEX['NAMESPACE'], SIGNATURE['NAMESPACE'])


if __name__ == '__main__':
    unittest.main()
