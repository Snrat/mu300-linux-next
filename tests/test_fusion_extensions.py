"""The signed extension catalog (fusion-extensions.json), its release commands in tools/fusion-release.py, and
signing an extension package with tools/fusion-sign.py, with real ssh-keygen keys and synthetic packages."""
import contextlib
import io
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

TOP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_mu300_ext import build, keygen, public_line  # noqa: E402

BACKEND = TOP / 'installer/backend'
CATALOG = runpy.run_path(str(BACKEND / 'fusion_extensions.py'))
SIGNATURE = runpy.run_path(str(BACKEND / 'fusion_signature.py'))
RELEASE = runpy.run_path(str(TOP / 'tools/fusion-release.py'))
SIGN = runpy.run_path(str(TOP / 'tools/fusion-sign.py'))
DESCRIPTIONS = {'alpha': {'zh': '甲扩展', 'en': 'Alpha extension'}, 'beta': {'zh': '乙扩展', 'en': 'Beta extension'}}


def ssh_sign(key, namespace, target):
    Path(str(target) + '.sig').unlink(missing_ok=True)
    subprocess.run(['ssh-keygen', '-q', '-Y', 'sign', '-f', str(key), '-n', namespace, str(target)],
                   check=True, stdin=subprocess.DEVNULL, capture_output=True)
    return Path(str(target) + '.sig')


def entry(**over):
    data = {'id': 'alpha', 'name': 'Alpha', 'group': 'proxy', 'version': '1.0-1', 'openwrt': '25.12.6',
            'arch': 'aarch64_generic', 'platforms': ['ums9620', 'ums9632'], 'file': 'alpha-1.0-1.fusion-ext.zip',
            'bytes': 100, 'payload_bytes': 80, 'sha256': 'a' * 64, 'manifest_sha256': 'b' * 64,
            'description': dict(DESCRIPTIONS['alpha']),
            'sources': [{'name': 'alpha', 'url': 'https://example.invalid/alpha', 'license': 'MIT'}]}
    data.update(over)
    return data


