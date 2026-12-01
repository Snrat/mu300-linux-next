"""mu300-ext, the on-device extension installer: the real ucode tool and busybox unzip in the target OpenWrt image,
with a fake apk on PATH (tests/fixtures/fake-apk) that models the container's package database and world file.

    MU300_TEST_RUNTIME_IMAGE=localhost/u30pro-rootfs:25.12.6 \
    MU300_TEST_BUSYBOX=<registered inputs>/busybox python3 -m unittest tests.test_mu300_ext

MU300_TEST_BUSYBOX is the full static busybox the images ship as /opt/mu300/bin/busybox (tools/build-release.py
requires it as the input `busybox`); the runtime image's own busybox has no unzip. With MU300_TEST_EXTENSIONS (a
directory of built *.fusion-ext.zip) and MU300_TEST_DEFAULT_ROOTFS (the default image's mu300-openwrt.tar.gz),
RealPackages also runs `mu300-ext check` with the real apk against the default image's package database.
The checks are those of installer/backend/extension.py; Parity holds both to the same verdict and wording.
"""
import hashlib
import io
import json
import os
from pathlib import Path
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
sys.path.insert(0, str(TOP / 'installer'))
from backend import extension as extlib  # noqa: E402

IMAGE = os.environ.get('MU300_TEST_RUNTIME_IMAGE')
BUSYBOX = os.environ.get('MU300_TEST_BUSYBOX')
REASON = 'set MU300_TEST_RUNTIME_IMAGE (target ucode/apk image) and MU300_TEST_BUSYBOX (full busybox with unzip)'
STORE = os.environ.get('MU300_TEST_PACKAGE_DIR')  # optional: a host directory the engine can mount (default: tmp)
DIR = '/etc/mu300/extensions'


def apk_bytes(name, version):
    return ('synthetic %s %s apk\n' % (name, version)).encode() * 40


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


def build(directory, ident='alpha', packages=None, group='proxy', mutate=None, raw=None, filename=None, **over):
    """Write <ident>.fusion-ext.zip like tools/build-extension.py (stored APKs, deflated text).
    `mutate(members)` edits the [(ZipInfo|name, bytes)] list; `raw(path)` rewrites the finished file."""
    packages = packages or [(ident, '1.0-r1')]
    data = manifest(ident, packages, group, **over)
    members = [('extension.json', (json.dumps(data, indent=2) + '\n').encode())]
    members += [('apk/%s-%s.apk' % nv, apk_bytes(*nv)) for nv in packages]
    members += [('LICENSES/%s.txt' % ident, b'MIT License')]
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
        engine('run', '-d', '--pull=never', '--platform', 'linux/arm64', '--network', 'none', '--name', cls.name,
               '-v', '%s:/opt/mu300/bin/mu300-ext:ro' % TOOL, '-v', '%s:/opt/mu300/bin/busybox:ro' % BUSYBOX,
               '-v', '%s:/fake-bin:ro' % fake, '-v', '%s:/pkgs' % (cls.host / 'pkgs'), *cls.mounts,
               IMAGE, 'sleep', '3600', check=True, stdout=subprocess.DEVNULL)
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

    def ext(self, *args, apk=True):
        env = ['-e', 'PATH=/fake-bin:/usr/sbin:/usr/bin:/sbin:/bin'] if apk else []
        return engine('exec', *env, self.name, 'ucode', '/opt/mu300/bin/mu300-ext', *args,
                      capture_output=True, text=True, timeout=600)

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
        listing = self.ext('list')
        self.assertIn('alpha\t1.0-1\tAlpha\tgroup proxy\t2/2', listing.stdout)
        rows = json.loads(self.ext('list', '--json').stdout)
        self.assertEqual([(x['id'], x['present']) for x in rows], [('alpha', 2)])
        again = self.ext('install', '/pkgs/' + path.name)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn('Already installed', again.stdout)
        self.assertEqual(len(self.calls()), 2)
        r = self.ext('remove', 'alpha')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIsNone(self.record('alpha'))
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
        # a different build of an installed id is not an upgrade path
        other = self.package('alpha', description='rebuilt', filename='alpha-2.fusion-ext.zip')
        r = self.ext('install', '/pkgs/' + other.name)
        self.assertIn('Another version of Alpha (1.0-1) is installed; remove it first', r.stderr)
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
        pro = TOP / 'platforms/u30pro'
        if pro.is_dir():
            for name in files:
                self.assertEqual((TOP / name).read_bytes(), (pro / name).read_bytes(), name)
            pro_build = (pro / 'openwrt/build-rootfs.sh').read_text(encoding='utf-8')
            for line in ('chmod 0755 $R/opt/mu300/bin/mu300-ext $R/etc/init.d/mu300-extensions',
                         'chroot "$R" /opt/mu300/bin/busybox --list | grep -qx unzip ||', ' mu300-extensions ',
                         'mu300-user-packages mu300-ext; do ln -sf'):
                self.assertIn(line, pro_build)
        git = subprocess.run(['git', '-C', str(TOP), 'ls-files', '-s', '--', *files[:3]], capture_output=True, text=True)
        if git.returncode == 0 and git.stdout.strip():
            modes = {line.split()[3]: line.split()[0] for line in git.stdout.splitlines()}
            self.assertEqual(set(modes.values()), {'100755'}, modes)

    def test_u30pro_product_image_ships_it_too(self):
        # The U30 Pro / F50 Pro root is assembled by tools/u30pro-package.py, not by build-rootfs.sh.
        for base in (TOP, TOP / 'platforms/u30pro'):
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


@unittest.skipUnless(IMAGE and BUSYBOX and os.environ.get('MU300_TEST_EXTENSIONS') and
                     os.environ.get('MU300_TEST_DEFAULT_ROOTFS'),
                     REASON + ', MU300_TEST_EXTENSIONS and MU300_TEST_DEFAULT_ROOTFS')
class RealPackages(Container):
    """The built packages against the default image's package database, with the real apk (simulation only)."""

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


if __name__ == '__main__':
    unittest.main()
