"""mu300-ext, the on-device extension installer: the real ucode tool and busybox unzip in the target OpenWrt image,
with a fake apk on PATH (tests/fixtures/fake-apk) that models the container's package database and world file.

    MU300_TEST_RUNTIME_IMAGE=localhost/u30pro-rootfs:25.12.6 \
    MU300_TEST_BUSYBOX=<registered inputs>/busybox python3 -m unittest tests.test_mu300_ext

MU300_TEST_BUSYBOX is the full static busybox the images ship as /opt/mu300/bin/busybox (tools/build-release.py
requires it as the input `busybox`); the runtime image's own busybox has no unzip. Signed packages are verified by
fusion-update's helper with python3: the Signed tests need an image that has it (an image's own root filesystem,
e.g. `podman import` of a release's mu300-openwrt.tar.gz) and OpenSSH's ssh-keygen on the host; they are skipped
otherwise. With MU300_TEST_EXTENSIONS (a directory of built *.fusion-ext.zip) and MU300_TEST_DEFAULT_ROOTFS (the
default image's mu300-openwrt.tar.gz), RealPackages also runs `mu300-ext check` with the real apk against the
default image's package database, and RealReinstall installs, removes and reinstalls each package with the real apk
around edited configuration. The checks are those of installer/backend/extension.py; Parity holds both to the same
verdict and wording.
"""
import hashlib
import io
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import uuid
import zipfile

TOP = Path(__file__).resolve().parents[1]
TOOL = TOP / 'openwrt/overlay/opt/mu300/bin/mu300-ext'
FAKE_APK = TOP / 'tests/fixtures/fake-apk'
HELPER = TOP / 'rootfs/overlay/opt/mu300/lib/fusion-update/fusion_update.py'
sys.path.insert(0, str(TOP / 'installer'))
from backend import extension as extlib  # noqa: E402
from backend import fusion_signature  # noqa: E402
CATALOG = runpy.run_path(str(TOP / 'installer/backend/fusion_extensions.py'))
STAGE = runpy.run_path(str(TOP / 'tools/stage-fusion-update.py'))

IMAGE = os.environ.get('MU300_TEST_RUNTIME_IMAGE')
BUSYBOX = os.environ.get('MU300_TEST_BUSYBOX')
REASON = 'set MU300_TEST_RUNTIME_IMAGE (target ucode/apk image) and MU300_TEST_BUSYBOX (full busybox with unzip)'
STORE = os.environ.get('MU300_TEST_PACKAGE_DIR')  # optional: a host directory the engine can mount (default: tmp)
DIR = '/etc/mu300/extensions'
KEPT = DIR + '/packages'


def apk_bytes(name, version):
    return ('synthetic %s %s apk\n' % (name, version)).encode() * 40


def keygen(path):
    subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', 'test', '-f', str(path)],
                   check=True, stdout=subprocess.DEVNULL)
    return path


def public_line(key):
    return ' '.join(Path(str(key) + '.pub').read_text().split()[:2])


