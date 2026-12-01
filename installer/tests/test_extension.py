"""Extension package validation, compatibility and mutually exclusive groups (synthetic packages)."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend import extension as ext_mod
from backend import fusion_signature
from backend.extension import (ExtensionConflict, ExtensionError, ExtensionFormatError,
                               ExtensionIncompatible, ExtensionIntegrityError)

APK = b'synthetic apk payload ' * 20


def manifest(ident='alpha', group='proxy', **over):
    data = {
        'format': 1, 'id': ident, 'name': ident.title(), 'version': '1.0-1',
        'description': 'test extension', 'group': group, 'openwrt': '25.12.6',
        'arch': 'aarch64_generic', 'platforms': ['ums9620', 'ums9632'],
        'packages': [{'file': 'apk/%s-1.0-r1.apk' % ident, 'sha256': hashlib.sha256(APK).hexdigest(),
                      'bytes': len(APK)}],
        'world': [ident],
        'sources': [{'name': ident, 'url': 'https://example.invalid/%s' % ident,
                     'commit': 'a' * 40, 'license': 'MIT'}],
    }
    data.update(over)
    return data


def build(directory, ident='alpha', mutate=None, extra=(), group='proxy', **over):
    """Write a package; `mutate(members)` edits the {name: bytes} map before writing."""
    data = manifest(ident, group, **over)
    members = {'extension.json': json.dumps(data).encode(),
               'apk/%s-1.0-r1.apk' % ident: APK, 'LICENSES/%s.txt' % ident: b'MIT'}
    for name, content in extra:
        members[name] = content
    if mutate:
        mutate(members)
    path = Path(directory) / ('%s.fusion-ext.zip' % ident)
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, content in members.items():
            z.writestr(name, content)
    return path


class Loading(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.dir = Path(self.td.name)
        self.addCleanup(self.td.cleanup)

    def test_good_package(self):
        e = ext_mod.load_extension(build(self.dir))
        self.assertEqual((e.id, e.name, e.version, e.group), ('alpha', 'Alpha', '1.0-1', 'proxy'))
        self.assertEqual(e.world, ('alpha',))
        self.assertEqual(e.payload_bytes, len(APK))
        self.assertEqual(e.licenses, ('LICENSES/alpha.txt',))
        self.assertEqual(len(e.manifest_sha256), 64)
        self.assertEqual(e.record()['id'], 'alpha')

    def test_license_directory_is_optional(self):
        path = build(self.dir, mutate=lambda m: m.pop('LICENSES/alpha.txt'))
        self.assertEqual(ext_mod.load_extension(path).licenses, ())

    def test_messages_are_bilingual(self):
        with self.assertRaises(ExtensionError) as ctx:
            ext_mod.load_extension(self.dir / 'missing.zip')
        self.assertIn(' / ', str(ctx.exception))
        self.assertTrue(any('\u4e00' <= c <= '\u9fff' for c in str(ctx.exception)))

    def test_not_a_zip(self):
        p = self.dir / 'x.fusion-ext.zip'
        p.write_bytes(b'not a zip')
        with self.assertRaises(ExtensionFormatError):
            ext_mod.load_extension(p)

    def test_tampered_apk(self):
        path = build(self.dir, mutate=lambda m: m.update({'apk/alpha-1.0-r1.apk': APK[:-1] + b'X'}))
        with self.assertRaises(ExtensionIntegrityError) as ctx:
            ext_mod.load_extension(path)
        self.assertIn('SHA-256', str(ctx.exception))

    def test_wrong_size(self):
        path = build(self.dir, mutate=lambda m: m.update({'apk/alpha-1.0-r1.apk': APK + b'x'}))
        with self.assertRaises(ExtensionIntegrityError):
            ext_mod.load_extension(path)

    def test_missing_apk(self):
        path = build(self.dir, mutate=lambda m: m.pop('apk/alpha-1.0-r1.apk'))
        with self.assertRaises(ExtensionIntegrityError):
            ext_mod.load_extension(path)

    def test_extra_file(self):
        path = build(self.dir, extra=[('apk/other.apk', b'x')])
        with self.assertRaises(ExtensionIntegrityError) as ctx:
            ext_mod.load_extension(path)
        self.assertIn('other.apk', str(ctx.exception))
        path = build(self.dir, ident='beta', extra=[('install.sh', b'#!/bin/sh')])
        with self.assertRaises(ExtensionIntegrityError):
            ext_mod.load_extension(path)

    def test_path_traversal_and_unsafe_members(self):
        for name in ('../evil.apk', 'apk/../../evil', '/etc/passwd',
                     'C:/evil.apk', 'LICENSES/../x', 'apk//x.apk'):
            with self.subTest(name=name):
                path = build(self.dir, extra=[(name, b'x')])
                with self.assertRaises(ExtensionFormatError):
                    ext_mod.load_extension(path)

    def test_member_path_rules(self):
        # zipfile rewrites backslashes on Windows hosts, so check the rule itself
        for bad in ('apk\\evil.apk', '..\\x', 'a/../b', '/abs', 'C:x', '', 'a\x00b', './x'):
            self.assertFalse(ext_mod._safe_member(bad), bad)
        for good in ('extension.json', 'apk/a.apk', 'LICENSES/', 'LICENSES/a/b.txt'):
            self.assertTrue(ext_mod._safe_member(good), good)

    def test_manifest_listing_unsafe_file(self):
        for name in ('apk/../x.apk', '../x.apk', 'x.apk', 'apk/sub/x.apk', 'apk/x.txt'):
            with self.subTest(name=name):
                bad = manifest(packages=[{'file': name, 'sha256': 'a' * 64, 'bytes': 1}])
                path = build(self.dir, mutate=lambda m: m.update({'extension.json': json.dumps(bad).encode()}))
                with self.assertRaises(ExtensionFormatError):
                    ext_mod.load_extension(path)

    def test_symlink_member_rejected(self):
        path = self.dir / 'link.fusion-ext.zip'
        with zipfile.ZipFile(path, 'w') as z:
            z.writestr('extension.json', json.dumps(manifest()))
            z.writestr('apk/alpha-1.0-r1.apk', APK)
            link = zipfile.ZipInfo('LICENSES/link')
            link.external_attr = (0o120777 << 16)
            z.writestr(link, '/etc/passwd')
        with self.assertRaises(ExtensionFormatError):
            ext_mod.load_extension(path)

    def test_only_stored_and_deflated_members(self):
        # OpenWrt's mu300-ext unpacks with busybox unzip; a package it cannot read is refused at import already
        for method, accepted in ((zipfile.ZIP_STORED, True), (zipfile.ZIP_DEFLATED, True),
                                 (zipfile.ZIP_BZIP2, False), (zipfile.ZIP_LZMA, False)):
            with self.subTest(method=method):
                path = self.dir / ('method-%d.fusion-ext.zip' % method)
                with zipfile.ZipFile(path, 'w') as z:
                    z.writestr('extension.json', json.dumps(manifest()))
                    z.writestr('apk/alpha-1.0-r1.apk', APK)
                    z.writestr('LICENSES/alpha.txt', b'MIT', compress_type=method)
                if accepted:
                    ext_mod.load_extension(path)
                else:
                    with self.assertRaisesRegex(ExtensionFormatError, 'Unsupported compression.*LICENSES/alpha.txt'):
                        ext_mod.load_extension(path)

    def test_duplicate_member_rejected(self):
        path = self.dir / 'dup.fusion-ext.zip'
        with zipfile.ZipFile(path, 'w') as z:
            z.writestr('extension.json', json.dumps(manifest()))
            z.writestr('apk/alpha-1.0-r1.apk', APK)
            with self.assertWarns(UserWarning):
                z.writestr('apk/alpha-1.0-r1.apk', b'other')
        with self.assertRaises(ExtensionFormatError):
            ext_mod.load_extension(path)

    def test_manifest_problems(self):
        cases = {
            'format': {'format': 2},
            'format-bool': {'format': True},
            'id': {'id': 'Bad Id'},
            'group': {'group': 'A/B'},
            'platforms': {'platforms': []},
            'world': {'world': []},
            'world-dup': {'world': ['a', 'a']},
            'sources': {'sources': []},
            'version': {'version': ''},
        }
        for label, over in cases.items():
            with self.subTest(label):
                path = build(self.dir, **over)
                with self.assertRaises(ExtensionFormatError):
                    ext_mod.load_extension(path)

    def test_missing_manifest_and_bad_json(self):
        with self.assertRaises(ExtensionFormatError):
            ext_mod.load_extension(build(self.dir, mutate=lambda m: m.pop('extension.json')))
        with self.assertRaises(ExtensionFormatError):
            ext_mod.load_extension(build(self.dir, ident='beta',
                                         mutate=lambda m: m.update({'extension.json': b'{'})))

    def test_extract_packages_reverifies(self):
        e = ext_mod.load_extension(build(self.dir))
        out = ext_mod.extract_packages(e, self.dir / 'out')
        self.assertEqual([p.name for p in out], ['alpha-1.0-r1.apk'])
        self.assertEqual(out[0].read_bytes(), APK)
        self.assertEqual(list((self.dir / 'out').glob('*.part')), [])


class Compatibility(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.ext = ext_mod.load_extension(build(self.td.name))

    def check(self, **target):
        args = dict(openwrt='25.12.6', arch='aarch64_generic', platform='ums9620')
        args.update(target)
        ext_mod.check_compatibility(self.ext, **args)

    def test_matching_target(self):
        self.check()
        self.check(platform='ums9632')

    def test_wrong_openwrt(self):
        with self.assertRaises(ExtensionIncompatible) as ctx:
            self.check(openwrt='25.12.7')
        self.assertEqual(ctx.exception.detail['field'], 'openwrt')

    def test_wrong_arch(self):
        with self.assertRaises(ExtensionIncompatible) as ctx:
            self.check(arch='x86_64')
        self.assertEqual(ctx.exception.detail['field'], 'arch')

    def test_wrong_platform(self):
        with self.assertRaises(ExtensionIncompatible) as ctx:
            self.check(platform='ums9157')
        self.assertEqual(ctx.exception.detail['field'], 'platform')


class Groups(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)

    def load(self, ident, group='proxy'):
        return ext_mod.load_extension(build(self.td.name, ident=ident, group=group))

    def test_one_per_group_is_accepted(self):
        ext_mod.check_groups([])
        ext_mod.check_groups([self.load('alpha')])
        ext_mod.check_groups([self.load('alpha'), self.load('gamma', group='other')])
        ext_mod.check_groups([self.load('alpha'), self.load('delta', group=None)])

    def test_two_of_group_proxy_conflict(self):
        a, b = self.load('alpha'), self.load('beta')
        with self.assertRaises(ExtensionConflict) as ctx:
            ext_mod.check_groups([a, b])
        self.assertIn('Alpha', str(ctx.exception))
        self.assertIn('Beta', str(ctx.exception))
        self.assertEqual(ctx.exception.detail['group'], 'proxy')
        self.assertEqual(ctx.exception.detail['ids'], ['alpha', 'beta'])

    def test_same_extension_twice(self):
        a = self.load('alpha')
        with self.assertRaises(ExtensionConflict):
            ext_mod.check_groups([a, a])

    def test_group_choices_for_the_ui(self):
        a, b = self.load('alpha'), self.load('beta')
        self.assertEqual({k: [e.id for e in v] for k, v in ext_mod.group_choices([a, b]).items()},
                         {'proxy': ['alpha', 'beta']})


class Origin(unittest.TestCase):
    """extension.json.sig: an SSH signature of the manifest's bytes, namespace mu300-fusion-extension."""

    def setUp(self):
        if not shutil.which('ssh-keygen'):
            self.skipTest('needs OpenSSH ssh-keygen')
        self.td = tempfile.TemporaryDirectory()
        self.dir = Path(self.td.name)
        self.addCleanup(self.td.cleanup)
        self.key = self.keygen('key')
        self.signers = 'fusion-test namespaces="%s" %s\n' % (ext_mod.NAMESPACE, self.public(self.key))

    def keygen(self, name):
        path = self.dir / name
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', 'test', '-f', str(path)],
                       check=True, stdout=subprocess.DEVNULL)
        return path

    def public(self, key):
        return ' '.join(Path(str(key) + '.pub').read_text().split()[:2])

    def signed(self, key, namespace=ext_mod.NAMESPACE, change=None, folder='signed'):
        def sign(members):
            raw = members['extension.json']
            target = self.dir / 'extension.json'
            target.write_bytes(raw)
            subprocess.run(['ssh-keygen', '-q', '-Y', 'sign', '-f', str(key), '-n', namespace, str(target)],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            members[ext_mod.SIGNATURE] = (self.dir / 'extension.json.sig').read_bytes()
            (self.dir / 'extension.json.sig').unlink()
            if change:
                members['extension.json'] = raw.replace(b'test extension', b'changed extension')
        (self.dir / folder).mkdir()
        return build(self.dir / folder, mutate=sign)

    def test_signed_unsigned_and_bad(self):
        verify = fusion_signature.verify
        ext = ext_mod.load_extension(self.signed(self.key))
        self.assertTrue(ext.signature.startswith('-----BEGIN SSH SIGNATURE-----'))
        self.assertEqual(ext_mod.check_origin(ext, self.signers, verify), 'fusion-test')
        unsigned = ext_mod.load_extension(build(self.dir))
        self.assertIsNone(unsigned.signature)
        self.assertIsNone(ext_mod.check_origin(unsigned, self.signers, verify, allow_unsigned=True))
        with self.assertRaisesRegex(ext_mod.ExtensionOriginError, 'is not signed.*add --allow-unsigned / '):
            ext_mod.check_origin(unsigned, self.signers, verify)
        with self.assertRaisesRegex(ext_mod.ExtensionOriginError, 'add --x-flag'):
            ext_mod.check_origin(unsigned, self.signers, verify, flag='--x-flag')
        cases = {'another key': dict(key=self.keygen('other'), folder='a'),
                 'another purpose': dict(key=self.key, namespace='mu300-fusion-index', folder='b'),
                 'changed manifest': dict(key=self.key, change=True, folder='c')}
        for label, kwargs in cases.items():
            with self.subTest(label):
                bad = ext_mod.load_extension(self.signed(**kwargs))
                with self.assertRaisesRegex(ext_mod.ExtensionOriginError, 'The extension signature is not valid: '):
                    ext_mod.check_origin(bad, self.signers, verify, allow_unsigned=True)
        # the signature is checked against the bytes the package has now
        path = self.signed(self.key, folder='d')
        ext = ext_mod.load_extension(path)
        build(self.dir / 'd', description='replaced after import')
        with self.assertRaisesRegex(ExtensionIntegrityError, 'changed since it was imported'):
            ext_mod.check_origin(ext, self.signers, verify)

    def test_signature_member_limits(self):
        big = build(self.dir, mutate=lambda m: m.__setitem__(ext_mod.SIGNATURE, b'x' * (ext_mod.MAX_SIGNATURE_BYTES + 1)))
        with self.assertRaisesRegex(ExtensionFormatError, 'Archive member is too large: extension.json.sig'):
            ext_mod.load_extension(big)


if __name__ == '__main__':
    unittest.main()