class CatalogFormat(unittest.TestCase):
    def test_build_parse_and_select(self):
        rows = [entry(), entry(openwrt='26.06.0', file='alpha-1.0-1.fusion-ext.zip'),
                entry(id='beta', name='Beta', group=None, platforms=['ums9632'], file='beta-1.0-1.fusion-ext.zip')]
        with self.assertRaisesRegex(ValueError, 'names alpha-1.0-1.fusion-ext.zip twice'):
            CATALOG['build'](rows, '2026-12-02')
        rows[1] = entry(openwrt='26.06.0', version='2.0-1', file='alpha-2.0-1.fusion-ext.zip')
        data = CATALOG['build'](rows, '2026-12-02')
        catalog = CATALOG['parse'](data)
        self.assertEqual([(e['id'], e['openwrt']) for e in catalog['extensions']],
                         [('alpha', '25.12.6'), ('alpha', '26.06.0'), ('beta', '25.12.6')])
        self.assertEqual(data, CATALOG['build'](list(reversed(rows)), '2026-12-02'))   # stable bytes
        mine = CATALOG['select'](catalog, '25.12.6', 'aarch64_generic', 'ums9620')
        self.assertEqual({k: v['version'] for k, v in mine.items()}, {'alpha': '1.0-1'})
        pro = CATALOG['select'](catalog, '25.12.6', 'aarch64_generic', 'ums9632')
        self.assertEqual(sorted(pro), ['alpha', 'beta'])
        self.assertEqual(CATALOG['select'](catalog, '25.12.6', 'x86_64', 'ums9632'), {})

    def test_fields_are_checked(self):
        cases = {
            'file name': entry(file='other.fusion-ext.zip'),
            'path': entry(file='../alpha-1.0-1.fusion-ext.zip'),
            'id': entry(id='Alpha', file='Alpha-1.0-1.fusion-ext.zip'),
            'version': entry(version='1.0 beta', file='alpha-1.0 beta.fusion-ext.zip'),
            'sha256': entry(sha256='A' * 64),
            'bytes': entry(bytes=True),
            'payload': entry(payload_bytes=0),
            'platforms': entry(platforms=[]),
            'description': entry(description={'en': 'only English'}),
            'sources': entry(sources=[{'name': 'a', 'url': 'u'}]),
            'group': entry(group='Proxy!'),
            'min_system': entry(min_system='1.4.0'),
            'min_system type': entry(min_system=14),
            'min_system length': entry(min_system='fusion-1.4.0-' + 'a' * 60),
        }
        for label, row in cases.items():
            with self.subTest(label), self.assertRaises(ValueError):
                CATALOG['build']([row], '2026-12-02')
        with self.assertRaisesRegex(ValueError, 'more than one group'):
            CATALOG['build']([entry(), entry(openwrt='26.06.0', version='2.0-1', group='dns',
                                              file='alpha-2.0-1.fusion-ext.zip')], '2026-12-02')
        with self.assertRaisesRegex(ValueError, 'lists alpha for OpenWrt 25.12.6'):
            CATALOG['build']([entry(), entry(version='2.0-1', file='alpha-2.0-1.fusion-ext.zip')], '2026-12-02')
        good = json.loads(CATALOG['build']([entry()], '2026-12-02'))
        for change, message in (({'kind': 'mu300-fusion-index'}, 'not a Fusion extension catalog'),
                                ({'format': 2}, 'newer updater'), ({'published': '2 Dec'}, 'YYYY-MM-DD')):
            with self.subTest(change), self.assertRaisesRegex(ValueError, message):
                CATALOG['parse'](json.dumps({**good, **change}).encode())
        with self.assertRaisesRegex(ValueError, 'not signed'):
            CATALOG['load'](json.dumps(good).encode(), None, '', SIGNATURE['verify'])

    def test_min_system_is_optional_and_unknown_fields_are_ignored(self):
        plain = CATALOG['build']([entry()], '2026-12-02')
        self.assertNotIn(b'min_system', plain)
        listed = CATALOG['parse'](CATALOG['build']([entry(min_system='fusion-1.4.0')], '2026-12-02'))
        self.assertEqual(listed['extensions'][0]['min_system'], 'fusion-1.4.0')
        # an older system still lists it (and says that it needs a newer one); readers up to fusion-1.3.3 skip a field
        # they do not know, as this one does
        self.assertEqual(list(CATALOG['select'](listed, '25.12.6', 'aarch64_generic', 'ums9620')), ['alpha'])
        CATALOG['build']([entry(later='field')], '2026-12-02')

    def test_names_and_namespaces(self):
        extension = runpy.run_path(str(BACKEND / 'extension.py'))
        self.assertEqual(CATALOG['file_name']('alpha', '1.0-1'), 'alpha-1.0-1' + extension['SUFFIX'])
        self.assertEqual(CATALOG['NAMESPACE'], 'mu300-fusion-extensions')
        self.assertNotEqual(CATALOG['NAMESPACE'], extension['NAMESPACE'])
        listed = SIGNATURE['allowed_signers']((BACKEND / 'fusion-signers').read_text(encoding='utf-8'))
        for _, options, _ in listed:
            self.assertIn(CATALOG['NAMESPACE'], options['namespaces'].split(','))
        descriptions = json.loads((TOP / 'openwrt/extensions/catalog-descriptions.json').read_text(encoding='utf-8'))
        recipes = {json.loads(p.read_text(encoding='utf-8'))['id']: p for p in (TOP / 'openwrt/extensions').glob('*/recipe.json')}
        self.assertEqual(sorted(descriptions), sorted(recipes))
        for ident, text in descriptions.items():
            self.assertEqual(sorted(text), ['en', 'zh'], ident)
            self.assertEqual(text['en'], json.loads(recipes[ident].read_text(encoding='utf-8'))['description'])