def ssh_sign(key, data, namespace=extlib.NAMESPACE):
    """The armored signature `ssh-keygen -Y sign` makes of `data`."""
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / 'extension.json'
        target.write_bytes(data)
        subprocess.run(['ssh-keygen', '-q', '-Y', 'sign', '-f', str(key), '-n', namespace, str(target)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return Path(str(target) + '.sig').read_bytes()


def manifest(ident, packages, group='proxy', **over):
    data = {
        'format': 1, 'id': ident, 'name': ident.title(), 'version': '1.0-1', 'description': 'test extension',
        'group': group, 'openwrt': '25.12.6', 'arch': 'aarch64_generic', 'platforms': ['ums9620', 'ums9632'],
        'packages': [{'file': 'apk/%s-%s.apk' % nv, 'sha256': hashlib.sha256(apk_bytes(*nv)).hexdigest(),
                      'bytes': len(apk_bytes(*nv))} for nv in packages],
        'world': [packages[0][0]],
        'sources': [{'name': ident, 'url': 'https://example.invalid/' + ident, 'commit': 'a' * 40, 'license': 'MIT'}],
    }
    if group is None:
        del data['group']
    data.update(over)
    return data


def build(directory, ident='alpha', packages=None, group='proxy', mutate=None, raw=None, filename=None, key=None,
          namespace=extlib.NAMESPACE, **over):
    """Write <ident>.fusion-ext.zip like tools/build-extension.py (stored APKs, deflated text), signed with `key`
    (an ssh-keygen private key file) when given. `mutate(members)` edits the [(ZipInfo|name, bytes)] list after
    signing; `raw(path)` rewrites the finished file."""
    packages = packages or [(ident, '1.0-r1')]
    data = manifest(ident, packages, group, **over)
    members = [('extension.json', (json.dumps(data, indent=2) + '\n').encode())]
    members += [('apk/%s-%s.apk' % nv, apk_bytes(*nv)) for nv in packages]
    members += [('LICENSES/%s.txt' % ident, b'MIT License')]
    if key:
        members.insert(1, (extlib.SIGNATURE, ssh_sign(key, members[0][1], namespace)))
    if mutate:
        mutate(members)
    path = Path(directory) / (filename or ident + '.fusion-ext.zip')
    with zipfile.ZipFile(path, 'w') as z:
        for item, content in members:
            info = item if isinstance(item, zipfile.ZipInfo) else zipfile.ZipInfo(item, (2026, 1, 1, 0, 0, 0))
            if not isinstance(item, zipfile.ZipInfo):
                info.compress_type = zipfile.ZIP_STORED if info.filename.endswith('.apk') else zipfile.ZIP_DEFLATED
                info.external_attr = 0o644 << 16
            z.writestr(info, content)
    if raw:
        raw(path)
    return path


def catalog_entry(path):
    """The extension catalog's entry of a built package, as tools/fusion-release.py writes it."""
    ext = extlib.load_extension(path)
    return {'id': ext.id, 'name': ext.name, 'group': ext.group, 'version': ext.version, 'openwrt': ext.openwrt,
            'arch': ext.arch, 'platforms': list(ext.platforms), 'file': Path(path).name, 'bytes': Path(path).stat().st_size,
            'sha256': hashlib.sha256(Path(path).read_bytes()).hexdigest(), 'manifest_sha256': ext.manifest_sha256,
            'payload_bytes': ext.payload_bytes, 'description': {'zh': ext.name + ' 说明', 'en': ext.description},
            'sources': [{'name': s['name'], 'url': s['url'], 'license': s['license']} for s in ext.sources],
            **({'min_system': ext.min_system} if ext.min_system else {})}


def write_bundle(path, members):
    """A ZIP of [(name or ZipInfo, bytes)], every member stored (the layout fusion_extensions.write_bundle writes)."""
    Path(path).unlink(missing_ok=True)
    with zipfile.ZipFile(path, 'w') as z:
        for item, content in members:
            info = item if isinstance(item, zipfile.ZipInfo) else zipfile.ZipInfo(item, (2026, 12, 10, 0, 0, 0))
            if not isinstance(item, zipfile.ZipInfo):
                info.external_attr = 0o644 << 16
            z.writestr(info, content)
    return Path(path)


def bundle(directory, packages, key, namespace=CATALOG['NAMESPACE'], mutate=None, name=CATALOG['BUNDLE_FILE']):
    """An extension bundle of the built PACKAGES (named <id>-<version>.fusion-ext.zip), its catalog signed with KEY.
    `mutate(members)` edits the [(name, bytes)] member list before it is written."""
    data = CATALOG['build']([catalog_entry(p) for p in packages], '2026-12-10')
    members = [(CATALOG['CATALOG_FILE'], data), (CATALOG['SIGNATURE_FILE'], ssh_sign(key, data, namespace))]
    members += [(Path(p).name, Path(p).read_bytes()) for p in sorted(packages, key=lambda p: Path(p).name)]
    if mutate:
        mutate(members)
        return write_bundle(Path(directory) / name, members)
    target = Path(directory) / name
    target.unlink(missing_ok=True)
    CATALOG['write_bundle'](target, data, members[1][1].decode('ascii'), {Path(p).name: p for p in packages})
    return target


def engine(*args, **kwargs):
    return subprocess.run(['docker', *args], **kwargs)


class Container(unittest.TestCase):
    """One disposable target container per class; every test starts from the same database and no records."""
    mounts = ()

    @classmethod
    def setUpClass(cls):
        cls.host = Path(tempfile.mkdtemp(prefix='mu300-ext-', dir=STORE))
        cls.name = 'mu300-ext-' + uuid.uuid4().hex[:8]
        fake = cls.host / 'fake-bin'
        fake.mkdir()
        (fake / 'apk').write_bytes(FAKE_APK.read_bytes())
        (fake / 'apk').chmod(0o755)
        (cls.host / 'pkgs').mkdir()
        # fusion-update's helper as the image stages it (tools/stage-fusion-update.py), with a test release key
        helper = cls.host / 'helper'
        helper.mkdir()
        shutil.copyfile(HELPER, helper / HELPER.name)
        for name in STAGE['MODULES']:
            if name.endswith('.py'):
                shutil.copyfile(TOP / 'installer/backend' / name, helper / name)
        cls.key = cls.other_key = None
        signers = '# test only\n'
        if shutil.which('ssh-keygen'):
            cls.key, cls.other_key = keygen(cls.host / 'release-key'), keygen(cls.host / 'other-key')
            signers += 'fusion-test namespaces="mu300-fusion-bundle,%s,%s" %s\n' % (
                extlib.NAMESPACE, CATALOG['NAMESPACE'], public_line(cls.key))
        (helper / 'fusion-signers').write_text(signers)
        cls.signers = signers
        engine('run', '-d', '--pull=never', '--platform', 'linux/arm64', '--network', 'none', '--name', cls.name,
               '-v', '%s:/opt/mu300/bin/mu300-ext:ro' % TOOL, '-v', '%s:/opt/mu300/bin/busybox:ro' % BUSYBOX,
               '-v', '%s:/opt/mu300/lib/fusion-update:ro' % helper,
               '-v', '%s:/fake-bin:ro' % fake, '-v', '%s:/pkgs' % (cls.host / 'pkgs'), *cls.mounts,
               IMAGE, 'sleep', '3600', check=True, stdout=subprocess.DEVNULL)
        cls.python = cls.sh('command -v python3', check=False).returncode == 0
        cls.sh('cp /lib/apk/db/installed /root/installed.orig && cp /etc/apk/world /root/world.orig')

    @classmethod
    def tearDownClass(cls):
        engine('kill', cls.name, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        engine('rm', '-f', cls.name, check=False, stdout=subprocess.DEVNULL)
        subprocess.run(['rm', '-rf', str(cls.host)], check=False)

    @classmethod
    def sh(cls, script, check=True):
        r = engine('exec', cls.name, 'sh', '-c', script, capture_output=True, text=True, timeout=120)
        if check and r.returncode:
            raise AssertionError('container: %s\n%s%s' % (script, r.stdout, r.stderr))
        return r

    def setUp(self):
        self.sh('rm -rf /etc/mu300 /fake /var/lock/mu300-ext.lock /tmp/mu300-ext-* /pkgs/* && '
                'cp /root/installed.orig /lib/apk/db/installed && cp /root/world.orig /etc/apk/world && '
                'mkdir -p /fake/state')

    def package(self, *args, **kwargs):
        return build(self.host / 'pkgs', *args, **kwargs)

    def ext(self, *args, apk=True, unsigned=True):
        """Run mu300-ext; install and check get --allow-unsigned unless `unsigned` is False."""
        env = ['-e', 'PATH=/fake-bin:/usr/sbin:/usr/bin:/sbin:/bin'] if apk else []
        if unsigned and args and args[0] in ('install', 'check'):
            args = (args[0], '--allow-unsigned', *args[1:])
        return engine('exec', *env, self.name, 'ucode', '/opt/mu300/bin/mu300-ext', *args,
                      capture_output=True, text=True, timeout=600)

    def kept(self, ident):
        """SHA-256 of the kept copy of an installed extension, or None."""
        r = self.sh('sha256sum %s/%s.fusion-ext.zip' % (KEPT, ident), check=False)
        return r.stdout.split()[0] if r.returncode == 0 else None

    def read(self, path):
        r = self.sh('cat ' + path, check=False)
        return r.stdout if r.returncode == 0 else None

    def record(self, ident):
        text = self.read('%s/%s.json' % (DIR, ident))
        return json.loads(text) if text is not None else None

    def calls(self):
        return [line.split() for line in (self.read('/fake/state/calls') or '').splitlines()]

    def installed(self):
        found, name = {}, None
        for line in self.read('/lib/apk/db/installed').splitlines():
            if line.startswith('P:'):
                name = line[2:]
            elif line.startswith('V:') and name:
                found[name] = line[2:]
                name = None
        return found

    def world(self):
        return sorted(self.read('/etc/apk/world').split())

    def mode(self, value):
        self.sh('echo %s > /fake/state/mode' % value)

    def preinstall(self, name, version):
        self.sh("printf 'P:%s\\nV:%s\\n\\n' >> /lib/apk/db/installed && echo %s >> /etc/apk/world" % (name, version, name))

    def assertUnchanged(self):
        self.assertEqual(self.read('/lib/apk/db/installed'), self.read('/root/installed.orig'))
        self.assertEqual(self.world(), sorted(self.read('/root/world.orig').split()))
        self.assertIsNone(self.read(DIR + '/.transaction.json'))


@unittest.skipUnless(IMAGE and BUSYBOX, REASON)
class Install(Container):
    def test_good_package_is_installed_recorded_listed_and_removed(self):
        path = self.package(packages=[('alpha', '1.0-r1'), ('alpha-lib', '2.1-r3')])
        r = self.ext('install', '/pkgs/' + path.name)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('Installed / 已安装: Alpha 1.0-1', r.stdout)
        self.assertIn('integrity was checked, the origin was not', r.stdout)
        expected = extlib.load_extension(path)
        rec = self.record('alpha')
        self.assertEqual({k: rec[k] for k in ('id', 'version', 'manifest_sha256', 'group', 'name')},
                         {**expected.record(), 'group': 'proxy', 'name': 'Alpha'})
        self.assertEqual(rec['packages'], ['alpha', 'alpha-lib'])
        self.assertEqual(rec['world'], ['alpha'])
        self.assertEqual({k: v for k, v in self.installed().items() if k.startswith('alpha')},
                         {'alpha': '1.0-r1', 'alpha-lib': '2.1-r3'})
        self.assertIsNone(self.read(DIR + '/.transaction.json'))
        # one simulation, then one add; both offline, without the configured repositories, with only the package
        calls = self.calls()
        self.assertEqual([c[c.index('add') - 1:c.index('add') + 1] for c in calls],
                         [['--simulate', 'add'], ['--allow-untrusted', 'add']])
        for c in calls:
            self.assertIn('--no-network', c)
            self.assertEqual(c[c.index('--repositories-file') + 1], '/dev/null')
            self.assertEqual(sorted(a.rsplit('/', 1)[-1] for a in c if a.endswith('.apk')),
                             ['alpha-1.0-r1.apk', 'alpha-lib-2.1-r3.apk'])
            self.assertIn('alpha', c[c.index('add') + 1:])
        self.assertFalse(self.sh('ls -d /tmp/mu300-ext-* 2>/dev/null', check=False).stdout.strip())
        # the package itself is kept for updates and full system updates; the record names no signer
        self.assertEqual(self.kept('alpha'), hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(self.sh('ls -A %s' % KEPT).stdout.split(), ['alpha.fusion-ext.zip'])
        self.assertIsNone(rec['signer'])
        listing = self.ext('list')
        self.assertIn('alpha\t1.0-1\tAlpha\tgroup proxy\t2/2', listing.stdout)
        rows = json.loads(self.ext('list', '--json').stdout)
        self.assertEqual([(x['id'], x['present'], x['kept']) for x in rows], [('alpha', 2, True)])
        again = self.ext('install', '/pkgs/' + path.name)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn('Already installed', again.stdout)
        self.assertEqual(len(self.calls()), 2)
        r = self.ext('remove', 'alpha')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIsNone(self.record('alpha'))
        self.assertIsNone(self.kept('alpha'))
        self.assertUnchanged()
        dels = [c for c in self.calls() if 'del' in c]
        self.assertEqual(['--simulate' in c for c in dels], [True, False])
        for c in dels:
            self.assertEqual(sorted(c[c.index('del') + 1:]), ['alpha', 'alpha-lib'])
        self.assertIn('No extensions installed', self.ext('list').stdout)

    def test_check_changes_nothing(self):
        path = self.package()
        r = self.ext('check', '/pkgs/' + path.name)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('1 new packages', r.stdout)
        self.assertEqual(len(self.calls()), 1)
        self.assertIsNone(self.read(DIR))
        self.assertUnchanged()

    def test_tampered_apk_is_refused_before_apk_runs(self):
        def tamper(members):
            members[1] = (members[1][0], members[1][1][:-1] + b'X')
        path = self.package(mutate=tamper)
        r = self.ext('install', '/pkgs/' + path.name)
        self.assertEqual(r.returncode, 1)
        self.assertIn('SHA-256 of apk/alpha-1.0-r1.apk differs from the manifest', r.stderr)
        self.assertIn('与清单不一致', r.stderr)
        self.assertEqual(self.calls(), [])
        self.assertIsNone(self.record('alpha'))
        self.assertUnchanged()

    def test_wrong_platform_version_and_arch(self):
        cases = [({'platforms': ['ums9620']}, 'u30pro', 'Alpha supports ums9620, not this platform (ums9632)'),
                 ({'platforms': ['ums9632']}, None, 'Alpha supports ums9632, not this platform (ums9620)'),
                 ({'openwrt': '24.10.4'}, None, 'Alpha is built for OpenWrt 24.10.4, but this system is OpenWrt 25.12.6'),
                 ({'arch': 'x86_64'}, None, 'Alpha is built for x86_64, but this system uses aarch64_generic')]
        for over, marker, message in cases:
            with self.subTest(over=over, marker=marker):
                self.setUp()
                if marker:
                    self.sh('mkdir -p /etc/mu300 && echo %s > /etc/mu300/platform' % marker)
                path = self.package(**over)
                r = self.ext('install', '/pkgs/' + path.name)
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn(message, r.stderr)
                self.assertEqual(self.calls(), [])
                self.assertUnchanged()
        self.sh('mkdir -p /etc/mu300 && echo f50 > /etc/mu300/platform')
        r = self.ext('install', '/pkgs/' + self.package().name)
        self.assertIn('Unknown platform marker', r.stderr)
        self.sh('echo u30pro > /etc/mu300/platform')
        self.assertEqual(self.ext('install', '/pkgs/' + self.package().name).returncode, 0)

    def system(self, version):
        """The release this system says it is (None: it has no record)."""
        record = json.dumps({'private_version': version + '-r20261220.120000-gabcdef12-s12345678'}) if version else ''
        self.sh("mkdir -p /etc/mu300 && rm -f /etc/mu300/release.json && [ -z '%s' ] || echo '%s' > /etc/mu300/release.json" % (
            record, record))

    def test_a_package_may_need_a_newer_system(self):
        path = self.package(min_system='fusion-1.4.0')
        for version in ('fusion-1.3.3', 'fusion-1.4.0-rc1', 'fusion-0.10.0', None):
            with self.subTest(version):
                self.system(version)
                for command in ('check', 'install'):
                    r = self.ext(command, '/pkgs/' + path.name)
                    self.assertEqual(r.returncode, 1, r.stdout)
                    self.assertIn('Alpha needs system fusion-1.4.0 or newer, but this system is %s; update the system first'
                                  % (version or 'unknown'), r.stderr)
                    self.assertIn('请先升级系统', r.stderr)
                    # the shared reader refuses it in the same words
                    with self.assertRaises(extlib.ExtensionIncompatible) as refused:
                        extlib.check_system(extlib.load_extension(path), version)
                    self.assertIn(str(refused.exception), r.stderr)
                self.assertEqual(self.calls(), [])
                self.assertUnchanged()
        # a system whose record is damaged does not say which it is; a package that names no system does not mind
        self.sh('echo "{" > /etc/mu300/release.json')
        self.assertIn('but this system is unknown', self.ext('check', '/pkgs/' + path.name).stderr)
        self.assertEqual(self.ext('check', '/pkgs/' + self.package('beta').name).returncode, 0)
        for version in ('fusion-1.4.0', 'fusion-1.4.1-batch2', 'fusion-1.10.0', 'fusion-2.0.0'):
            with self.subTest(version):
                self.system(version)
                r = self.ext('check', '/pkgs/' + path.name)
                self.assertEqual(r.returncode, 0, r.stderr)
        # older records have only the image version; test builds are ordered by their names
        self.sh("echo '{\"image_version\": \"mu300-fusion-1.4.0-rc2-r20261220.120000-gabc\"}' > /etc/mu300/release.json")
        for wanted, code in (('fusion-1.4.0-rc1', 0), ('fusion-1.4.0-rc2', 0), ('fusion-1.4.0-rc3', 1), ('fusion-1.4.0', 1)):
            with self.subTest(wanted):
                r = self.ext('check', '/pkgs/' + self.package(min_system=wanted).name)
                self.assertEqual(r.returncode, code, r.stdout + r.stderr)

    def test_group_conflict_names_the_installed_extension(self):
        self.assertEqual(self.ext('install', '/pkgs/' + self.package('alpha').name).returncode, 0)
        r = self.ext('install', '/pkgs/' + self.package('beta').name)
        self.assertEqual(r.returncode, 1)
        self.assertIn('Beta cannot be installed together with Alpha (group "proxy"); remove it first: '
                      'mu300-ext remove alpha', r.stderr)
        self.assertIn('同属互斥组', r.stderr)
        self.assertIsNone(self.record('beta'))
        self.assertNotIn('beta', self.installed())
        # another group, or none, installs next to it
        self.assertEqual(self.ext('install', '/pkgs/' + self.package('gamma', group=None).name).returncode, 0)
        self.assertEqual(self.ext('install', '/pkgs/' + self.package('delta', group='dns').name).returncode, 0)
        # a different build of an installed id updates it in place (here: the same APKs, so apk has nothing to do)
        other = self.package('alpha', description='rebuilt', filename='alpha-2.fusion-ext.zip')
        calls = len(self.calls())
        r = self.ext('install', '/pkgs/' + other.name)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('Updated / 已更新: Alpha 1.0-1 -> 1.0-1', r.stdout)
        self.assertEqual(len(self.calls()), calls + 1)   # the simulation only
        self.assertEqual(self.record('alpha')['manifest_sha256'], extlib.load_extension(other).manifest_sha256)
        self.assertEqual(self.kept('alpha'), hashlib.sha256(other.read_bytes()).hexdigest())
        # an unreadable record stops installs (the group check would be blind), not the listing
        self.sh('echo broken > %s/epsilon.json' % DIR)
        self.assertIn('Unreadable extension record', self.ext('install', '/pkgs/' + self.package('zeta', group=None).name).stderr)
        self.assertEqual(self.ext('list').returncode, 0)

    def test_simulation_that_upgrades_or_cannot_resolve_is_refused(self):
        self.preinstall('alpha-lib', '2.0-r1')
        path = self.package(packages=[('alpha', '1.0-r1'), ('alpha-lib', '2.1-r3')])
        before = self.read('/lib/apk/db/installed')
        r = self.ext('install', '/pkgs/' + path.name)
        self.assertEqual(r.returncode, 1)
        self.assertIn('Alpha would change packages already on this system: Upgrading alpha-lib (2.0-r1 -> 2.1-r3)', r.stderr)
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(self.read('/lib/apk/db/installed'), before)
        self.setUp()
        self.mode('sim-error')
        r = self.ext('install', '/pkgs/' + self.package().name)
        self.assertIn('cannot be installed with only its own packages', r.stderr)
        self.assertIn('missing-dependency', r.stderr)
        self.assertUnchanged()

    def test_already_installed_dependency_is_not_reinstalled_or_claimed(self):
        self.preinstall('alpha-lib', '2.1-r3')
        path = self.package(packages=[('alpha', '1.0-r1'), ('alpha-lib', '2.1-r3')])
        r = self.ext('install', '/pkgs/' + path.name)
        self.assertEqual(r.returncode, 0, r.stderr)
        add = [c for c in self.calls() if 'add' in c and '--simulate' not in c]
        self.assertEqual([a.rsplit('/', 1)[-1] for a in add[0] if a.endswith('.apk')], ['alpha-1.0-r1.apk'])
        self.assertEqual(self.record('alpha')['packages'], ['alpha'])
        self.assertEqual(self.ext('remove', 'alpha').returncode, 0)
        self.assertEqual(self.installed()['alpha-lib'], '2.1-r3')

    def test_failed_apk_add_leaves_nothing_installed_and_no_record(self):
        for mode in ('add-fail', 'script-fail'):
            with self.subTest(mode=mode):
                self.setUp()
                self.mode(mode)
                path = self.package(packages=[('alpha', '1.0-r1'), ('alpha-lib', '2.1-r3')])
                r = self.ext('install', '/pkgs/' + path.name)
                self.assertEqual(r.returncode, 1)
                self.assertIn('apk could not install Alpha', r.stderr)
                self.assertIn('nothing of it was left installed', r.stderr)
                self.assertIn('已整体回滚', r.stderr)
                self.assertIsNone(self.record('alpha'))
                self.assertUnchanged()
                self.assertTrue(any('del' in c for c in self.calls()))

    def test_interrupted_transaction_is_rolled_back_before_the_next_command(self):
        before_world = self.read('/etc/apk/world')
        before = self.installed()
        self.sh('mkdir -p %s' % DIR)
        txn = {'format': 1, 'id': 'alpha', 'manifest_sha256': '0' * 64, 'file': '/x', 'world': before_world,
               'installed': before, 'time': 0}
        self.sh("cat > %s/.transaction.json <<'EOF'\n%s\nEOF" % (DIR, json.dumps(txn)))
        self.preinstall('alpha', '1.0-r1')   # the apk add got this far before the power went
        r = self.ext('list')
        self.assertEqual(self.installed().get('alpha'), '1.0-r1')   # list changes nothing
        r = self.ext('install-pending')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('interrupted installation of alpha is rolled back', r.stdout)
        self.assertUnchanged()

    def test_a_killed_run_keeps_the_next_one_out_until_its_apk_is_done(self):
        # apk goes on without the mu300-ext that started it: rolling back under its hands would leave its packages
        # without a record
        path = self.package(packages=[('alpha', '1.0-r1'), ('alpha-lib', '2.1-r3')])
        self.sh('mkdir -p /var/lock && echo "touch /fake/state/busy; while [ ! -e /fake/state/go ]; do sleep 1; done" '
                '> /fake/state/post-alpha')
        self.addCleanup(self.sh, 'mkdir -p /fake/state && touch /fake/state/go')
        # as fusion-update runs it, holding its own lock (9), and killed together with it
        self.sh('(exec 9>/fake/lock; flock -n 9 || exit 3; export PATH=/fake-bin:$PATH; '
                'exec ucode /opt/mu300/bin/mu300-ext install --allow-unsigned /pkgs/%s) >/fake/out 2>&1 & '
                'echo $! > /fake/pid; n=0; while [ ! -e /fake/state/busy ]; do sleep 1; n=$((n + 1)); '
                '[ $n -lt 60 ] || { cat /fake/out; exit 1; }; done; kill -9 $(cat /fake/pid)' % path.name)
        r = self.ext('install-pending')
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('Another mu300-ext is running', r.stderr)
        self.assertEqual(self.sh('flock -n /fake/lock true', check=False).returncode, 1)
        self.assertIsNotNone(self.read(DIR + '/.transaction.json'))
        self.sh('touch /fake/state/go; flock /var/lock/mu300-ext.lock true && flock /fake/lock true')
        self.assertEqual(self.installed().get('alpha-lib'), '2.1-r3')   # apk finished what it was told
        self.sh('rm /fake/state/post-alpha')
        r = self.ext('install-pending')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('interrupted installation of alpha is rolled back', r.stdout)
        self.assertIsNone(self.record('alpha'))
        self.assertUnchanged()

    def test_unsafe_archives_are_refused(self):
        cases = {
            'traversal': lambda m: m.append(('../evil', b'x')),
            'absolute': lambda m: m.append(('/etc/passwd', b'x')),
            'symlink': lambda m: m.append((symlink('LICENSES/link'), b'/etc/shadow')),
            'duplicate': lambda m: m.append(('apk/alpha-1.0-r1.apk', apk_bytes('alpha', '1.0-r1'))),
            'extra': lambda m: m.append(('etc/config/x', b'x')),
        }
        for name, mutate in cases.items():
            with self.subTest(name):
                self.setUp()
                path = self.package(mutate=mutate)
                r = self.ext('install', '/pkgs/' + path.name)
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertEqual(self.calls(), [])
                self.assertIsNone(self.read('/etc/passwd.x'))
                self.assertUnchanged()

    def test_pending_success_failure_and_last_install(self):
        good = self.package('alpha')
        bad = self.package('beta', group=None, mutate=lambda m: m.append(('extra', b'x')))
        self.sh('mkdir -p %s/pending && cp /pkgs/%s /pkgs/%s %s/pending/ && echo junk > %s/pending/notes.txt'
                % (DIR, good.name, bad.name, DIR, DIR))
        r = self.ext('install-pending')
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(self.sh('ls -A %s/pending' % DIR).stdout.split(), ['failed'])
        self.assertEqual(sorted(self.sh('ls %s/pending/failed' % DIR).stdout.split()),
                         sorted([bad.name, 'notes.txt']))
        self.assertEqual(self.record('alpha')['id'], 'alpha')
        last = json.loads(self.read(DIR + '/last-install.json'))
        status = {row['file']: row['status'] for row in last['results']}
        self.assertEqual(status, {good.name: 'installed', bad.name: 'failed', 'notes.txt': 'failed'})
        self.assertIn('Unlisted file in the package: extra',
                      next(row['message'] for row in last['results'] if row['file'] == bad.name))
        self.assertEqual(next(row['version'] for row in last['results'] if row['file'] == good.name), '1.0-1')
        # nothing left: the next boot does nothing; a failed package is never tried again by itself
        calls = len(self.calls())
        self.assertEqual(self.ext('install-pending').returncode, 0)
        self.assertEqual(len(self.calls()), calls)
        # an attempt cut short (power loss while checking) is set aside, not retried
        self.sh('cp /pkgs/%s %s/pending/.installing-%s' % (good.name, DIR, 'again.fusion-ext.zip'))
        r = self.ext('install-pending')
        self.assertEqual(r.returncode, 1)
        self.assertIn('again.fusion-ext.zip', self.sh('ls %s/pending/failed' % DIR).stdout)
        self.assertEqual(json.loads(self.read(DIR + '/last-install.json'))['results'][0]['status'], 'interrupted')

    def test_remove_keeps_image_packages_and_refuses_unknown_ids(self):
        path = self.package(packages=[('alpha', '1.0-r1'), ('alpha-lib', '2.1-r3')])
        self.assertEqual(self.ext('install', '/pkgs/' + path.name).returncode, 0)
        # an update made alpha-lib part of the default image since: it stays
        self.sh('echo alpha-lib > /etc/mu300/image-packages')
        r = self.ext('remove', 'alpha')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('Part of the default image, kept', r.stdout)
        self.assertNotIn('alpha', self.installed())
        self.assertEqual(self.installed()['alpha-lib'], '2.1-r3')
        self.assertIn('is not installed', self.ext('remove', 'alpha').stderr)
        self.assertEqual(self.ext('remove', '../x').returncode, 2)
        self.sh('rm /etc/mu300/image-packages')
        self.assertEqual(self.ext('install', '/pkgs/' + self.package('beta', group=None).name).returncode, 0)
        self.mode('del-fail')
        r = self.ext('remove', 'beta')
        self.assertEqual(r.returncode, 1)
        self.assertIn('its record is kept', r.stderr)
        self.assertIsNotNone(self.record('beta'))

    def test_concurrent_runs_are_refused(self):
        path = self.package()
        self.sh('mkdir -p /var/lock')
        holder = subprocess.Popen(['docker', 'exec', self.name, 'ucode', '-e',
                                   'import * as fs from "fs"; let f = fs.open("/var/lock/mu300-ext.lock", "w"); '
                                   'f.lock("x"); system(["sleep", "20"]);'])
        try:
            for _ in range(50):
                if self.sh('[ -e /var/lock/mu300-ext.lock ]', check=False).returncode == 0:
                    break
            import time
            time.sleep(2)
            r = self.ext('install', '/pkgs/' + path.name)
            self.assertEqual(r.returncode, 1)
            self.assertIn('Another mu300-ext is running', r.stderr)
        finally:
            holder.kill()
            holder.wait()
            self.sh('pkill -f "sleep 20"', check=False)


V1 = [('alpha', '1.0-r1'), ('alpha-lib', '2.1-r3'), ('alpha-old', '1.0-r1')]
V2 = [('alpha', '1.1-r1'), ('alpha-lib', '2.1-r3'), ('alpha-new', '1.0-r1')]


@unittest.skipUnless(IMAGE and BUSYBOX, REASON)
class Update(Container):
    """A new version of an installed extension: in place, with its kept copy to fall back on."""

    def install_v1(self):
        v1 = self.package(packages=V1, filename='alpha-1.fusion-ext.zip')
        r = self.ext('install', '/pkgs/' + v1.name)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.v1_state = (self.installed(), self.world())
        return v1

    def v2(self, **over):
        return self.package(packages=V2, version='2.0-1', filename='alpha-2.fusion-ext.zip', **over)

    def assertV1(self, v1):
        self.assertEqual((self.installed(), self.world()), self.v1_state)
        self.assertEqual(self.record('alpha')['version'], '1.0-1')
        self.assertEqual(self.kept('alpha'), hashlib.sha256(v1.read_bytes()).hexdigest())
        self.assertIsNone(self.read(DIR + '/.transaction.json'))
        self.assertEqual(self.sh('ls -A %s' % KEPT).stdout.split(), ['alpha.fusion-ext.zip'])

    def test_update_changes_adds_and_removes_only_its_own_packages(self):
        self.install_v1()
        self.preinstall('other', '3.0-r1')
        v2 = self.v2()
        check = self.ext('check', '/pkgs/' + v2.name)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        self.assertIn('Update / 更新: Alpha 1.0-1 -> 2.0-1', check.stdout)
        self.assertIn('apk: 1 new packages, 1 updated, 1 no longer needed', check.stdout)
        self.assertEqual(self.record('alpha')['version'], '1.0-1')
        calls = len(self.calls())
        r = self.ext('install', '/pkgs/' + v2.name)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('Updated / 已更新: Alpha 1.0-1 -> 2.0-1', r.stdout)
        found = {k: v for k, v in self.installed().items() if k.startswith(('alpha', 'other'))}
        self.assertEqual(found, {'alpha': '1.1-r1', 'alpha-lib': '2.1-r3', 'alpha-new': '1.0-r1', 'other': '3.0-r1'})
        rec = self.record('alpha')
        self.assertEqual((rec['version'], rec['packages']), ('2.0-1', ['alpha', 'alpha-lib', 'alpha-new']))
        self.assertEqual(self.kept('alpha'), hashlib.sha256(v2.read_bytes()).hexdigest())
        self.assertEqual(self.sh('ls -A %s' % KEPT).stdout.split(), ['alpha.fusion-ext.zip'])
        self.assertIsNone(self.read(DIR + '/.transaction.json'))
        # simulate, add the changed and new files only, then remove what v2 no longer has
        def step(c):
            if 'add' in c:
                return '--simulate' in c, 'add', sorted(a.rsplit('/', 1)[-1] for a in c if a.endswith('.apk'))
            return '--simulate' in c, 'del', c[c.index('del') + 1:]
        changed = ['alpha-1.1-r1.apk', 'alpha-new-1.0-r1.apk']
        self.assertEqual([step(c) for c in self.calls()[calls:]],
                         [(True, 'add', sorted(changed + ['alpha-lib-2.1-r3.apk'])), (True, 'add', changed),
                          (False, 'add', changed), (True, 'del', ['alpha-old']), (False, 'del', ['alpha-old'])])
        # and it is removed like any other installation
        self.assertEqual(self.ext('remove', 'alpha').returncode, 0)
        self.assertFalse([k for k in self.installed() if k.startswith('alpha')])
        self.assertIsNone(self.kept('alpha'))

    def test_a_changed_package_outside_the_extension_still_refuses(self):
        self.install_v1()
        self.preinstall('shared', '1.0-r1')
        v2 = self.package(packages=V2 + [('shared', '2.0-r1')], version='2.0-1', filename='alpha-2.fusion-ext.zip')
        r = self.ext('install', '/pkgs/' + v2.name)
        self.assertEqual(r.returncode, 1)
        self.assertIn('Alpha would change packages already on this system: Upgrading shared (1.0-r1 -> 2.0-r1)', r.stderr)
        self.assertEqual(self.installed()['alpha'], '1.0-r1')

    def test_failed_update_goes_back_to_the_kept_previous_version(self):
        v1 = self.install_v1()
        for mode in ('add-fail', 'script-fail'):
            with self.subTest(mode=mode):
                self.mode(mode)
                r = self.ext('install', '/pkgs/' + self.v2().name)
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn('apk could not install Alpha', r.stderr)
                self.assertIn('the previous version 1.0-1 is installed again', r.stderr)
                self.assertIn('已恢复之前的版本 1.0-1', r.stderr)
                self.assertV1(v1)

    def test_failed_update_keeps_the_world_entries_of_an_earlier_one(self):
        # an update that leaves a package of the manifest's world alone writes its entry without the pin
        self.install_v1()
        v2 = self.v2(world=['alpha', 'alpha-lib'])
        self.assertEqual(self.ext('install', '/pkgs/' + v2.name).returncode, 0)
        self.assertIn('alpha-lib', self.world())
        state = self.installed(), self.world()
        v3 = self.package(packages=[('alpha', '1.1-r1'), ('alpha-lib', '2.2-r1'), ('alpha-new', '1.1-r1')], version='3.0-1',
                          world=['alpha', 'alpha-lib'], filename='alpha-3.fusion-ext.zip')
        for mode in ('add-fail', 'script-fail'):
            with self.subTest(mode=mode):
                self.mode(mode)
                r = self.ext('install', '/pkgs/' + v3.name)
                self.assertIn('the previous version 2.0-1 is installed again', r.stderr)
                self.assertEqual((self.installed(), self.world()), state)

    def test_an_update_that_cannot_be_restored_is_reported_and_kept_for_repair(self):
        v1 = self.install_v1()
        self.mode('update-stuck')
        r = self.ext('install', '/pkgs/' + self.v2().name)
        self.assertEqual(r.returncode, 1)
        self.assertIn('Rollback incomplete, still changed: alpha 1.0-r1 -> 1.1-r1', r.stderr)
        self.assertIsNotNone(self.read(DIR + '/.transaction-failed.json'))
        self.assertEqual(self.record('alpha')['version'], '1.0-1')
        self.assertEqual(self.kept('alpha'), hashlib.sha256(v1.read_bytes()).hexdigest())
        self.assertNotIn('alpha-new', self.installed())
        # the world names what is installed, so the update can be run again
        self.assertIn('alpha><Q1fake1.1-r1', self.world())
        self.mode('none')
        r = self.ext('install', '/pkgs/' + self.v2().name)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.record('alpha')['version'], '2.0-1')

    def test_a_package_lost_in_a_failed_update_leaves_no_pin_behind(self):
        self.install_v1()
        self.mode('update-gone')
        r = self.ext('install', '/pkgs/' + self.v2().name)
        self.assertEqual(r.returncode, 1)
        self.assertIn('Rollback incomplete, still changed: alpha 1.0-r1 -> removed', r.stderr)
        self.assertEqual([e for e in self.world() if e.split('>')[0] in ('alpha', 'alpha-new')], [])
        self.mode('none')
        r = self.ext('install', '/pkgs/' + self.v2().name)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.installed()['alpha'], '1.1-r1')

    def test_without_a_kept_copy_only_an_update_that_changes_nothing_installed_proceeds(self):
        v1 = self.install_v1()
        self.sh('rm %s/alpha.fusion-ext.zip' % KEPT)   # installed by fusion-1.0.0, which kept no copy
        r = self.ext('install', '/pkgs/' + self.v2().name)
        self.assertEqual(r.returncode, 1)
        self.assertIn('Alpha 1.0-1 has no kept package to go back to if the update fails', r.stderr)
        self.assertEqual(self.installed()['alpha'], '1.0-r1')
        # installing the installed version again keeps it, and the update then goes ahead
        again = self.ext('install', '/pkgs/' + v1.name)
        self.assertIn('Already installed', again.stdout)
        self.assertEqual(self.kept('alpha'), hashlib.sha256(v1.read_bytes()).hexdigest())
        self.assertEqual(self.ext('install', '/pkgs/' + self.v2().name).returncode, 0)
        # adding packages only needs no copy
        self.sh('rm %s/alpha.fusion-ext.zip' % KEPT)
        v3 = self.package(packages=V2 + [('alpha-extra', '1.0-r1')], version='3.0-1', filename='alpha-3.fusion-ext.zip')
        r = self.ext('install', '/pkgs/' + v3.name)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.record('alpha')['packages'], ['alpha', 'alpha-extra', 'alpha-lib', 'alpha-new'])

    def test_interrupted_update_is_rolled_back_from_the_kept_copy(self):
        v1 = self.install_v1()
        v2 = self.v2()
        world = self.read('/etc/apk/world')
        txn = {'format': 1, 'id': 'alpha', 'manifest_sha256': extlib.load_extension(v2).manifest_sha256,
               'file': '/pkgs/' + v2.name, 'world': world, 'installed': self.installed(), 'time': 0,
               'previous': {'manifest_sha256': extlib.load_extension(v1).manifest_sha256, 'version': '1.0-1'}}
        self.sh("cat > %s/.transaction.json <<'EOF'\n%s\nEOF" % (DIR, json.dumps(txn)))
        self.sh('cp /pkgs/%s %s/alpha.fusion-ext.zip.part' % (v2.name, KEPT))
        # the power went while apk was changing alpha and adding alpha-new
        self.sh('PATH=/fake-bin:$PATH apk add /x/alpha-1.1-r1.apk /x/alpha-new-1.0-r1.apk >/dev/null')
        self.assertEqual(self.ext('list').returncode, 0)
        self.assertEqual(self.installed()['alpha'], '1.1-r1')   # list changes nothing
        r = self.ext('install-pending')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('interrupted installation of alpha is rolled back', r.stdout)
        self.assertIn('Restoring the previous version / 恢复之前的版本: alpha 1.0-r1', r.stdout)
        # files apk had replaced before it wrote its database cannot be told from the versions
        self.assertIn('mu300-ext: the update of alpha was cut short', r.stderr)
        self.assertV1(v1)

    def test_an_update_interrupted_after_its_record_only_puts_its_kept_copy_in_place(self):
        self.install_v1()
        v2 = self.v2()
        self.assertEqual(self.ext('install', '/pkgs/' + v2.name).returncode, 0)
        # as if the power went between writing the record and moving the kept copy
        state = (self.read('/lib/apk/db/installed'), self.world())
        txn = {'format': 1, 'id': 'alpha', 'manifest_sha256': self.record('alpha')['manifest_sha256'],
               'file': '/x', 'world': self.read('/etc/apk/world'), 'installed': {}, 'time': 0}
        self.sh("cat > %s/.transaction.json <<'EOF'\n%s\nEOF" % (DIR, json.dumps(txn)))
        self.sh('mv %s/alpha.fusion-ext.zip %s/alpha.fusion-ext.zip.part' % (KEPT, KEPT))
        self.assertEqual(self.ext('install-pending').returncode, 0)
        self.assertEqual((self.read('/lib/apk/db/installed'), self.world()), state)
        self.assertEqual(self.kept('alpha'), hashlib.sha256(v2.read_bytes()).hexdigest())
        self.assertEqual(self.sh('ls -A %s' % KEPT).stdout.split(), ['alpha.fusion-ext.zip'])
        self.assertIsNone(self.read(DIR + '/.transaction.json'))

    def test_pending_updates_and_reports_it(self):
        self.install_v1()
        v2 = self.v2()
        self.sh('mkdir -p %s/pending && cp /pkgs/%s %s/pending/' % (DIR, v2.name, DIR))
        r = self.ext('install-pending')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        last = json.loads(self.read(DIR + '/last-install.json'))
        self.assertEqual([(x['file'], x['status'], x['version'], x['signer']) for x in last['results']],
                         [(v2.name, 'updated', '2.0-1', None)])
        self.assertEqual(self.sh('ls -A %s/pending' % DIR).stdout.split(), [])


@unittest.skipUnless(IMAGE and BUSYBOX, REASON)
class Settings(Container):
    """apk keeps a configuration file that already differs and sets the package's default aside (*.apk-new): the
    configuration stays, the set-aside defaults of the installed packages are removed, nothing else is touched."""

    def setUp(self):
        super().setUp()
        self.sh('rm -rf /etc/config/alpha* /etc/config/beta* /etc/alpha /etc/unrelated.apk-new')

    def test_existing_configuration_survives_install_and_update(self):
        self.sh("printf '/etc/config/alpha\\n/etc/alpha/rules\\n' > /fake/state/files-alpha && "
                "printf '/etc/config/alpha-lib\\n' > /fake/state/files-alpha-lib")
        # as a full system update leaves it: the user's configuration is in place before the package
        self.sh("mkdir -p /etc/config && echo 'user settings' > /etc/config/alpha && "
                "echo stale > /etc/unrelated.apk-new")
        r = self.ext('install', '/pkgs/' + self.package(packages=V1, filename='alpha-1.fusion-ext.zip').name)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('Configuration kept as it was, new defaults discarded / 保留现有配置，未采用新的默认配置: '
                      '/etc/config/alpha\n', r.stdout)
        self.assertEqual(self.read('/etc/config/alpha'), 'user settings\n')
        self.assertEqual(self.read('/etc/alpha/rules'), 'alpha 1.0-r1 default\n')
        self.assertEqual(self.sh('find /etc -name "*.apk-new" | sort').stdout.split(), ['/etc/unrelated.apk-new'])
        # an update keeps what the user changed since
        self.sh("echo 'edited rules' > /etc/alpha/rules")
        r = self.ext('install', '/pkgs/' + self.package(packages=V2, version='2.0-1',
                                                         filename='alpha-2.fusion-ext.zip').name)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('/etc/config/alpha /etc/alpha/rules', r.stdout)
        self.assertEqual(self.read('/etc/config/alpha'), 'user settings\n')
        self.assertEqual(self.read('/etc/alpha/rules'), 'edited rules\n')
        self.assertEqual(self.sh('find /etc -name "*.apk-new" | sort').stdout.split(), ['/etc/unrelated.apk-new'])

    def test_a_failed_update_leaves_no_copies_in_tmp_and_no_new_defaults(self):
        # OpenClash's pre-upgrade copies its settings and data to /tmp for its post-upgrade, which puts them back: left
        # behind by an update that failed, they would replace what the user changed before the next one
        self.addCleanup(self.sh, 'rm -rf /tmp/alpha /tmp/alpha.bak /tmp/alpha_ui /tmp/alphabet', False)
        self.sh("printf '/etc/config/alpha\\n' > /fake/state/files-alpha")
        r = self.ext('install', '/pkgs/' + self.package(packages=V1, filename='alpha-1.fusion-ext.zip').name)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.sh("echo edited > /etc/config/alpha && printf 'cp /etc/config/alpha /tmp/alpha.bak; "
                "mkdir -p /tmp/alpha /tmp/alpha_ui; : > /tmp/alphabet\\n' > /fake/state/post-alpha")
        self.mode('add-fail-once')
        r = self.ext('install', '/pkgs/' + self.package(packages=V2, version='2.0-1',
                                                         filename='alpha-2.fusion-ext.zip').name)
        self.assertEqual(r.returncode, 1)
        self.assertIn('the previous version 1.0-1 is installed again', r.stderr)
        self.assertEqual(self.read('/etc/config/alpha'), 'edited\n')
        self.assertEqual(self.sh('find /etc -name "*.apk-new"').stdout.split(), [])
        self.assertEqual(self.sh('cd /tmp && ls -d alpha*').stdout.split(), ['alphabet'])   # not only its own name
        # the package is lost and its settings with it: the copy stays
        self.mode('update-gone')
        r = self.ext('install', '/pkgs/alpha-2.fusion-ext.zip')
        self.assertIn('still changed: alpha 1.0-r1 -> removed', r.stderr)
        self.assertEqual(self.read('/tmp/alpha.bak'), 'edited\n')


# procd's `service` object for the target's own rc.common and procd.sh: one file per service in /fake/state/procd with
# the command it was started with, the core's version at that moment and, if not true, whether it runs. As procd does,
# `set` leaves a service alone whose command is the same.
FAKE_UBUS = r'''#!/bin/sh
mkdir -p /fake/state/procd
[ "$1" != -S ] || shift
[ "$1" != -t ] || shift 2
[ "$1 $2" = 'call service' ] || exit 4
name=$(jsonfilter -s "$4" -e @.name 2>/dev/null)
case $3 in
list)
	printf '{"idle":{}'
	for f in /fake/state/procd/*; do
		[ -f "$f" ] && { [ -z "$name" ] || [ "$name" = "${f##*/}" ]; } || continue
		running= pid= helper=
		{ read -r command; read -r version; read -r running; read -r pid; } < "$f"
		[ ! -e "/fake/state/helper-${f##*/}" ] || helper=',"log-cleaner":{"running":true,"pid":7}'
		printf ',"%s":{"instances":{"instance1":{"running":%s,"pid":%d,"command":["%s"]}%s}}' \
			"${f##*/}" "${running:-true}" "${pid:-40}" "$command" "$helper"
	done
	echo '}' ;;
set)
	command=$(jsonfilter -s "$4" -e '@.instances[*].command[0]' 2>/dev/null)
	if [ -z "$command" ]; then rm -f "/fake/state/procd/$name"
	elif [ "$(sed -n 1p "/fake/state/procd/$name" 2>/dev/null)" != "$command" ]; then
		printf '%s\n%s\n' "$command" "$(cat "$command")" > "/fake/state/procd/$name"
	fi ;;
delete) rm -f "/fake/state/procd/$name" ;;
esac
'''

# Init scripts as the extensions have them: with procd (Nikki, HomeProxy, OpenClash), and without (PassWall2: no
# `running` but rc.common's help, its cores started from links in /tmp/etc/passwall2/bin).
PROCD_SERVICE = '''#!/bin/sh /etc/rc.common
START=99
USE_PROCD=1
start_service() {
	echo "NAME start" >> /fake/state/services
	[ ! -e /fake/state/disabled-NAME ] || return 0
	procd_open_instance
	procd_set_param command /usr/bin/alpha-core
	procd_close_instance
}
stop_service() { echo "NAME stop" >> /fake/state/services; }
'''
PLAIN_SERVICE = '''#!/bin/sh /etc/rc.common
START=99
halt() {
	[ ! -e /tmp/etc/plain/pid ] || kill -9 $(cat /tmp/etc/plain/pid)
	rm -rf /tmp/etc/plain
}
start() {
	echo "plain start" >> /fake/state/services
	[ ! -e /fake/state/disabled-plain ] || return 0
	halt
	mkdir -p /tmp/etc/plain/bin
	ln -s /usr/bin/plain-core /tmp/etc/plain/bin/sleep
	/tmp/etc/plain/bin/sleep $(cat /usr/share/plain-version) >/dev/null 2>&1 &
	echo $! > /tmp/etc/plain/pid
}
stop() {
	echo "plain stop" >> /fake/state/services
	halt
}
'''


@unittest.skipUnless(IMAGE and BUSYBOX, REASON)
class Services(Container):
    """After an update the extension's services that were running run the new version: apk's post-upgrade scripts only
    call `start`. Nothing else is ever restarted, and a restart that fails does not fail the update."""
    V1 = [('alpha', '1.0-r1'), ('alpha-plain', '1.0-r1'), ('alpha-core', '1.0-r1')]
    V2 = [('alpha', '1.1-r1'), ('alpha-plain', '1.1-r1'), ('alpha-core', '1.1-r1')]
    STARTS = ['alpha start', 'second start', 'plain start']   # what the packages' scripts do, in apk's order

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ubus = cls.host / 'fake-bin/ubus'
        ubus.write_text(FAKE_UBUS)
        ubus.chmod(0o755)
        cls.sh('mkdir -p /var/lock && cp /bin/busybox /usr/bin/plain-core')

    def setUp(self):
        super().setUp()
        # the package alpha has the init scripts alpha and second, alpha-plain one without procd, alpha-core the core
        # they run, which apk changes last (as PassWall2's xray-core); `other` is not the extension's
        for name in ('alpha', 'second', 'other'):
            self.script(name, PROCD_SERVICE.replace('NAME', name))
        self.script('plain', PLAIN_SERVICE)
        self.addCleanup(self.sh, '/etc/init.d/plain stop', False)
        self.sh("printf '/etc/init.d/alpha\\n/etc/init.d/second\\n' > /fake/state/files-alpha && "
                "echo /etc/init.d/plain > /fake/state/files-alpha-plain && "
                "printf '/etc/init.d/alpha start\\n/etc/init.d/second start\\n' > /fake/state/post-alpha && "
                "echo '/etc/init.d/plain start' > /fake/state/post-alpha-plain")
        self.core('1.0', 301)

    def script(self, name, text):
        (self.host / 'pkgs/script').write_text(text)
        self.sh('cp /pkgs/script /etc/init.d/%s && chmod 755 /etc/init.d/%s' % (name, name))

    def core(self, version, plain):
        """The core that the next alpha-core package brings: its version, and the argument plain's program gets."""
        self.sh("echo 'printf %s > /usr/bin/alpha-core; echo %d > /usr/share/plain-version' > /fake/state/post-alpha-core"
                % (version, plain))

    def install_v1(self, *stopped):
        """Version 1 installed and its services running, except the STOPPED ones; the next core is 1.1."""
        for name in stopped:
            self.sh('touch /fake/state/disabled-' + name)
        path = self.package(packages=self.V1, filename='alpha-1.fusion-ext.zip')
        r = self.ext('install', '/pkgs/' + path.name)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.log(), self.STARTS)
        self.assertNotIn('Restarting', r.stdout)
        # the services' processes outlive this run: the first start found no core yet
        self.sh('PATH=/fake-bin:$PATH; for s in alpha second plain; do /etc/init.d/$s stop; /etc/init.d/$s start; done')
        self.log()
        self.core('1.1', 302)
        return path

    def v2(self):
        return self.package(packages=self.V2, version='2.0-1', filename='alpha-2.fusion-ext.zip')

    def log(self):
        """What the init scripts were told since the last call."""
        lines = (self.read('/fake/state/services') or '').splitlines()
        self.sh('rm -f /fake/state/services')
        return lines

    def running(self):
        """{service: the version its process was started with}"""
        found = {n: self.read('/fake/state/procd/' + n).splitlines()[1]
                 for n in self.sh('mkdir -p /fake/state/procd && ls /fake/state/procd').stdout.split()}
        plain = self.sh("p=$(cat /tmp/etc/plain/pid) && tr '\\0' '\\n' < /proc/$p/cmdline | tail -n 1", check=False)
        if plain.stdout.strip():
            found['plain'] = plain.stdout.strip()
        return found

    def test_running_services_run_the_new_version_after_an_update(self):
        self.install_v1()
        self.sh('PATH=/fake-bin:$PATH /etc/init.d/other start')
        self.assertEqual(self.log(), ['other start'])
        self.assertEqual(self.running(), {'alpha': '1.0', 'second': '1.0', 'other': '1.0', 'plain': '301'})
        # run as fusion-update runs it, holding its lock (9): neither lock may stay with a service
        path = self.v2()
        r = engine('exec', '-e', 'PATH=/fake-bin:/usr/sbin:/usr/bin:/sbin:/bin', self.name, 'sh', '-c',
                   'exec 9>/fake/lock; flock -n 9 || exit 3; ucode /opt/mu300/bin/mu300-ext install --allow-unsigned '
                   '/pkgs/' + path.name, capture_output=True, text=True, timeout=600)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.running(), {'alpha': '1.1', 'second': '1.1', 'other': '1.0', 'plain': '302'})
        # apk's scripts first, then one restart of each once everything is installed
        self.assertEqual(self.log(), self.STARTS + ['alpha stop', 'alpha start', 'plain stop', 'plain start',
                                                    'second stop', 'second start'])
        self.assertLess(r.stdout.index('Updated / 已更新: Alpha 1.0-1 -> 2.0-1'),
                        r.stdout.index('Restarting / 正在重启: alpha\n'))
        self.assertNotIn('not restarted', r.stderr)
        self.assertEqual(self.record('alpha')['version'], '2.0-1')
        self.assertIsNone(self.read(DIR + '/.transaction.json'))
        self.assertEqual(self.sh('flock -n /fake/lock true', check=False).returncode, 0)
        again = self.ext('install', '/pkgs/' + path.name)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn('Already installed', again.stdout)
        self.assertEqual(self.log(), [])

    def test_a_service_started_by_apks_scripts_does_not_keep_the_locks(self):
        # nothing ran before the update, so nothing is restarted: plain is started by its package's script alone (on the
        # core that is there at that moment)
        self.install_v1('alpha', 'second', 'plain')
        self.sh('rm /fake/state/disabled-plain')
        path = self.v2()
        self.assertEqual(self.ext('install', '/pkgs/' + path.name).returncode, 0)
        self.assertEqual((self.log(), self.running()), (self.STARTS, {'plain': '301'}))
        again = self.ext('install', '/pkgs/' + path.name)
        self.assertEqual(again.returncode, 0, again.stderr)

    def test_a_stopped_service_is_not_restarted(self):
        self.install_v1('second', 'plain')
        # an instance that procd gave up on does not run either
        self.sh("printf '/usr/bin/alpha-core\\n1.0\\nfalse\\n' > /fake/state/procd/second")
        r = self.ext('install', '/pkgs/' + self.v2().name)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.log(), self.STARTS + ['alpha stop', 'alpha start'])
        self.assertEqual(self.running(), {'alpha': '1.1'})

    def test_a_job_beside_a_stopped_service_does_not_count(self):
        # a scheduled job of the extension, and someone reading the log
        self.install_v1('alpha', 'second', 'plain')
        pids = self.sh('mkdir -p /tmp/etc/plain /usr/share/plain && : > /tmp/etc/plain/log && '
                       'cp /bin/busybox /usr/share/plain/sleep && chmod 755 /tmp/etc/plain/log\n'
                       '/usr/share/plain/sleep 60 >/dev/null 2>&1 & echo $!\n'
                       'tail -f /tmp/etc/plain/log >/dev/null 2>&1 & echo $!').stdout.split()
        self.addCleanup(self.sh, 'kill -9 ' + ' '.join(pids), False)
        r = self.ext('install', '/pkgs/' + self.v2().name)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.log(), self.running()), (self.STARTS, {}))

    def test_a_restart_that_fails_is_reported_and_the_update_stands(self):
        self.install_v1()
        self.script('alpha', PROCD_SERVICE.replace('NAME', 'alpha') +
                    'restart() { echo "first line"; echo "no profile selected"; return 7; }\n')
        # one whose restart says nothing but leaves nothing running
        self.script('second', PROCD_SERVICE.replace('NAME', 'second') + 'restart() { stop; }\n')
        self.sh('mkdir -p %s/pending && cp /pkgs/%s %s/pending/' % (DIR, self.v2().name, DIR))
        r = self.ext('install-pending')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        alpha = ('alpha was not restarted (exit 7: no profile selected); try: /etc/init.d/alpha restart / '
                 'alpha 未能重启，请手动重启: /etc/init.d/alpha restart')
        second = 'second was not restarted (not running afterwards); try: /etc/init.d/second restart'
        self.assertIn('mu300-ext: ' + alpha + '\n', r.stderr)
        self.assertIn('mu300-ext: ' + second, r.stderr)
        self.assertEqual((self.record('alpha')['version'], self.running()['plain']), ('2.0-1', '302'))
        self.assertIsNone(self.read(DIR + '/.transaction.json'))
        row = json.loads(self.read(DIR + '/last-install.json'))['results'][0]
        self.assertEqual(row['status'], 'updated')
        self.assertTrue(row['message'].startswith(alpha + '; ' + second), row['message'])

    def test_a_service_that_does_not_stay_up_is_reported(self):
        self.install_v1()
        state = "printf '/usr/bin/alpha-core\\n1.1\\n%s\\n%d\\n' > /fake/state/procd/"
        # HomeProxy's log cleaner runs beside its core: the core is gone, the helper is not
        self.sh('touch /fake/state/helper-alpha')
        self.script('alpha', PROCD_SERVICE.replace('NAME', 'alpha') +
                    'restart() { ' + state % ('false', 0) + 'alpha; }\n')
        # a core that rejects its profile: procd calls it running at first
        self.script('second', PROCD_SERVICE.replace('NAME', 'second') +
                    'restart() { ' + state % ('true', 50) + 'second; (sleep 2; ' + state % ('false', 0) + 'second) & }\n')
        r = self.ext('install', '/pkgs/' + self.v2().name)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for name in ('alpha', 'second'):
            self.assertIn('mu300-ext: %s was not restarted (not running afterwards)' % name, r.stderr)
        self.assertNotIn('plain was not restarted', r.stderr)
        self.assertEqual(self.record('alpha')['version'], '2.0-1')

    def test_a_service_procd_starts_again_and_again_is_reported(self):
        self.install_v1('alpha', 'plain')
        self.script('second', PROCD_SERVICE.replace('NAME', 'second') + """restart() {
	(for n in 1 2 3 4 5 6 7 8 9 10 11 12; do printf '/usr/bin/alpha-core\\n1.1\\ntrue\\n%d\\n' $((50 + n)) > /fake/state/procd/second; sleep 2; done) &
	sleep 1
}
""")
        r = self.ext('install', '/pkgs/' + self.v2().name)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('mu300-ext: second was not restarted (not running afterwards)', r.stderr)

    def test_only_an_update_restarts(self):
        v1 = self.install_v1()
        # the first boot of a new system: no record, the package in pending/
        self.sh('rm %s/alpha.json && cp /root/installed.orig /lib/apk/db/installed && cp /root/world.orig /etc/apk/world && '
                'mkdir -p %s/pending && cp /pkgs/%s %s/pending/' % (DIR, DIR, v1.name, DIR))
        r = self.ext('install-pending')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.log(), self.record('alpha')['version']), (self.STARTS, '1.0-1'))
        # the same package again, and another build of the same APKs
        self.assertEqual(self.ext('install', '/pkgs/' + v1.name).returncode, 0)
        rebuilt = self.package(packages=self.V1, description='rebuilt', filename='alpha-1b.fusion-ext.zip')
        self.assertEqual(self.ext('install', '/pkgs/' + rebuilt.name).returncode, 0)
        self.assertEqual(self.log(), [])
        # a failed update, rolled back: apk's scripts of both transactions only
        self.mode('script-fail')
        r = self.ext('install', '/pkgs/' + self.v2().name)
        self.assertIn('the previous version 1.0-1 is installed again', r.stderr)
        self.assertEqual(self.log(), self.STARTS * 2)
        # a switch to another extension of the group, and a removal
        self.mode('none')
        self.assertTrue(self.running())
        r = self.ext('install', '--switch', '/pkgs/' + self.package('beta', packages=[('beta', '1.0-r1')]).name)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.ext('remove', 'beta').returncode, 0)
        self.assertEqual(self.log(), [])

    def test_without_procd_an_update_restarts_nothing_and_succeeds(self):
        # a system that is not booted: the image's own ubus cannot connect
        self.install_v1('plain')
        self.sh('rm /fake/state/post-alpha /fake/state/post-alpha-plain && mkdir -p /no-ubus && ln -sf /fake-bin/apk /no-ubus/')
        r = engine('exec', '-e', 'PATH=/no-ubus:/usr/sbin:/usr/bin:/sbin:/bin', self.name, 'ucode',
                   '/opt/mu300/bin/mu300-ext', 'install', '--allow-unsigned', '/pkgs/' + self.v2().name,
                   capture_output=True, text=True, timeout=600)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('Updated / 已更新: Alpha 1.0-1 -> 2.0-1', r.stdout)
        self.assertEqual(self.log(), [])


@unittest.skipUnless(IMAGE and BUSYBOX, REASON)
class Signed(Container):
    """The origin: extension.json.sig, verified by fusion-update's helper against the allowed signers."""

    def setUp(self):
        if not self.key or not self.python:
            self.skipTest('needs ssh-keygen on the host and python3 in the image (an image root, not the base)')
        super().setUp()

    def test_unsigned_needs_the_flag(self):
        path = self.package()
        for command in ('install', 'check'):
            r = self.ext(command, '/pkgs/' + path.name, unsigned=False)
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn('This extension package is not signed, so its origin cannot be verified; only for a package '
                          'you built yourself, add --allow-unsigned', r.stderr)
            self.assertEqual(self.calls(), [])
            self.assertUnchanged()

    def test_signed_package_names_its_signer(self):
        path = self.package(key=self.key)
        r = self.ext('install', '/pkgs/' + path.name, unsigned=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('  Signed by / 签名者: fusion-test\n', r.stdout)
        self.assertNotIn('Not signed', r.stdout)
        self.assertEqual(self.record('alpha')['signer'], 'fusion-test')
        self.assertEqual(json.loads(self.ext('list', '--json').stdout)[0]['signer'], 'fusion-test')
        ext = extlib.load_extension(path)
        self.assertEqual(extlib.check_origin(ext, self.signers, fusion_signature.verify), 'fusion-test')

    def test_bad_signatures_are_refused_even_when_unsigned_ones_are_allowed(self):
        def resigned(members):
            # the manifest changed after it was signed (its APK list is still consistent)
            data = json.loads(members[0][1])
            data['description'] = 'changed after signing'
            members[0] = ('extension.json', json.dumps(data).encode())
        cases = {
            'another key': dict(key=self.other_key),
            'another purpose': dict(key=self.key, namespace='mu300-fusion-bundle'),
            'changed manifest': dict(key=self.key, mutate=resigned),
            'not a signature': dict(mutate=lambda m: m.insert(1, (extlib.SIGNATURE, b'-----BEGIN SSH SIGNATURE-----\nAAAA\n'))),
        }
        for label, kwargs in cases.items():
            with self.subTest(label):
                self.setUp()
                path = self.package(**kwargs)
                expected = None
                try:
                    extlib.check_origin(extlib.load_extension(path), self.signers, fusion_signature.verify, True)
                except extlib.ExtensionOriginError as exc:
                    expected = str(exc).split(' / ')[0]
                self.assertTrue(expected and expected.startswith('The extension signature is not valid: '), expected)
                r = self.ext('install', '/pkgs/' + path.name)   # with --allow-unsigned
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertEqual(r.stderr.strip().removeprefix('mu300-ext: ').split(' / ')[0], expected)
                self.assertEqual(self.calls(), [])
                self.assertUnchanged()
                # a pending package is checked the same way
                self.sh('mkdir -p %s/pending && cp /pkgs/%s %s/pending/' % (DIR, path.name, DIR))
                self.assertEqual(self.ext('install-pending').returncode, 1)
                last = json.loads(self.read(DIR + '/last-install.json'))
                self.assertIn('The extension signature is not valid', last['results'][0]['message'])
                self.assertUnchanged()


ALPHA = [('alpha', '1.0-r1'), ('alpha-lib', '2.1-r3')]
BETA = [('beta', '1.0-r1'), ('alpha-lib', '2.1-r3')]   # shares alpha-lib with Alpha
ORPH = '/etc/mu300/orphaned-config/etc/config'
SWITCH = DIR + '/.switch.json'


@unittest.skipUnless(IMAGE and BUSYBOX, REASON)
class Switch(Container):
    """--switch: the installed extension of the group goes with its configuration, then the new one is installed; a
    failure, or a switch cut short, puts the old one and its configuration back."""

    def setUp(self):
        super().setUp()
        self.sh('rm -rf /etc/config/alpha* /etc/config/beta* /etc/config/other /etc/config/net /etc/alpha /etc/beta '
                '/etc/shared /lib/apk/packages/alpha*.conffiles /lib/apk/packages/other.conffiles')
        # what each package ships under /etc (the fake apk records it in the database); the conffiles lists of Alpha
        # and Other also declare files they do not ship: alpha-made (Alpha makes it, as PassWall2's uci-defaults makes
        # /etc/config/passwall2), and net and other, which Other ships or declares (base-files declares network)
        self.sh("printf '/etc/config/alpha\\n/etc/config/alpha-made\\n/etc/config/net\\n/etc/config/other\\n/etc/alpha/\\n"
                "/usr/share/alpha/list\\n' > /fake/state/conffiles-alpha && "
                "printf '/etc/config/other\\n/etc/config/net\\n' > /fake/state/conffiles-other && "
                "printf '/etc/config/alpha\\n/etc/alpha/rules\\n/etc/shared/alpha.conf\\n' > /fake/state/files-alpha && "
                "printf '/etc/config/alpha-lib\\n' > /fake/state/files-alpha-lib && "
                "printf '/etc/config/beta\\n/etc/beta/rules\\n' > /fake/state/files-beta && "
                "printf '/etc/config/other\\n/etc/shared/other.conf\\n' > /fake/state/files-other && "
                "PATH=/fake-bin:$PATH apk add /x/other-1.0-r1.apk >/dev/null && : > /fake/state/calls")
        self.alpha = self.package('alpha', packages=ALPHA, filename='alpha-1.0-1.fusion-ext.zip')
        self.beta = self.package('beta', packages=BETA, filename='beta-1.0-1.fusion-ext.zip')
        r = self.ext('install', '/pkgs/' + self.alpha.name)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # the user's configuration: edited, added to, and set aside by an earlier full update; alpha-made as Alpha made
        # it and the user edited it, net as the system generated it
        self.sh("echo 'user alpha' > /etc/config/alpha && echo 'user rules' > /etc/alpha/rules && "
                "echo 'user made' > /etc/config/alpha-made && echo 'generated' > /etc/config/net && "
                "echo 'user data' > /etc/alpha/subscription && mkdir -p %s /etc/mu300/user-packages && "
                "echo 'set aside' > %s/alpha && echo 'extra' > %s/alpha-extra && echo 'unrelated' > %s/unrelated && "
                "printf 'alpha-lib etc/config/alpha-extra\\nother etc/config/unrelated\\n' > /etc/mu300/user-packages/files"
                % (ORPH, ORPH, ORPH, ORPH))
        self.configuration = self.alpha_configuration()
        self.sh(': > /fake/state/calls')

    def exists(self, path):
        return self.sh('[ -e %s ] || [ -L %s ]' % (path, path), check=False).returncode == 0

    def alpha_configuration(self):
        files = ['/etc/config/alpha', '/etc/config/alpha-lib', '/etc/config/alpha-made', '/etc/alpha/rules',
                 '/etc/alpha/subscription', ORPH + '/alpha', ORPH + '/alpha-extra']
        return {f: self.read(f) for f in files}

    def assertAlpha(self):
        """Alpha as it was before the switch: packages, record, kept package and configuration; nothing of Beta."""
        self.assertEqual({k: v for k, v in self.installed().items() if k.startswith(('alpha', 'beta'))},
                         {'alpha': '1.0-r1', 'alpha-lib': '2.1-r3'})
        rec = self.record('alpha')
        self.assertEqual((rec['version'], rec['packages']), ('1.0-1', ['alpha', 'alpha-lib']))
        self.assertIsNone(self.record('beta'))
        self.assertEqual(self.kept('alpha'), hashlib.sha256(self.alpha.read_bytes()).hexdigest())
        self.assertEqual(self.sh('ls -A %s' % KEPT).stdout.split(), ['alpha.fusion-ext.zip'])
        self.assertEqual(self.alpha_configuration(), self.configuration)
        self.assertEqual(self.read(ORPH + '/unrelated'), 'unrelated\n')
        for left in (SWITCH, DIR + '/.switch', DIR + '/.switch-failed.json', DIR + '/.transaction.json'):
            self.assertFalse(self.exists(left), left)
        self.assertEqual(self.sh('find /etc -name "*.apk-new"').stdout.split(), [])

    def test_without_the_flag_a_group_conflict_refuses_and_check_changes_nothing(self):
        r = self.ext('install', '/pkgs/' + self.beta.name)
        self.assertEqual(r.returncode, 1)
        self.assertIn('Beta cannot be installed together with Alpha (group "proxy"); remove it first: mu300-ext remove alpha, '
                      'or replace it and delete its configuration: mu300-ext install --switch', r.stderr)
        self.assertIn('或替换它并删除它的配置', r.stderr)
        r = self.ext('check', '--switch', '/pkgs/' + self.beta.name)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('Switch / 切换: Alpha 1.0-1 -> Beta 1.0-1\n', r.stdout)
        # the configuration it would delete: /etc/config files (shipped or declared), its own directory and what an
        # update set aside; not /etc/shared (another package has a file there) and not the configuration other
        # packages ship or declare (other, net)
        self.assertIn('Alpha is removed and its configuration deleted / 将卸载 Alpha 并删除它的配置: /etc/config/alpha '
                      '%s/alpha %s/alpha-extra /etc/config/alpha-lib /etc/config/alpha-made /etc/alpha\n' % (ORPH, ORPH),
                      r.stdout)
        self.assertEqual([c[c.index('del') - 1:c.index('del') + 1] if 'del' in c else c[c.index('add') - 1:c.index('add') + 1]
                          for c in self.calls()[-2:]], [['--simulate', 'del'], ['--simulate', 'add']])
        self.assertAlpha()

    def test_switch_removes_the_old_extension_and_its_configuration(self):
        r = self.ext('install', '--switch', '/pkgs/' + self.beta.name)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('Switched / 已切换: Alpha 1.0-1 -> Beta 1.0-1; the configuration of Alpha was deleted', r.stdout)
        self.assertEqual({k: v for k, v in self.installed().items() if k.startswith(('alpha', 'beta', 'other'))},
                         {'alpha-lib': '2.1-r3', 'beta': '1.0-r1', 'other': '1.0-r1'})
        self.assertIsNone(self.record('alpha'))
        rec = self.record('beta')
        self.assertEqual((rec['version'], rec['packages'], rec['group']), ('1.0-1', ['alpha-lib', 'beta'], 'proxy'))
        self.assertEqual(self.sh('ls -A %s' % KEPT).stdout.split(), ['beta.fusion-ext.zip'])
        self.assertEqual(self.kept('beta'), hashlib.sha256(self.beta.read_bytes()).hexdigest())
        # Alpha's configuration is gone (alpha-lib's default came back with Beta), the rest stays
        for gone in ('/etc/config/alpha', '/etc/config/alpha-made', '/etc/alpha', ORPH + '/alpha', ORPH + '/alpha-extra'):
            self.assertFalse(self.exists(gone), gone)
        self.assertEqual(self.read('/etc/config/net'), 'generated\n')
        self.assertEqual(self.read('/etc/config/alpha-lib'), 'alpha-lib 2.1-r3 default\n')
        self.assertEqual(self.read('/etc/config/beta'), 'beta 1.0-r1 default\n')
        self.assertEqual(self.read('/etc/config/other'), 'other 1.0-r1 default\n')
        self.assertEqual(self.read('/etc/shared/other.conf'), 'other 1.0-r1 default\n')
        self.assertEqual(self.read(ORPH + '/unrelated'), 'unrelated\n')
        for left in (SWITCH, DIR + '/.switch', DIR + '/.transaction.json'):
            self.assertFalse(self.exists(left), left)
        # checked first (Alpha's removal and Beta with Alpha there), then Alpha removed, then Beta in one transaction
        def step(c):
            return ('--simulate' in c, 'del' if 'del' in c else 'add')
        self.assertEqual([step(c) for c in self.calls()],
                         [(True, 'del'), (True, 'add'), (False, 'del'), (True, 'add'), (False, 'add')])
        self.assertEqual(self.calls()[2][-2:], ['alpha', 'alpha-lib'])
        # and Beta is removed like any other extension
        self.assertEqual(self.ext('remove', 'beta').returncode, 0)
        self.assertNotIn('alpha-lib', self.installed())

    def test_switch_and_remove_delete_what_the_removal_scripts_leave_in_tmp(self):
        # OpenClash's pre-deinstall copies its settings and data to /tmp for an upgrade and nothing deletes them: the
        # removal scripts here do the same; what was in /tmp before, hidden entries and pipes stay
        self.addCleanup(self.sh, 'rm -rf /tmp/keep-me /tmp/.alpha-hidden /tmp/alpha.fifo /tmp/alpha.bak /tmp/alpha-data '
                        '/tmp/beta.bak /fake/state/remove-alpha /fake/state/remove-beta', False)
        self.sh("echo before > /tmp/keep-me && "
                "printf 'cp /etc/config/alpha /tmp/alpha.bak; cp -r /etc/alpha /tmp/alpha-data; : > /tmp/.alpha-hidden; "
                "mkfifo /tmp/alpha.fifo\\n' > /fake/state/remove-alpha && "
                "printf 'cp /etc/config/beta /tmp/beta.bak\\n' > /fake/state/remove-beta")
        r = self.ext('install', '--switch', '/pkgs/' + self.beta.name)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('Deleted what the removal of Alpha left in /tmp / 已删除卸载 Alpha 时留在 /tmp 的文件: '
                      '/tmp/alpha-data /tmp/alpha.bak\n', r.stdout)
        for gone in ('/tmp/alpha.bak', '/tmp/alpha-data'):
            self.assertFalse(self.exists(gone), gone)
        self.assertEqual(self.read('/tmp/keep-me'), 'before\n')
        for stays in ('/tmp/.alpha-hidden', '/tmp/alpha.fifo'):
            self.assertTrue(self.exists(stays), stays)
        r = self.ext('remove', 'beta')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('/tmp/beta.bak\n', r.stdout)
        self.assertFalse(self.exists('/tmp/beta.bak'))
        self.assertEqual(self.read('/tmp/keep-me'), 'before\n')

    def test_a_failed_installation_puts_the_old_extension_and_its_configuration_back(self):
        for mode in ('add-fail-once', 'script-fail-once'):
            with self.subTest(mode=mode):
                self.setUp()   # the fake apk leaves a removed package's files behind; real apk does not
                self.mode(mode)
                r = self.ext('install', '--switch', '/pkgs/' + self.beta.name)
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn('apk could not install Beta', r.stderr)
                self.assertIn('Alpha 1.0-1 and its configuration are back', r.stderr)
                self.assertIn('已恢复 Alpha 1.0-1 和它的配置', r.stderr)
                self.assertIn('Restoring / 正在恢复: Alpha 1.0-1', r.stdout)
                self.assertAlpha()

    def test_a_failed_removal_changes_nothing(self):
        self.mode('del-fail')
        r = self.ext('install', '--switch', '/pkgs/' + self.beta.name)
        self.assertEqual(r.returncode, 1)
        self.assertIn('apk could not remove Alpha (exit 1); Alpha and its configuration are as they were', r.stderr)
        self.assertAlpha()

    def test_no_switch_without_a_kept_package_to_go_back_to(self):
        self.sh('rm %s/alpha.fusion-ext.zip' % KEPT)   # installed by fusion-1.0.0
        r = self.ext('install', '--switch', '/pkgs/' + self.beta.name)
        self.assertEqual(r.returncode, 1)
        self.assertIn('Alpha 1.0-1 has no kept package to go back to if the switch fails (no kept package), so it is not '
                      'replaced; install the same version again once to keep it, or remove it first: mu300-ext remove alpha',
                      r.stderr)
        self.assertNotIn('del', ' '.join(' '.join(c) for c in self.calls()))
        self.assertEqual(self.record('alpha')['version'], '1.0-1')
        self.assertEqual(self.alpha_configuration(), self.configuration)

    def cut_short(self, stage):
        """The state a switch to Beta leaves when the power goes at STAGE."""
        alpha = self.record('alpha')
        beta = extlib.load_extension(self.beta)
        # what the switch saved (configuration() in mu300-ext)
        saved = ['/etc/config/alpha', ORPH + '/alpha', ORPH + '/alpha-extra', '/etc/config/alpha-lib', '/etc/alpha']
        self.sh('mkdir -p %s/.switch/saved' % DIR)
        for path in saved:
            self.sh('mkdir -p %s/.switch/saved%s && cp -a %s %s/.switch/saved%s' % (DIR, os.path.dirname(path), path, DIR, path))
        sw = {'format': 1, 'stage': stage, 'from': alpha, 'saved': saved, 'time': 0,
              'to': {'id': 'beta', 'name': 'Beta', 'version': '1.0-1', 'manifest_sha256': beta.manifest_sha256}}
        self.sh("cat > %s <<'EOF'\n%s\nEOF" % (SWITCH, json.dumps(sw)))
        self.sh('mv %s/alpha.fusion-ext.zip %s/.switch/alpha.fusion-ext.zip' % (KEPT, DIR))
        if stage != 'saving':
            self.sh('PATH=/fake-bin:$PATH apk del alpha alpha-lib >/dev/null && rm %s/alpha.json && rm -rf %s'
                    % (DIR, ' '.join(saved)))

    def test_a_switch_cut_short_is_undone_at_the_next_run(self):
        for stage in ('saving', 'removing', 'installing'):
            with self.subTest(stage=stage):
                self.cut_short(stage)
                self.assertEqual(self.ext('list').returncode, 0)   # list changes nothing
                self.assertIsNotNone(self.read(SWITCH))
                r = self.ext('install-pending')
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn('An interrupted switch from alpha to beta is undone', r.stdout)
                self.assertAlpha()

    def test_a_switch_cut_short_after_the_new_record_only_cleans_up(self):
        self.assertEqual(self.ext('install', '--switch', '/pkgs/' + self.beta.name).returncode, 0)
        state = (self.read('/lib/apk/db/installed'), self.world())
        sw = {'format': 1, 'stage': 'installing', 'from': {'id': 'alpha', 'packages': ['alpha']}, 'saved': ['/etc/config/alpha'],
              'time': 0, 'to': {'id': 'beta', 'manifest_sha256': self.record('beta')['manifest_sha256']}}
        self.sh("mkdir -p %s/.switch/saved/etc/config && echo old > %s/.switch/saved/etc/config/alpha && "
                "cat > %s <<'EOF'\n%s\nEOF" % (DIR, DIR, SWITCH, json.dumps(sw)))
        self.assertEqual(self.ext('install-pending').returncode, 0)
        self.assertEqual((self.read('/lib/apk/db/installed'), self.world()), state)
        self.assertIsNone(self.read('/etc/config/alpha'))
        for left in (SWITCH, DIR + '/.switch'):
            self.assertFalse(self.exists(left), left)

    def test_an_unreadable_switch_record_is_kept_and_stops_further_switches(self):
        self.sh("echo '{\"format\": 1, \"from\": {\"id\": \"alpha\", \"packages\": []}, \"to\": {\"id\": \"beta\"}, "
                "\"saved\": [\"/etc/../root\"]}' > %s" % SWITCH)
        r = self.ext('install-pending')
        self.assertIn('unreadable', r.stderr)
        self.assertIsNotNone(self.read(DIR + '/.switch-failed.json'))
        self.assertIsNotNone(self.read('/root/installed.orig'))
        r = self.ext('install', '--switch', '/pkgs/' + self.beta.name)
        self.assertEqual(r.returncode, 1)
        self.assertIn('An earlier switch could not be undone', r.stderr)
        self.assertEqual(self.record('alpha')['version'], '1.0-1')


@unittest.skipUnless(IMAGE and BUSYBOX, REASON)
class Bundle(Container):
    """An extension bundle: its signed catalog (verified by fusion-update's helper) and the packages it lists; one is
    chosen by id and installed like any package. inspect says what a package or a bundle offers this system."""

    def setUp(self):
        if not self.key or not self.python:
            self.skipTest('needs ssh-keygen on the host and python3 in the image (an image root, not the base)')
        super().setUp()
        self.alpha = self.package('alpha', key=self.key, filename='alpha-1.0-1.fusion-ext.zip')
        self.beta = self.package('beta', key=self.key, filename='beta-1.0-1.fusion-ext.zip')
        self.gamma = self.package('gamma', group=None, key=self.key, platforms=['ums9632'], filename='gamma-1.0-1.fusion-ext.zip')
        self.packages = [self.alpha, self.beta, self.gamma]

    def inspect(self, path, *flags):
        r = self.ext('inspect', '--json', *flags, '/pkgs/' + path.name)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def test_inspect_install_and_switch_from_a_bundle(self):
        path = bundle(self.host / 'pkgs', self.packages, self.key)
        found = self.inspect(path)
        self.assertEqual((found['kind'], found['signer'], found['published'], found['other']),
                         ('bundle', 'fusion-test', '2026-12-10', 1))
        self.assertEqual(sorted(found['extensions']), ['alpha', 'beta'])
        self.assertEqual({k: found['extensions']['alpha'][k] for k in ('name', 'version', 'group', 'installed', 'present', 'conflict')},
                         {'name': 'Alpha', 'version': '1.0-1', 'group': 'proxy', 'installed': None, 'present': False,
                          'conflict': None})
        self.assertEqual(found['file']['bytes'], path.stat().st_size)
        self.assertEqual(found['target'], {'openwrt': '25.12.6', 'arch': 'aarch64_generic', 'platform': 'ums9620',
                                           'system': None})
        self.assertIn('alpha\t1.0-1\tAlpha\tgroup proxy\tnew', self.ext('inspect', '/pkgs/' + path.name).stdout)
        self.assertEqual(self.calls(), [])
        r = self.ext('install', '/pkgs/' + path.name, 'alpha', unsigned=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('catalog signed by / 扩展合集 2026-12-10，索引签名者: fusion-test', r.stdout)
        self.assertEqual((self.record('alpha')['signer'], self.kept('alpha')),
                         ('fusion-test', hashlib.sha256(self.alpha.read_bytes()).hexdigest()))
        found = self.inspect(path)
        self.assertEqual((found['extensions']['alpha']['present'], found['extensions']['beta']['conflict']),
                         (True, {'id': 'alpha', 'name': 'Alpha', 'version': '1.0-1'}))
        r = self.ext('install', '/pkgs/' + path.name, 'beta', unsigned=False)
        self.assertIn('Beta cannot be installed together with Alpha', r.stderr)
        r = self.ext('install', '--switch', '/pkgs/' + path.name, 'beta', unsigned=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.record('alpha'), self.record('beta')['version']), (None, '1.0-1'))
        # an id is needed, and it must be one for this system
        r = self.ext('install', '/pkgs/' + path.name)
        self.assertEqual(r.returncode, 2)
        self.assertIn('Name the extension to install from the bundle', r.stderr)
        r = self.ext('install', '/pkgs/' + path.name, 'gamma')
        self.assertEqual(r.returncode, 1)
        self.assertIn('The bundle has no package of gamma for this system (OpenWrt 25.12.6, aarch64_generic, ums9620)', r.stderr)
        self.sh('mkdir -p /etc/mu300 && echo u30pro > /etc/mu300/platform')
        self.assertEqual(sorted(self.inspect(path)['extensions']), ['alpha', 'beta', 'gamma'])

    def test_a_bundle_lists_what_needs_a_newer_system(self):
        delta = self.package('delta', group=None, key=self.key, min_system='fusion-1.4.0', filename='delta-1.0-1.fusion-ext.zip')
        path = bundle(self.host / 'pkgs', [self.alpha, delta], self.key)
        record = "mkdir -p /etc/mu300 && echo '{\"private_version\": \"%s-r20261220.120000-gabc\"}' > /etc/mu300/release.json"
        self.sh(record % 'fusion-1.3.4')
        found = self.inspect(path)
        self.assertEqual({i: e['needs_system'] for i, e in found['extensions'].items()}, {'alpha': None, 'delta': 'fusion-1.4.0'})
        self.assertEqual(found['target']['system'], 'fusion-1.3.4')
        self.assertIn('needs system fusion-1.4.0 or newer', self.ext('inspect', '/pkgs/' + path.name).stdout)
        r = self.ext('install', '/pkgs/' + path.name, 'delta', unsigned=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn('Delta needs system fusion-1.4.0 or newer, but this system is fusion-1.3.4', r.stderr)
        self.assertEqual(self.ext('install', '/pkgs/' + path.name, 'alpha', unsigned=False).returncode, 0)
        # alone it is refused outright: there is nothing else to choose
        r = self.ext('inspect', '--json', '/pkgs/' + delta.name)
        self.assertEqual((r.returncode, r.stdout), (1, ''))
        self.assertIn('Delta needs system fusion-1.4.0 or newer', r.stderr)
        self.sh(record % 'fusion-1.4.0')
        self.assertEqual(self.inspect(path)['extensions']['delta']['needs_system'], None)
        self.assertEqual(self.inspect(delta)['extensions']['delta']['needs_system'], None)
        r = self.ext('install', '/pkgs/' + path.name, 'delta', unsigned=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_bundle_unlike_its_catalog_is_refused(self):
        def tamper(members):
            name, data = members[2]
            members[2] = (name, data[:100] + bytes([data[100] ^ 1]) + data[101:])

        def directory(members):
            info = zipfile.ZipInfo('docs/', (2026, 12, 10, 0, 0, 0))
            info.external_attr = 0o40755 << 16
            members.append((info, b''))
        cases = {
            'tampered': (dict(mutate=tamper), 'SHA-256 of alpha-1.0-1.fusion-ext.zip differs from the bundle catalog'),
            'unlisted': (dict(mutate=lambda m: m.append(('notes.txt', b'x'))), 'Unlisted file in the bundle: notes.txt'),
            'missing': (dict(mutate=lambda m: m.pop(3)), 'Listed package is missing from the bundle: beta-1.0-1.fusion-ext.zip'),
            'nested': (dict(mutate=lambda m: m.append(('more/alpha.zip', b'x'))), 'Unexpected path in the bundle'),
            'directory': (dict(mutate=directory), 'Unexpected directory in the bundle: docs/'),
            'unsigned': (dict(mutate=lambda m: m.pop(1)), 'The bundle catalog is not signed'),
            'stranger': (dict(key=self.other_key), 'The bundle catalog is not valid: '),
            'purpose': (dict(namespace=extlib.NAMESPACE), 'The bundle catalog is not valid: Signature is for another purpose'),
        }
        for label, (kwargs, message) in cases.items():
            with self.subTest(label):
                self.setUp()
                options = dict(kwargs)
                path = bundle(self.host / 'pkgs', self.packages, options.pop('key', self.key), **options)
                for command in (['install', '/pkgs/' + path.name, 'alpha'], ['inspect', '/pkgs/' + path.name]):
                    r = self.ext(*command, unsigned=False)
                    self.assertEqual(r.returncode, 1, r.stdout)
                    self.assertIn(message, r.stderr)
                self.assertEqual(self.calls(), [])
                self.assertUnchanged()
                # the release tool's reader refuses it too
                signers = 'fusion-test namespaces="%s" %s\n' % (CATALOG['NAMESPACE'], public_line(self.key))
                with self.assertRaises(ValueError):
                    CATALOG['read_bundle'](path, signers, fusion_signature.verify)

    def test_inspect_a_package(self):
        found = self.inspect(self.alpha)
        self.assertEqual((found['kind'], found['signer'], sorted(found['extensions'])), ('package', 'fusion-test', ['alpha']))
        self.assertEqual(found['extensions']['alpha']['description'], {'en': 'test extension'})
        unsigned = self.package('delta', group=None, filename='delta-1.0-1.fusion-ext.zip')
        r = self.ext('inspect', '--json', '/pkgs/' + unsigned.name)
        self.assertEqual((r.returncode, r.stdout), (1, ''))
        self.assertIn('This extension package is not signed', r.stderr)
        self.assertEqual(self.inspect(unsigned, '--allow-unsigned')['signer'], None)
        other = self.package('epsilon', group=None, key=self.key, openwrt='24.10.4', filename='epsilon-1.0-1.fusion-ext.zip')
        r = self.ext('inspect', '/pkgs/' + other.name)
        self.assertIn('Epsilon is built for OpenWrt 24.10.4', r.stderr)
        # a package file named for another id is refused before anything changes
        r = self.ext('install', '/pkgs/' + self.alpha.name, 'beta', unsigned=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn('is not the package of beta that was asked for', r.stderr)
        self.assertUnchanged()


class Delivery(unittest.TestCase):
    """The image build ships the tool, its boot service and the extractor it uses (no container needed)."""

    def test_build_installs_enables_and_checks_the_tool(self):
        build_script = (TOP / 'openwrt/build-rootfs.sh').read_text(encoding='utf-8')
        self.assertTrue(TOOL.read_text(encoding='utf-8').startswith('#!/usr/bin/ucode\n'))
        self.assertIn('chmod 0755 $R/opt/mu300/bin/mu300-ext $R/etc/init.d/mu300-extensions', build_script)
        self.assertRegex(build_script, r'for s in [^;]* mu300-extensions [^;]*; do\n *n=\$\(sed -n "s/\^START=//p"')
        self.assertRegex(build_script, r'for c in [^;]* mu300-ext; do ln -sf /opt/mu300/bin/\$c \$R/usr/bin/\$c; done')
        # the extractor is the unzip applet of the full busybox every release carries (a required release input)
        self.assertIn('chroot "$R" /opt/mu300/bin/busybox --list | grep -qx unzip ||', build_script)
        self.assertIn('chroot "$R" /usr/bin/ucode /opt/mu300/bin/mu300-ext list >/dev/null ||', build_script)
        self.assertIn("const BUSYBOX = '/opt/mu300/bin/busybox';", TOOL.read_text(encoding='utf-8'))
        self.assertIn("Missing NTP startup dependency: opt/mu300/bin/busybox", (TOP / 'tools/stage-ntp.py').read_text(encoding='utf-8'))
        self.assertLess(build_script.index('cp /in/busybox $R/opt/mu300/bin/busybox'),
                        build_script.index('grep -qx unzip'))

    def test_boot_service_runs_once_in_the_background(self):
        init = (TOP / 'openwrt/overlay/etc/init.d/mu300-extensions').read_text(encoding='utf-8')
        self.assertIn('START=99\nUSE_PROCD=1\n', init)
        self.assertIn('procd_set_param command /opt/mu300/bin/mu300-ext install-pending', init)
        self.assertNotIn('respawn', init)
        self.assertIn('waiting || return 0', init)

    def test_executable_in_git_and_identical_in_both_trees(self):
        files = ['openwrt/overlay/opt/mu300/bin/mu300-ext', 'openwrt/overlay/etc/init.d/mu300-extensions',
                 'tests/fixtures/fake-apk', 'tests/test_mu300_ext.py']
        pro = TOP / 'platforms/ums9632'
        for name in files:
            # The UMS9632 image takes these from the repository (u30pro-package copies openwrt/overlay).
            self.assertFalse((pro / name).exists(), name)
        git = subprocess.run(['git', '-C', str(TOP), 'ls-files', '-s', '--', *files[:3]], capture_output=True, text=True)
        if git.returncode == 0 and git.stdout.strip():
            modes = {line.split()[3]: line.split()[0] for line in git.stdout.splitlines()}
            self.assertEqual(set(modes.values()), {'100755'}, modes)

    def test_u30pro_product_image_ships_it_too(self):
        # The U30 Pro / F50 Pro root is assembled by tools/u30pro-package.py, not by build-rootfs.sh.
        for base in (TOP, TOP / 'platforms/ums9632'):
            package = base / 'tools/u30pro-package.py'
            if not package.is_file():
                continue
            text = package.read_text(encoding='utf-8')
            self.assertRegex(text, r"copy_tree\((TOP|REPO) / 'openwrt/overlay', ROOT\)")
            self.assertIn("'mu300-user-packages','mu300-extensions'", text)
            self.assertIn("if 'unzip' not in applets:raise ValueError", text)
            check = (base / 'tools/test-u30pro-root.py').read_text(encoding='utf-8')
            self.assertIn("'opt/mu300/bin/mu300-ext':'openwrt/overlay/opt/mu300/bin/mu300-ext'", check)
            self.assertIn("'etc/init.d/mu300-extensions':'openwrt/overlay/etc/init.d/mu300-extensions'", check)
            self.assertIn("(ROOT/'etc/rc.d/S99mu300-extensions').is_symlink()", check)
            self.assertIn("'/opt/mu300/bin/mu300-ext']", check)


def symlink(name):
    info = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
    info.external_attr = 0o120777 << 16
    return info


@unittest.skipUnless(IMAGE and BUSYBOX, REASON)
class Parity(Container):
    """The device refuses what installer/backend/extension.py refuses, with the same English wording."""

    def test_same_verdict_and_message(self):
        def replace_manifest(**over):
            def mutate(members):
                data = json.loads(members[0][1])
                data.update(over)
                members[0] = ('extension.json', json.dumps(data).encode())
            return mutate

        def drop(key):
            def mutate(members):
                data = json.loads(members[0][1])
                del data[key]
                members[0] = ('extension.json', json.dumps(data).encode())
            return mutate

        def encrypted(path):
            # zipfile clears the flags it writes: set "encrypted" on the license in both headers afterwards
            data = bytearray(path.read_bytes())
            name = b'LICENSES/alpha.txt'
            central = data.rindex(b'PK' + bytes([1, 2]), 0, data.rindex(name))
            local = int.from_bytes(data[central + 42:central + 46], 'little')
            data[central + 8] |= 1
            data[local + 6] |= 1
            path.write_bytes(bytes(data))

        def bzip2(members):
            info = zipfile.ZipInfo('LICENSES/alpha.txt', (2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_BZIP2
            members[-1] = (info, b'MIT License')

        def size(members):
            data = json.loads(members[0][1])
            data['packages'][0]['bytes'] += 1
            members[0] = ('extension.json', json.dumps(data).encode())

        def truncate(path):
            path.write_bytes(path.read_bytes()[:-30])

        good = manifest('alpha', [('alpha', '1.0-r1')])
        cases = {
            'tampered': dict(mutate=lambda m: m.__setitem__(1, (m[1][0], m[1][1][:-1] + b'X'))),
            'size': dict(mutate=size),
            'missing apk': dict(mutate=lambda m: m.pop(1)),
            'extra file': dict(mutate=lambda m: m.append(('README', b'x'))),
            'traversal': dict(mutate=lambda m: m.append(('LICENSES/../../x', b'x'))),
            'backslash': dict(mutate=lambda m: m.append(('LICENSES\\x', b'x'))),
            'drive': dict(mutate=lambda m: m.append(('C:/x', b'x'))),
            'control': dict(mutate=lambda m: m.append(('LICENSES/a\x01', b'x'))),
            'symlink': dict(mutate=lambda m: m.append((symlink('LICENSES/link'), b'/etc/shadow'))),
            'duplicate': dict(mutate=lambda m: m.append(('LICENSES/alpha.txt', b'again'))),
            'case duplicate': dict(mutate=lambda m: m.append(('licenses/ALPHA.txt', b'again'))),
            'directory': dict(mutate=lambda m: m.append(('etc/', b''))),
            'encrypted': dict(raw=encrypted),
            'compression': dict(mutate=bzip2),
            'no manifest': dict(mutate=lambda m: m.pop(0)),
            'not json': dict(mutate=lambda m: m.__setitem__(0, ('extension.json', b'{"format": 1,'))),
            'not utf-8': dict(mutate=lambda m: m.__setitem__(0, ('extension.json', b'{"x": "\xff"}'))),
            'not an object': dict(mutate=lambda m: m.__setitem__(0, ('extension.json', b'[1]'))),
            'not a zip': dict(raw=lambda p: p.write_bytes(b'plain text, not an archive' * 4)),
            'truncated': dict(raw=truncate),
            'format 2': dict(mutate=replace_manifest(format=2)),
            'format 1.0': dict(mutate=replace_manifest(format=1.0)),
            'bad id': dict(mutate=replace_manifest(id='Bad Id')),
            'long id': dict(mutate=replace_manifest(id='a' * 33)),
            'bad group': dict(mutate=replace_manifest(group='Proxy!')),
            'no packages': dict(mutate=replace_manifest(packages=[])),
            'package not object': dict(mutate=replace_manifest(packages=['apk/x.apk'])),
            'package outside apk': dict(mutate=replace_manifest(packages=[{**good['packages'][0], 'file': 'bin/x.apk'}])),
            'package nested': dict(mutate=replace_manifest(packages=[{**good['packages'][0], 'file': 'apk/a/x.apk'}])),
            'bad sha': dict(mutate=replace_manifest(packages=[{**good['packages'][0], 'sha256': 'A' * 64}])),
            'zero bytes': dict(mutate=replace_manifest(packages=[{**good['packages'][0], 'bytes': 0}])),
            'bool bytes': dict(mutate=replace_manifest(packages=[{**good['packages'][0], 'bytes': True}])),
            'listed twice': dict(mutate=replace_manifest(packages=[good['packages'][0]] * 2)),
            'no sources': dict(mutate=replace_manifest(sources=[])),
            'source without url': dict(mutate=replace_manifest(sources=[{'name': 'a', 'license': 'MIT'}])),
            'empty platforms': dict(mutate=replace_manifest(platforms=[])),
            'duplicate world': dict(mutate=replace_manifest(world=['alpha', 'alpha'])),
            'bad world': dict(mutate=replace_manifest(world=['alpha beta'])),
            'newline world': dict(mutate=replace_manifest(world=['alpha\nbeta'])),
            'no name': dict(mutate=drop('name')),
            'blank name': dict(mutate=replace_manifest(name='   ')),
            'long name': dict(mutate=replace_manifest(name='n' * 65)),
            'bad version': dict(mutate=replace_manifest(version='1.0 beta')),
            'long description': dict(mutate=replace_manifest(description='d' * 1025)),
            'bad openwrt': dict(mutate=replace_manifest(openwrt='')),
            'bad min_system': dict(mutate=replace_manifest(min_system='1.4.0')),
            'min_system number': dict(mutate=replace_manifest(min_system=14)),
            'newline min_system': dict(mutate=replace_manifest(min_system='fusion-1.4.0\n')),
            'long min_system': dict(mutate=replace_manifest(min_system='fusion-1.4.0-' + 'a' * 60)),
            'big signature': dict(mutate=lambda m: m.insert(1, (extlib.SIGNATURE, b'x' * (extlib.MAX_SIGNATURE_BYTES + 1)))),
            'signature directory': dict(mutate=lambda m: m.append((extlib.SIGNATURE + '/', b''))),
        }
        problems = []
        for label, kwargs in cases.items():
            self.setUp()
            path = self.package(**kwargs)
            try:
                extlib.load_extension(path)
                expected = None
            except extlib.ExtensionError as exc:
                expected = str(exc).split(' / ')[0]
            r = self.ext('check', '/pkgs/' + path.name)
            got = r.stderr.strip().removeprefix('mu300-ext: ')
            if expected is None:
                problems.append('%s: the installer accepts it' % label)
            elif r.returncode != 1 or self.calls():
                problems.append('%s: the device did not refuse it (%d): %s' % (label, r.returncode, r.stdout + r.stderr))
            elif not got.startswith(prefix(expected)):
                problems.append('%s: installer "%s", device "%s"' % (label, expected, got))
        self.assertEqual(problems, [])
        # long but valid UTF-8 text counts characters, as Python does
        path = self.package(description='说' * 1000)
        extlib.load_extension(path)
        self.assertEqual(self.ext('check', '/pkgs/' + path.name).returncode, 0)


def prefix(message):
    """Python prints repr(); the device prints JSON: compare up to the quoted value."""
    for quote in ("'", '"', '('):
        if quote in message:
            message = message.split(quote)[0]
    return message


REAL = IMAGE and BUSYBOX and os.environ.get('MU300_TEST_EXTENSIONS') and os.environ.get('MU300_TEST_DEFAULT_ROOTFS')
REAL_REASON = REASON + ', MU300_TEST_EXTENSIONS and MU300_TEST_DEFAULT_ROOTFS'


class DefaultImage(Container):
    """The default image's package database in the container, and the built packages in /pkgs; the real apk."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        default = cls.host / 'default'
        wanted = ('lib/apk/db/installed', 'lib/apk/db/scripts.tar.gz', 'lib/apk/db/triggers', 'etc/apk/world',
                  'etc/apk/arch', 'etc/openwrt_release', 'etc/mu300/image-packages', 'etc/mu300/platform')
        with tarfile.open(os.environ['MU300_TEST_DEFAULT_ROOTFS']) as tar:
            for member in tar:
                name = member.name.removeprefix('./')
                if name in wanted and member.isfile():
                    target = default / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(tar.extractfile(member).read())
        for path in Path(os.environ['MU300_TEST_EXTENSIONS']).glob('*.fusion-ext.zip'):
            (cls.host / 'pkgs' / path.name).write_bytes(path.read_bytes())
        engine('cp', str(default) + '/.', cls.name + ':/', check=True)
        cls.sh('cp /lib/apk/db/installed /root/installed.orig && cp /etc/apk/world /root/world.orig')

    def setUp(self):
        self.sh('rm -rf /etc/mu300/extensions /var/lock/mu300-ext.lock /tmp/mu300-ext-*')


@unittest.skipUnless(REAL, REAL_REASON)
class RealPackages(DefaultImage):
    """The built packages against the default image's package database, with the real apk (simulation only)."""

    def test_each_package_resolves_alone_against_the_default_image(self):
        packages = sorted(p.name for p in (self.host / 'pkgs').glob('*.fusion-ext.zip'))
        self.assertTrue(packages)
        for name in packages:
            with self.subTest(name):
                ext = extlib.load_extension(self.host / 'pkgs' / name)
                r = self.ext('check', '/pkgs/' + name, apk=False)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn('%d new packages' % len(ext.packages), r.stdout)
                self.assertIsNone(self.read(DIR))


@unittest.skipUnless(REAL, REAL_REASON)
class RealReinstall(DefaultImage):
    """Each built package installed for real and its configuration edited; then the state a full system update leaves:
    the packages gone without their scripts running, what fusion-update carries over from the previous system
    (extensions_carry), and the package installed again from pending/. The edited files and the files the user added
    are kept, mu300-ext drops the defaults apk set aside, and the extension's own /etc directories end with the same
    files as before; what nobody changed was not carried but comes from the package."""

    def etc_owners(self):
        """{/etc file: package} from the package database."""
        owners, name, folder = {}, None, None
        for line in self.read('/lib/apk/db/installed').splitlines():
            tag, value = line[:2], line[2:]
            if not line:
                name = folder = None
            elif tag == 'P:':
                name = value
            elif tag == 'F:':
                folder = value
            elif tag == 'R:' and name and folder and (folder + '/').startswith('etc/'):
                owners['/%s/%s' % (folder, value)] = name
        return owners

    def test_each_package_keeps_edited_configuration_when_installed_again(self):
        packages = sorted(p.name for p in (self.host / 'pkgs').glob('*.fusion-ext.zip'))
        self.assertTrue(packages)
        for name in packages:
            ext = extlib.load_extension(self.host / 'pkgs' / name)
            with self.subTest(name):
                try:
                    self.reinstall(name, ext)
                finally:
                    self.ext('remove', ext.id, apk=False)
                    self.sh('rm -rf %s' % DIR)

    def reinstall(self, name, ext):
        r = self.ext('install', '/pkgs/' + name, apk=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        mine = set(self.record(ext.id)['packages'])
        owners = self.etc_owners()
        owned = sorted(f for f, p in owners.items() if p in mine)
        configs = [f for f in owned if f.startswith('/etc/config/')]
        top = lambda f: '/'.join(f.split('/')[:3])
        # the extension's own /etc directories: no other package has a file there
        folders = sorted({top(f) for f in owned} - {top(f) for f, p in owners.items() if p not in mine} - {'/etc/config'})
        self.assertTrue(configs, owned)
        # a UCI setting in each configuration (package scripts may `uci commit`, which keeps settings only), a line
        # appended to text files of the package's own /etc directories, and a file the user added there
        uci = [f.rsplit('/', 1)[1] for f in configs]
        for config in uci:
            self.sh('uci set %s.mu300test=mu300test && uci set %s.mu300test.marker=kept && uci commit %s'
                    % (config, config, config))
        inside = [f for f in owned if any(f.startswith(d + '/') for d in folders)]
        edited = [f for f in inside if f.endswith(('.list', '.yaml', '.yml', '.conf', '.sh', '.txt', '.json'))][:3]
        for path in edited:
            self.sh("echo '# edited by the reinstall test' >> %s" % path)
        added = ['%s/user-added-by-test' % d for d in folders]
        for path in added:
            self.sh("echo 'user data' > %s" % path)

        def state():
            sums = self.sh('sha256sum %s' % ' '.join(edited + added), check=False).stdout if edited + added else ''
            return ({c: self.sh('uci -q get %s.mu300test.marker' % c, check=False).stdout.strip() for c in uci},
                    sorted(sums.splitlines()))
        expected = state()
        self.assertEqual(set(expected[0].values()), {'kept'})
        self.assertEqual(len(expected[1]), len(edited + added))
        before = self.contents(folders)
        left = set(self.full_update(name, mine, owned, folders))
        self.assertFalse(mine & set(self.installed()))
        self.assertEqual(state(), expected)
        self.assertEqual(self.contents(folders), {f: c for f, c in before.items() if f not in left})
        self.assertFalse(left - set(owned) or left & {*edited, *configs})
        r = self.ext('install-pending', apk=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.record(ext.id)['packages'], sorted(mine))
        self.assertIn('Configuration kept as it was, new defaults discarded', r.stdout)
        self.assertEqual(state(), expected)
        self.assertEqual(self.contents(folders), before)
        self.assertEqual(self.sh('find /etc -name "*.apk-new"').stdout.split(), [])
        print('\n  %s: kept %d configurations, %d edited and %d added files in %s; %d unchanged files left to the packages'
              % (ext.id, len(uci), len(edited), len(added), ' '.join(folders) or '-', len(left)))

    def contents(self, folders):
        """{path: SHA-256 of a file or target of a link} of everything below FOLDERS."""
        if not folders:
            return {}
        rows = self.sh('find %s -type f | xargs sha256sum; find %s -type l | while read -r l; do echo "$(readlink "$l")  $l"; done'
                       % (' '.join(folders), ' '.join(folders))).stdout.splitlines()
        return {path: content for content, path in (row.split('  ', 1) for row in rows)}

    def full_update(self, name, mine, owned, folders):
        """What a full system update does with the extension: this container's /etc is the previous system's, the new
        system is the container without the packages. Returns the files extensions_carry left to the packages."""
        old, new, staged = self.host / 'old', self.host / 'new', self.host / 'staged'
        for place in (old, new, staged):
            shutil.rmtree(place, ignore_errors=True)
            place.mkdir()
        (old / 'lib/apk/db').mkdir(parents=True)
        engine('cp', self.name + ':/etc', str(old), check=True)
        engine('cp', self.name + ':/lib/apk/db/installed', str(old / 'lib/apk/db/installed'), check=True)
        # mu300-update before it: /etc/config whole, the files of packages the image lacks set aside (upk_record)
        shutil.copytree(old / 'etc/config', new / 'etc/config', symlinks=True)
        aside, record = new / 'etc/mu300/orphaned-config/etc/config', new / 'etc/mu300/user-packages'
        aside.mkdir(parents=True)
        record.mkdir()
        for path in owned:
            if path.startswith('/etc/config/'):
                (new / path[1:]).rename(aside / path[len('/etc/config/'):])
        owners = self.etc_owners()
        (record / 'wanted').write_text(''.join(n + '\n' for n in sorted(mine)))
        (record / 'files').write_text(''.join('%s %s\n' % (owners[f], f[1:]) for f in owned))
        ident = json.loads(next((old / DIR[1:]).glob('*.json')).read_text())['id']
        shutil.copyfile(self.host / 'pkgs' / name, staged / (ident + '.fusion-ext.zip'))
        carry = runpy.run_path(str(self.host / 'helper' / HELPER.name))['extensions_carry'](old, new, staged)
        self.sh('apk --no-interactive --no-network --repositories-file /dev/null --no-scripts del %s >/dev/null && rm -rf %s'
                % (' '.join(sorted(mine)), ' '.join([DIR, *folders, *(f for f in owned if f.startswith('/etc/config/'))])))
        engine('cp', str(new / 'etc') + '/.', self.name + ':/etc/', check=True)
        return carry['left']


if __name__ == '__main__':
    unittest.main()