class Directory(unittest.TestCase):
    """A release directory, a test release key, synthetic packages and the catalog signed with that key."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='test-fusion-extensions-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.key = keygen(self.root / 'release-key')
        self.signers = ('fusion-test namespaces="mu300-fusion-extension,mu300-fusion-extensions" '
                        + public_line(self.key) + '\n')
        self.descriptions = self.root / 'descriptions.json'
        self.descriptions.write_text(json.dumps(DESCRIPTIONS, ensure_ascii=False), encoding='utf-8')
        self.out = self.root / 'extensions'
        self.out.mkdir()

    def package(self, ident='alpha', version='1.0-1', key=True, **over):
        return build(self.out, ident, version=version, key=self.key if key else None,
                     filename=CATALOG['file_name'](ident, version), **over)

    def index(self, namespace='mu300-fusion-extensions', key=None):
        target = RELEASE['write_extensions_index'](self.out, '2026-12-02', self.descriptions, self.signers)
        ssh_sign(key or self.key, namespace, target)
        return target


@unittest.skipUnless(shutil.which('ssh-keygen'), 'needs OpenSSH ssh-keygen')
class Release(Directory):
    def test_index_sign_and_check(self):
        alpha, beta = self.package(), self.package('beta', group=None)
        self.index()
        catalog, signer = RELEASE['check_extensions'](self.out, self.signers)
        self.assertEqual(signer, 'fusion-test')
        rows = {e['id']: e for e in catalog['extensions']}
        self.assertEqual(sorted(rows), ['alpha', 'beta'])
        self.assertEqual((rows['alpha']['bytes'], rows['alpha']['description']['zh'], rows['beta']['group']),
                         (alpha.stat().st_size, '甲扩展', None))
        self.assertEqual(rows['alpha']['sha256'], RELEASE['digest'](alpha))
        self.assertEqual(rows['alpha']['sources'], [{'name': 'alpha', 'url': 'https://example.invalid/alpha',
                                                     'license': 'MIT'}])
        # the command line, against the repository's signers: a test key is not a release key
        out = io.StringIO()
        with contextlib.redirect_stderr(out), self.assertRaises(SystemExit):
            RELEASE['main'](['extensions-check', str(self.out)])
        self.assertIn('not an allowed Fusion release key', out.getvalue())

    def test_min_system_comes_from_the_package(self):
        self.package()
        self.package('beta', group=None, min_system='fusion-1.4.0')
        target = self.index()
        rows = {e['id']: e for e in json.loads(target.read_text(encoding='utf-8'))['extensions']}
        self.assertNotIn('min_system', rows['alpha'])
        self.assertEqual(rows['beta']['min_system'], 'fusion-1.4.0')
        RELEASE['check_extensions'](self.out, self.signers)
        # a catalog that says something else about the package does not pass the check
        for change in ({'min_system': 'fusion-1.5.0'}, {'min_system': None}):
            catalog = json.loads(target.read_text(encoding='utf-8'))
            (row,) = [e for e in catalog['extensions'] if e['id'] == 'beta']
            row.update(change)
            changed = self.root / 'changed'
            shutil.copytree(self.out, changed)
            (changed / target.name).write_text(json.dumps(catalog), encoding='utf-8')
            ssh_sign(self.key, 'mu300-fusion-extensions', changed / target.name)
            with self.subTest(change), self.assertRaises(ValueError):
                RELEASE['check_extensions'](changed, self.signers)
            shutil.rmtree(changed)

    def test_unsigned_misnamed_or_undescribed_packages_are_not_indexed(self):
        self.package(key=False)
        with self.assertRaisesRegex(Exception, 'is not signed'):
            self.index()
        for path in self.out.iterdir():
            path.unlink()
        build(self.out, 'alpha', key=self.key, filename='alpha.fusion-ext.zip')
        with self.assertRaisesRegex(ValueError, 'must be named alpha-1.0-1.fusion-ext.zip'):
            self.index()
        for path in self.out.iterdir():
            path.unlink()
        self.package('gamma')
        with self.assertRaisesRegex(ValueError, 'No Chinese and English description of gamma'):
            self.index()
        empty = self.root / 'empty'
        empty.mkdir()
        with self.assertRaisesRegex(ValueError, 'No signed extension packages'):
            RELEASE['write_extensions_index'](empty, '2026-12-02', self.descriptions, self.signers)

    def test_check_refuses_what_does_not_match(self):
        self.package()
        target = self.index(namespace='mu300-fusion-index')
        with self.assertRaisesRegex(ValueError, 'another purpose'):
            RELEASE['check_extensions'](self.out, self.signers)
        ssh_sign(self.key, 'mu300-fusion-extensions', target)
        RELEASE['check_extensions'](self.out, self.signers)
        self.package('beta', group=None)
        with self.assertRaisesRegex(ValueError, 'does not list: beta-1.0-1.fusion-ext.zip'):
            RELEASE['check_extensions'](self.out, self.signers)
        (self.out / 'beta-1.0-1.fusion-ext.zip').unlink()
        self.package(description='rebuilt with the same name')
        with self.assertRaisesRegex(ValueError, 'differs from the size or SHA-256 in the catalog'):
            RELEASE['check_extensions'](self.out, self.signers)
        (self.out / 'alpha-1.0-1.fusion-ext.zip').unlink()
        with self.assertRaisesRegex(ValueError, 'missing: alpha-1.0-1.fusion-ext.zip'):
            RELEASE['check_extensions'](self.out, self.signers)
        with self.assertRaisesRegex(ValueError, 'already exists'):
            RELEASE['write_extensions_index'](self.out, '2026-12-02', self.descriptions, self.signers)

    def test_publish_uploads_new_packages_first_and_never_replaces_one(self):
        self.package()
        self.package('beta', group=None)
        self.index()
        catalog, _ = RELEASE['check_extensions'](self.out, self.signers)
        index = [str(self.out / 'fusion-extensions.json'), str(self.out / 'fusion-extensions.json.sig')]
        alpha, beta = str(self.out / 'alpha-1.0-1.fusion-ext.zip'), str(self.out / 'beta-1.0-1.fusion-ext.zip')
        first = RELEASE['extensions_commands'](self.out, catalog, 'owner/repo', None)
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0][:6], ['gh', 'release', 'create', 'extensions', '--repo', 'owner/repo'])
        self.assertIn('--latest=false', first[0])
        self.assertEqual(first[0][-4:], [alpha, beta] + index)
        sizes = {e['file']: e['bytes'] for e in catalog['extensions']}
        later = RELEASE['extensions_commands'](self.out, catalog, 'owner/repo',
                                               {'alpha-1.0-1.fusion-ext.zip': sizes['alpha-1.0-1.fusion-ext.zip'],
                                                'fusion-extensions.json': 1})
        self.assertEqual(later, [['gh', 'release', 'upload', 'extensions', '--repo', 'owner/repo', beta],
                                 ['gh', 'release', 'upload', 'extensions', '--repo', 'owner/repo', '--clobber'] + index])
        with self.assertRaisesRegex(ValueError, 'already published with another size'):
            RELEASE['extensions_commands'](self.out, catalog, 'owner/repo', {'alpha-1.0-1.fusion-ext.zip': 1})
        # without --yes nothing is run but the release query
        calls = []

        def gh(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(command, 1, '', 'release not found')
        out = io.StringIO()
        with patch.dict(RELEASE['main'].__globals__, {'SIGNERS_FILE': self.root / 'signers'}), \
                patch.object(subprocess, 'run', side_effect=gh), contextlib.redirect_stdout(out):
            (self.root / 'signers').write_text(self.signers)
            self.assertEqual(RELEASE['main'](['extensions-publish', str(self.out), '--repo', 'owner/repo']), 0)
        self.assertEqual(calls, [['gh', 'release', 'view', 'extensions', '--repo', 'owner/repo', '--json', 'assets']])
        self.assertIn('Would run (add --yes to publish):', out.getvalue())
        self.assertIn('gh release create extensions --repo owner/repo --latest=false', out.getvalue())


@unittest.skipUnless(shutil.which('ssh-keygen'), 'needs OpenSSH ssh-keygen')
class Bundle(Directory):
    """The extension bundle: the signed catalog of a checked release directory and every package it lists, in one
    file mu300-ext reads (flat, stored, no ZIP64), with no signature of its own."""

    def release(self):
        self.package()
        self.package('beta', group=None)
        self.index()
        return RELEASE['write_extensions_bundle'](self.out, signers=self.signers)

    def test_written_from_a_checked_directory_and_checked_on_its_own(self):
        path = self.release()
        self.assertEqual(path, self.out / 'fusion-extensions-bundle.zip')
        with zipfile.ZipFile(path) as z:
            self.assertEqual(z.namelist(), ['fusion-extensions.json', 'fusion-extensions.json.sig',
                                            'alpha-1.0-1.fusion-ext.zip', 'beta-1.0-1.fusion-ext.zip'])
            self.assertEqual({i.compress_type for i in z.infolist()}, {zipfile.ZIP_STORED})
            self.assertEqual({i.date_time for i in z.infolist()}, {(2026, 12, 2, 0, 0, 0)})
            self.assertEqual(z.read('fusion-extensions.json'), (self.out / 'fusion-extensions.json').read_bytes())
            self.assertEqual(z.read('alpha-1.0-1.fusion-ext.zip'), (self.out / 'alpha-1.0-1.fusion-ext.zip').read_bytes())
        catalog, signer = RELEASE['check_extensions_bundle'](path, self.signers)
        self.assertEqual((signer, sorted(e['id'] for e in catalog['extensions'])), ('fusion-test', ['alpha', 'beta']))
        self.assertEqual(CATALOG['read_bundle'](path, self.signers, SIGNATURE['verify'])[0], catalog)
        # the same release gives the same bytes; nothing is overwritten
        again = RELEASE['write_extensions_bundle'](self.out, self.root / 'again.zip', signers=self.signers)
        self.assertEqual(again.read_bytes(), path.read_bytes())
        with self.assertRaisesRegex(ValueError, 'already exists'):
            RELEASE['write_extensions_bundle'](self.out, signers=self.signers)
        # the directory check covers it, and publishing replaces it with the catalog
        RELEASE['check_extensions'](self.out, self.signers)
        commands = RELEASE['extensions_commands'](self.out, catalog, 'owner/repo', {})
        self.assertEqual(commands[-1][-4:], ['--clobber', str(self.out / 'fusion-extensions.json'),
                                             str(self.out / 'fusion-extensions.json.sig'), str(path)])
        self.assertNotIn(str(path), commands[0])

    def test_a_bundle_of_another_catalog_stops_the_release(self):
        path = self.release()
        for name in ('fusion-extensions.json', 'fusion-extensions.json.sig'):
            (self.out / name).unlink()
        self.package('gamma', group=None, version='1.0-2', description='a later build')
        descriptions = dict(DESCRIPTIONS, gamma={'zh': '丙扩展', 'en': 'Gamma extension'})
        self.descriptions.write_text(json.dumps(descriptions, ensure_ascii=False), encoding='utf-8')
        self.index()
        with self.assertRaisesRegex(ValueError, 'holds another catalog'):
            RELEASE['check_extensions'](self.out, self.signers)
        path.unlink()
        self.assertEqual(sorted(e['file'] for e in RELEASE['check_extensions'](self.out, self.signers)[0]['extensions']),
                         ['alpha-1.0-1.fusion-ext.zip', 'beta-1.0-1.fusion-ext.zip', 'gamma-1.0-2.fusion-ext.zip'])

    def test_what_mu300_ext_cannot_read_or_the_catalog_does_not_list_is_refused(self):
        path = self.release()
        with zipfile.ZipFile(path) as z:
            members = [(i.filename, z.read(i)) for i in z.infolist()]

        def rewrite(change, compress=zipfile.ZIP_STORED):
            items = [list(m) for m in members]
            change(items)
            target = self.root / 'changed.zip'
            target.unlink(missing_ok=True)
            with zipfile.ZipFile(target, 'w') as z:
                for name, data in items:
                    info = name if isinstance(name, zipfile.ZipInfo) else zipfile.ZipInfo(name, (2026, 12, 2, 0, 0, 0))
                    if not isinstance(name, zipfile.ZipInfo):
                        info.compress_type = compress
                    z.writestr(info, data)
            return target

        def symlink(items):
            info = zipfile.ZipInfo('link', (2026, 12, 2, 0, 0, 0))
            info.external_attr = 0o120777 << 16
            items.append([info, b'/etc/shadow'])
        cases = {
            'tampered': (lambda m: m[2].__setitem__(1, m[2][1][:-1] + bytes([m[2][1][-1] ^ 1])), 'differs from the size or SHA-256'),
            'unlisted': (lambda m: m.append(['notes.txt', b'x']), 'does not list: notes.txt'),
            'missing': (lambda m: m.pop(3), 'missing: beta-1.0-1.fusion-ext.zip'),
            'nested': (lambda m: m.append(['more/x.zip', b'x']), 'Unexpected entry'),
            'directory': (lambda m: m.append(['docs/', b'']), 'Unexpected entry'),
            'case twin': (lambda m: m.append(['ALPHA-1.0-1.fusion-ext.zip', b'x']), 'Unexpected entry'),
            'symlink': (symlink, 'Unsupported entry'),
            'unsigned': (lambda m: m.pop(1), 'has no fusion-extensions.json.sig'),
            'not a signature': (lambda m: m[1].__setitem__(1, b'-----BEGIN SSH SIGNATURE-----\nAAAA\n-----END SSH SIGNATURE-----\n'), ''),
        }
        for label, (change, message) in cases.items():
            with self.subTest(label), self.assertRaisesRegex(ValueError, message):
                CATALOG['read_bundle'](rewrite(change), self.signers, SIGNATURE['verify'])
        with self.subTest('bzip2'), self.assertRaisesRegex(ValueError, 'Unsupported entry'):
            CATALOG['read_bundle'](rewrite(lambda m: None, zipfile.ZIP_BZIP2), self.signers, SIGNATURE['verify'])
        # a catalog signed for another purpose is not a bundle catalog
        index = self.out / 'fusion-extensions.json'
        ssh_sign(self.key, 'mu300-fusion-index', index)
        resigned = rewrite(lambda m: m[1].__setitem__(1, Path(str(index) + '.sig').read_bytes()))
        with self.assertRaisesRegex(ValueError, 'another purpose'):
            CATALOG['read_bundle'](resigned, self.signers, SIGNATURE['verify'])
        with self.assertRaisesRegex(ValueError, 'not a ZIP'):
            (self.root / 'plain.zip').write_bytes(b'not an archive' * 10)
            CATALOG['read_bundle'](self.root / 'plain.zip', self.signers, SIGNATURE['verify'])

    def test_command_line(self):
        self.package()
        self.index()
        out = io.StringIO()
        with patch.dict(RELEASE['main'].__globals__, {'SIGNERS_FILE': self.root / 'signers'}), contextlib.redirect_stdout(out):
            (self.root / 'signers').write_text(self.signers)
            self.assertEqual(RELEASE['main'](['extensions-bundle', str(self.out)]), 0)
            self.assertEqual(RELEASE['main'](['extensions-bundle-check', str(self.out / 'fusion-extensions-bundle.zip')]), 0)
            self.assertEqual(RELEASE['main'](['extensions-check', str(self.out)]), 0)
        lines = out.getvalue().splitlines()
        self.assertEqual(lines[0], str(self.out / 'fusion-extensions-bundle.zip'))
        self.assertEqual(lines[1], 'fusion-extensions-bundle.zip: extensions 2026-12-02, catalog signed by fusion-test; '
                                   'alpha 1.0-1 (OpenWrt 25.12.6)')
        self.assertTrue(lines[2].endswith('; fusion-extensions-bundle.zip holds them'), lines[2])
        # against the repository's signers a test key is no release key: nothing is written
        err = io.StringIO()
        (self.out / 'fusion-extensions-bundle.zip').unlink()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
            RELEASE['main'](['extensions-bundle', str(self.out)])
        self.assertIn('not an allowed Fusion release key', err.getvalue())
        self.assertFalse((self.out / 'fusion-extensions-bundle.zip').exists())


@unittest.skipUnless(shutil.which('ssh-keygen'), 'needs OpenSSH ssh-keygen')
class SignPackage(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='test-fusion-sign-ext-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.key = keygen(self.root / 'release-key')
        self.signers = self.root / 'signers'
        self.signers.write_text('fusion-test namespaces="mu300-fusion-extension" ' + public_line(self.key) + '\n')
        self.globals = patch.dict(SIGN['extension_attach'].__globals__, {'SIGNERS_FILE': self.signers})
        self.globals.start()
        self.addCleanup(self.globals.stop)

    def test_extract_sign_attach(self):
        extension = runpy.run_path(str(BACKEND / 'extension.py'))
        package = build(self.root, 'alpha', packages=[('alpha', '1.0-r1'), ('alpha-lib', '2.0-r1')])
        manifest = SIGN['extension_extract'](package, self.root / 'sign')
        signature = ssh_sign(self.key, 'mu300-fusion-extension', manifest)
        output, signer = SIGN['extension_attach'](package, signature, self.root / 'out' / package.name)
        self.assertEqual(signer, 'fusion-test')
        signed, plain = extension['load_extension'](output), extension['load_extension'](package)
        self.assertEqual((signed.manifest_sha256, signed.packages), (plain.manifest_sha256, plain.packages))
        self.assertEqual(extension['check_origin'](signed, self.signers.read_text(), SIGNATURE['verify']), 'fusion-test')
        import zipfile
        with zipfile.ZipFile(output) as z:
            self.assertEqual(z.namelist()[:2], ['extension.json', 'extension.json.sig'])
            self.assertEqual({i.filename: i.compress_type for i in z.infolist() if i.filename.endswith('.apk')},
                             {'apk/alpha-1.0-r1.apk': zipfile.ZIP_STORED, 'apk/alpha-lib-2.0-r1.apk': zipfile.ZIP_STORED})
        # nothing is overwritten, a signed package is not signed again, a wrong signature is refused
        with self.assertRaisesRegex(ValueError, 'will not be overwritten'):
            SIGN['extension_attach'](package, signature, output)
        with self.assertRaisesRegex(ValueError, 'already signed'):
            SIGN['extension_extract'](output, self.root / 'again')
        other = ssh_sign(self.key, 'mu300-fusion-bundle', self.root / 'sign/extension.json')
        with self.assertRaisesRegex(ValueError, 'another purpose'):
            SIGN['extension_attach'](package, other, self.root / 'out2' / package.name)
        self.assertFalse((self.root / 'out2' / package.name).exists())


if __name__ == '__main__':
    unittest.main()
