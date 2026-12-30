"""Retained roots can be rebuilt after archives/checkouts move; wrong roots cannot."""
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import unittest
import zipfile
from unittest import mock


TOP = Path(__file__).resolve().parents[1]
REPO = TOP.parents[1]  # repository root: shared sources
package = None
if os.name == 'posix':
    spec = importlib.util.spec_from_file_location('u30pro_package', TOP/'tools/u30pro-package.py')
    package = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(package)


class SourceCopyReached(Exception):
    pass


@unittest.skipUnless(os.name == 'posix', 'firmware staging runs on Linux')
class RetainedRoot(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)
        self.stage = self.work/'package-work/u30pro-release'
        self.root = self.stage/'root'
        (self.root/'etc/mu300').mkdir(parents=True)
        (self.root/'etc/mu300/platform').write_text('u30pro\n')
        (self.stage/'.owner').write_text(package.OWNER+'\n')
        self.state = {'base': package.BASE_SHA, 'step': 'packaged',
                      'release': str(self.work/'deleted-checkout/old.zip'),
                      'sha256': '0'*64}
        self.save()
        self.record(package.dependency_inputs())
        for name, value in [('WORK', self.work), ('STAGE', self.stage), ('ROOT', self.root)]:
            patcher = mock.patch.object(package, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(package, 'copy_tree', side_effect=SourceCopyReached)
        self.copy = patcher.start()
        self.addCleanup(patcher.stop)
        # This fixture deliberately has only a platform marker, not an APK
        # database/root filesystem. Dependency installation is a separate
        # stage; never run a real ARM64 Docker install in this source-copy test.
        self.lpac_install = mock.Mock()
        run_path = package.runpy.run_path

        def load(path, *args, **kwargs):
            result = run_path(path, *args, **kwargs)
            if Path(path) == REPO/'openwrt/stage-lpac.py':
                result['install'] = self.lpac_install
            elif Path(path) == TOP/'openwrt/stage-wifi.py':
                result['install'] = mock.Mock()
            return result

        # its own test below; here it would download the package
        self.target_packages = package.target_packages
        patcher = mock.patch.object(package, 'target_packages')
        self.target = patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(package.runpy, 'run_path', side_effect=load)
        patcher.start()
        self.addCleanup(patcher.stop)

    def save(self):
        (self.stage/'state.json').write_text(json.dumps(self.state))

    def record(self, inputs):
        (self.stage/package.DEPENDENCIES).write_text(json.dumps(inputs))

    def base(self, files):
        """A registered official base holding FILES ({name: text}); BASE and BASE_SHA name it."""
        path = self.work/'cache/base.tar.gz'
        path.parent.mkdir(parents=True, exist_ok=True)
        with package.tarfile.open(path, 'w:gz') as archive:
            for name, text in files.items():
                info = package.tarfile.TarInfo('./' + name)
                info.size, info.mode = len(text.encode()), 0o644
                archive.addfile(info, io.BytesIO(text.encode()))
        for name, value in (('BASE', path), ('BASE_SHA', package.digest(path))):
            patcher = mock.patch.object(package, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def step(self):
        return json.loads((self.stage/'state.json').read_text())['step']

    def test_root_without_a_dependency_record_stops_before_copy(self):
        # A root prepared before dependencies were recorded (the one that missed WireGuard).
        (self.stage/package.DEPENDENCIES).unlink()
        for refresh in (False, True):
            with self.subTest(refresh=refresh), self.assertRaisesRegex(ValueError, 'no readable record.*rebuild-root'):
                package.sources(refresh=refresh)
        self.copy.assert_not_called()
        self.lpac_install.assert_not_called()

    def test_changed_dependency_inputs_stop_before_copy(self):
        listed = package.dependency_inputs()
        older = [p for p in listed['packages'] if p not in ('wireguard-tools', 'luci-proto-wireguard')]
        cases = [
            (dict(listed, packages=older), 'packages added: wireguard-tools luci-proto-wireguard'),
            (dict(listed, packages=listed['packages'] + ['retired-package']), 'packages removed: retired-package'),
            (dict(listed, root_image='localhost/other-root:1'), 'root image localhost/other-root:1 -> '),
            (dict(listed, base='0'*64), 'different OpenWrt base'),
            (dict(listed, packages=list(reversed(listed['packages']))), 'package order changed'),
            (dict(listed, package_upgrades='0'*64), 'reviewed package upgrades changed'),
        ]
        for inputs, reason in cases:
            self.record(inputs)
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, re.escape(reason)):
                package.sources()
        (self.stage/package.DEPENDENCIES).write_text('{not json')
        with self.assertRaisesRegex(ValueError, 'no readable record'):
            package.sources()
        self.copy.assert_not_called()

    def test_package_stops_on_stale_dependencies_before_the_kernel_check(self):
        (self.stage/package.DEPENDENCIES).unlink()
        with mock.patch.object(package, 'verified_kernel') as kernel:
            with self.assertRaisesRegex(ValueError, 'rebuild-root'):
                package.package()
        kernel.assert_not_called()

    def test_dependencies_record_their_inputs_only_after_the_install(self):
        (self.stage/package.DEPENDENCIES).unlink()
        db = self.root/'lib/apk/db/installed'
        db.parent.mkdir(parents=True)
        db.write_text('P:dnsmasq-full\nV:2.91-r1\n\n')
        self.base({'lib/apk/db/installed': db.read_text()})
        self.state = {'base': package.BASE_SHA, 'step': 'base-extracted'}
        self.save()
        upgrade = mock.patch.object(package, 'upgrade_packages')
        # `apk update` only fetches the indexes: after its failure the next build installs on the same root
        offline = package.subprocess.CalledProcessError(1, ['apk', 'update'])
        with mock.patch.object(package.subprocess, 'run', side_effect=[offline]*3), upgrade as upgraded:
            with self.assertRaises(package.subprocess.CalledProcessError):
                package.dependencies()
        self.assertEqual(self.step(), 'base-extracted')
        # `apk add` changes the root: its failure leaves the mark and no record, and the next run stops before apk
        failed = package.subprocess.CalledProcessError(1, ['apk', 'add'])
        with mock.patch.object(package.subprocess, 'run', side_effect=[mock.Mock()] + [failed]*3), upgrade as upgraded:
            with self.assertRaises(package.subprocess.CalledProcessError):
                package.dependencies()
        upgraded.assert_not_called()
        self.assertFalse((self.stage/package.DEPENDENCIES).exists())
        self.assertEqual(self.step(), package.CHANGING)
        with mock.patch.object(package.subprocess, 'run') as run, upgrade as upgraded:
            with self.assertRaisesRegex(ValueError, 'failed or was interrupted.*rebuild-root'):
                package.dependencies()
        run.assert_not_called()
        # a finished run on a freshly extracted root records its inputs
        self.state = {'base': package.BASE_SHA, 'step': 'base-extracted'}
        self.save()
        with mock.patch.object(package.subprocess, 'run') as run, upgrade as upgraded:
            package.dependencies()
        self.assertIn('wireguard-tools', run.call_args_list[1].args[0])
        upgraded.assert_called_once_with(run.call_args_list[0].args[0][:-1])
        self.target.assert_called_once_with(run.call_args_list[0].args[0][:-1])
        self.assertEqual(json.loads((self.stage/package.DEPENDENCIES).read_text()), package.dependency_inputs())
        self.assertEqual(self.step(), 'dependencies-installed')
        package.check_dependencies()
        # and installs only once
        with mock.patch.object(package.subprocess, 'run') as run, \
                self.assertRaisesRegex(ValueError, 'once, on the freshly extracted base.*dependencies-installed'):
            package.dependencies()
        run.assert_not_called()

    def test_a_download_that_breaks_off_is_tried_again(self):
        command, calls = ['docker', 'apk', 'add', 'alpha'], []

        def flaky(failures):
            def run(argv, **kwargs):
                calls.append((argv, kwargs))
                if len(calls) <= failures:
                    raise package.subprocess.CalledProcessError(2, argv)
                return 'installed'
            return mock.patch.object(package.subprocess, 'run', side_effect=run)

        for failures in (0, 1, 2):
            calls.clear()
            with self.subTest(failures=failures), flaky(failures), mock.patch.object(package.sys, 'stderr', io.StringIO()) as said:
                self.assertEqual(package.apk_retry(command), 'installed')
                self.assertEqual(calls, [(command, {'check': True})]*(failures + 1))
                self.assertEqual(said.getvalue().count('Retrying apk download'), failures)
        calls.clear()
        with flaky(9), mock.patch.object(package.sys, 'stderr', io.StringIO()), \
                self.assertRaises(package.subprocess.CalledProcessError):
            package.apk_retry(command)
        self.assertEqual(len(calls), 3)

    def test_a_failed_upgrade_record_cannot_lead_to_a_partial_receipt(self):
        """fusion-1.3.2: `record` stopped after `apk upgrade` had upgraded the root (packages added at a newer LuCI than
        the reviewed list named). The list was refreshed, the next build ran dependencies() again on that root, its
        plan held only what was still left, and the image shipped that short receipt. Now nothing runs on the changed
        root, and the rebuilt root records every upgrade from the base."""
        base = {'ca-bundle': '20260816-r1', 'luci-base': '26.300.1~beae246-r1', 'uhttpd': '2026.11.05~f1e3c4c3-r2'}
        feeds = {'ca-bundle': '20261201-r1', 'luci-base': '26.345.78775~a82301f-r1', 'uhttpd': '2026.11.05~f1e3c4c3-r3'}
        added = {'dnsmasq-full': '2.91-r1', 'luci-app-ttyd': '26.345.78775~a82301f-r1'}
        db = self.root/'lib/apk/db/installed'
        receipt = self.root/'usr/share/mu300/package-upgrades.json'

        def write(versions):
            return ''.join('P:%s\nV:%s\n\n' % item for item in sorted(versions.items()))

        def read():
            return dict(re.findall(r'^P:(.*)\nV:(.*)$', db.read_text(), re.M))

        calls = []

        def apk(argv, **kwargs):
            if '/bin/sh' in argv:  # the users and groups the packages declare
                return mock.Mock(returncode=0)
            args = argv[argv.index('/etc/apk/repositories.d/distfeeds.list') + 1:]
            calls.append(' '.join(args[:2]) if '--simulate' in args else args[0])
            have = read()
            if args[0] == 'add':
                db.write_text(write(dict(have, **added)))
            elif args[0] == 'upgrade':
                ignore = args[args.index('--ignore') + 1:]
                todo = {n: v for n, v in feeds.items() if n in have and have[n] != v and n not in ignore}
                if '--simulate' in args:
                    lines = ['(%2d/%d) Upgrading %s (%s -> %s)' % (i, len(todo), n, have[n], v)
                             for i, (n, v) in enumerate(sorted(todo.items()), 1)]
                    return mock.Mock(stdout='\n'.join(lines + ['OK: 12 MiB in %d packages' % len(have)]) + '\n',
                                     stderr='')
                db.write_text(write(dict(have, **todo)))
            return mock.Mock(returncode=0, stdout='', stderr='')

        lock = self.work/'package-upgrades.json'
        lock.write_text(json.dumps({'format': 1, 'distribution': 'OpenWrt 25.12.6', 'reviewed': '2026-12-12',
                                    'upgrades': dict(feeds, **{'luci-app-ttyd': '26.300.1~beae246-r1'}), 'hold': []}))
        patcher = mock.patch.object(package, 'PACKAGE_UPGRADES', lock)
        patcher.start()
        self.addCleanup(patcher.stop)
        shutil.rmtree(self.stage)
        self.base({'lib/apk/db/installed': write(base), 'etc/apk/world': ' '.join(base) + '\n',
                   'etc/openwrt_release': "DISTRIB_ID='OpenWrt'\nDISTRIB_RELEASE='25.12.6'\n"})
        package.bootstrap()
        # the first build: the upgrade went in, the record stopped on the package added at a newer version
        with mock.patch.object(package.subprocess, 'run', side_effect=apk), self.assertRaisesRegex(
                ValueError, re.escape('luci-app-ttyd: the image has 26.345.78775~a82301f-r1, the reviewed list '
                                      '26.300.1~beae246-r1')):
            package.dependencies()
        self.assertEqual(calls, ['update', 'add', 'upgrade --simulate', 'upgrade'])
        self.assertEqual({n: read()[n] for n in feeds}, feeds)
        self.assertFalse(receipt.exists())
        self.assertFalse((self.stage/package.DEPENDENCIES).exists())
        self.assertEqual(self.step(), package.CHANGING)
        # the list is refreshed from what the build left
        upgrades = package.runpy.run_path(str(REPO/'tools/package-upgrades.py'))
        refreshed, changes = upgrades['refresh'](upgrades['load_lock'](lock),
                                                 [(self.stage/'package-upgrades.plan').read_text()],
                                                 (self.stage/'package-upgrades.apk-installed').read_text())
        self.assertEqual(changes, ['luci-app-ttyd: 26.300.1~beae246-r1 -> 26.345.78775~a82301f-r1'])
        lock.write_text(json.dumps(refreshed))
        # the next build: neither the dependency step nor any later one runs on the upgraded root
        calls.clear()
        for step in (package.dependencies, package.check_dependencies, package.sources):
            with self.subTest(step=step.__name__), \
                    self.assertRaisesRegex(ValueError, 'failed or was interrupted.*rebuild-root'):
                step()
        self.assertEqual(calls, [])
        self.copy.assert_not_called()
        # a root whose state says freshly extracted (as one left before the mark existed) is checked against the base
        (self.stage/'state.json').write_text(json.dumps({'base': package.BASE_SHA, 'step': 'base-extracted'}))
        with self.assertRaisesRegex(ValueError, 'differs from the official base.*rebuild-root'):
            package.dependencies()
        self.assertEqual(calls, [])
        self.assertEqual(self.step(), package.CHANGING)
        self.assertFalse(receipt.exists())
        # rebuild-root takes the marked root; the rebuilt one records every upgrade from the base
        package.rebuild_root()
        self.assertEqual(self.step(), 'base-extracted')
        self.assertEqual(read(), base)
        with mock.patch.object(package.subprocess, 'run', side_effect=apk):
            package.dependencies()
        self.assertEqual(calls, ['update', 'add', 'upgrade --simulate', 'upgrade'])
        recorded = json.loads(receipt.read_text())
        self.assertEqual(recorded['upgrades'], [{'name': n, 'from': base[n], 'to': feeds[n]} for n in sorted(feeds)])
        self.assertEqual(recorded['list_sha256'], package.digest(lock))
        self.assertEqual(self.step(), 'dependencies-installed')
        package.check_dependencies()
        # the build calls the check right after the dependency step, before the kernel
        driver = (TOP/'tools/u30pro-build-all.py').read_text()
        self.assertLess(driver.index("package['dependencies']()"), driver.index("package['check_dependencies']()"))
        self.assertLess(driver.index("package['check_dependencies']()"), driver.index("'kernel', '--jobs'"))

    def test_the_c_library_of_the_later_release_comes_from_the_cache(self):
        # OpenWrt 25.12.7's libc 1.2.5-r5: the version of the base, so upgrade_packages never plans it
        def sha(data):
            return package.hashlib.sha256(data).hexdigest()
        for name, text in (('lib/apk/db/installed', 'P:libc\nV:1.2.5-r5\n\n'), ('etc/apk/world', 'libc=1.2.5-r5\n'),
                           ('etc/openwrt_release', "DISTRIB_ID='OpenWrt'\nDISTRIB_RELEASE='25.12.6'\n"),
                           ('lib/libc.so', 'old')):
            path = self.root/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        lock = self.work/'package-upgrades.json'
        lock.write_text(json.dumps({'format': 1, 'distribution': 'OpenWrt 25.12.6', 'upgrades': {}, 'hold': [],
                                    'target': {'release': '25.12.7', 'key': 'k', 'take': [
                                        {'name': 'libc', 'file': 'libc-1.2.5-r5.apk', 'sha256': sha(b'package'),
                                         'files': {'lib/libc.so': sha(b'new')}, 'reason': 'regcomp'}]}}))
        cache = self.work/'cache/target-packages'
        cache.mkdir(parents=True)
        (cache/'libc-1.2.5-r5.apk').write_bytes(b'package')
        command = ['docker', 'run', '-v', 'root:/target', '--entrypoint', '/usr/bin/apk', 'image', '--root', '/target']

        def apk(content):
            def run(argv, **kwargs):
                (self.root/'lib/libc.so').write_bytes(content)
                (self.root/'etc/apk/world').write_text('libc><Q1abc=\n')
            return mock.patch.object(package.subprocess, 'run', side_effect=run)

        with mock.patch.object(package, 'PACKAGE_UPGRADES', lock):
            with apk(b'new') as run:
                self.target_packages(command)
            self.assertEqual(run.call_args_list, [mock.call(
                command[:4] + ['-v', str(cache) + ':/target-packages:ro'] + command[4:] +
                ['add', '--scripts=no', '--commit-hooks=no', '--no-network', '--allow-untrusted',
                 '/target-packages/libc-1.2.5-r5.apk'], check=True)])
            self.assertEqual((self.root/'etc/apk/world').read_text(), 'libc=1.2.5-r5\n')
            with apk(b'old'), self.assertRaisesRegex(ValueError, 'libc: /lib/libc.so is not the one of OpenWrt 25.12.7'):
                self.target_packages(command)

    def test_upgrade_packages_follows_the_reviewed_list(self):
        db = self.root/'lib/apk/db/installed'
        db.parent.mkdir(parents=True)
        (self.root/'etc/apk').mkdir(parents=True)
        (self.root/'etc/apk/world').write_text('ca-bundle kernel=6.12.112-r1 lpac><Q1abc= ucode\n')
        (self.root/'etc/openwrt_release').write_text("DISTRIB_ID='OpenWrt'\nDISTRIB_RELEASE='25.12.6'\n")
        entries = {'ca-bundle': '20260816-r1', 'kernel': '6.12.112-r1', 'lpac': '2.3.0-r1001', 'ucode': '2026.01.16-r2'}
        db.write_text(''.join('P:%s\nV:%s\n\n' % e for e in entries.items()))
        reviewed = json.loads((REPO/'openwrt/package-upgrades.json').read_text())['upgrades']['ca-bundle']
        good = '( 1/1) Upgrading ca-bundle (20260816-r1 -> %s)\nOK: 1 MiB in 4 packages\n' % reviewed

        def apply(argv, **kwargs):
            if '--simulate' in argv:
                return mock.Mock(stdout=good, stderr='')
            db.write_text(db.read_text().replace('V:20260816-r1', 'V:' + reviewed))
            return mock.Mock(returncode=0)

        with mock.patch.object(package.subprocess, 'run', side_effect=apply) as run:
            package.upgrade_packages(['apk'])
        self.assertEqual(run.call_args_list[1].args[0],
                         ['apk', 'upgrade', '--scripts=no', '--commit-hooks=no', '--ignore', 'kernel', 'lpac', 'ucode'])
        receipt = json.loads((self.root/'usr/share/mu300/package-upgrades.json').read_text())
        self.assertEqual(receipt['upgrades'], [{'name': 'ca-bundle', 'from': '20260816-r1', 'to': reviewed}])
        self.assertEqual(receipt['held'], ['ucode'])
        # an upgrade the list does not name stops before anything is installed, with the plan kept for a refresh
        db.write_text(''.join('P:%s\nV:%s\n\n' % e for e in entries.items()))
        bad = '( 1/1) Upgrading ca-bundle (20260816-r1 -> 20991231-r1)\nOK: 1 MiB in 4 packages\n'
        with mock.patch.object(package.subprocess, 'run', return_value=mock.Mock(stdout=bad, stderr='')) as run:
            with self.assertRaisesRegex(ValueError, 'ca-bundle 20260816-r1 -> 20991231-r1: not reviewed'):
                package.upgrade_packages(['apk'])
        self.assertEqual(run.call_count, 1)
        self.assertEqual((self.stage/'package-upgrades.plan').read_text(), bad)
        self.assertTrue((self.stage/'package-upgrades.apk-installed').is_file())

    def test_missing_packages_reads_the_database_and_the_world(self):
        db = self.root/'lib/apk/db/installed'
        db.parent.mkdir(parents=True)
        listed = list(package.PACKAGES)
        installed = [p for p in listed if p != 'wireguard-tools']
        db.write_text(''.join('P:%s\nV:1-r1\n\n' % p for p in installed))
        world = self.root/'etc/apk/world'
        world.parent.mkdir(parents=True)
        # world items may carry a version or checksum constraint
        world.write_text('\n'.join(p + ('><Q1abc=' if p == 'bash' else '=1-r1' if p == 'curl' else '')
                                   for p in listed if p != 'luci-proto-wireguard') + '\n')
        self.assertEqual(package.missing_packages(self.root), (['wireguard-tools'], ['luci-proto-wireguard']))
        db.write_text(''.join('P:%s\nV:1-r1\n\n' % p for p in listed))
        world.write_text('\n'.join(listed) + '\n')
        self.assertEqual(package.missing_packages(self.root), ([], []))

    def test_explicit_root_rebuild_keeps_source_object_and_release_inputs(self):
        base=self.work/'cache/base.tar.gz';base.parent.mkdir();base.write_bytes(b'verified fixture')
        kept=[]
        for name in ('sources/kernel/input.c','objects/kernel/Image','release/previous.zip'):
            path=self.work/name;path.parent.mkdir(parents=True);path.write_bytes(b'keep');kept.append(path)
        with mock.patch.object(package,'BASE',base), mock.patch.object(package,'digest',return_value=package.BASE_SHA), \
             mock.patch.object(package,'bootstrap') as prepare:
            package.rebuild_root()
        prepare.assert_called_once_with()
        self.assertFalse(self.stage.exists())
        for path in kept:self.assertEqual(path.read_bytes(),b'keep')

    def test_root_rebuild_rejects_invalid_base_before_removing_staging(self):
        with mock.patch.object(package,'BASE',self.work/'missing-base'):
            with self.assertRaisesRegex(ValueError,'registered base'):
                package.rebuild_root()
        self.assertTrue((self.root/'etc/mu300/platform').is_file())

    def test_root_rebuild_rejects_unfinished_staging(self):
        base=self.work/'base.tar.gz';base.write_bytes(b'fixture')
        self.state['step']='base-extracted';self.save()
        with mock.patch.object(package,'BASE',base), mock.patch.object(package,'digest',return_value=package.BASE_SHA):
            with self.assertRaisesRegex(ValueError,'unfinished'):
                package.rebuild_root()
        self.assertTrue(self.root.is_dir())

    def test_pro_list_carries_the_coreutils_base_but_keeps_busybox_stty(self):
        # Extension packages built against the mu300 image rely on its coreutils. coreutils-stty would take /bin/stty
        # from BusyBox on the AT setup path; that waits for Pro hardware (docs/FUSION-HANDOFF.zh-CN.md, B1 item 4).
        self.assertIn('coreutils', package.PACKAGES)
        self.assertEqual([p for p in package.PACKAGES if p.startswith('coreutils-')], [])
        self.assertEqual(len(package.PACKAGES), len(set(package.PACKAGES)))

    def test_epoch_dated_native_file_can_be_archived_without_changing_payload(self):
        source = self.work/'native.exe'
        source.write_bytes(b'verified native artifact')
        source.chmod(0o755)
        os.utime(source, (0, 0))
        staged = self.stage/'OpenWrt-Installer.exe'
        package.shutil.copy2(source, staged)
        package.normalize_zip_timestamp(staged)
        output = self.work/'package.zip'
        with zipfile.ZipFile(output, 'w') as archive:
            archive.write(staged, staged.name)
        with zipfile.ZipFile(output) as archive:
            self.assertEqual(archive.read(staged.name), source.read_bytes())
            self.assertEqual(archive.getinfo(staged.name).date_time, (1980, 1, 1, 0, 0, 0))
        self.assertEqual(source.stat().st_mtime, 0)
        self.assertEqual(staged.stat().st_mode, source.stat().st_mode)

    def test_valid_native_timestamp_is_preserved(self):
        staged = self.stage/'valid.exe'
        staged.write_bytes(b'fixture')
        stamp = 1700000000
        os.utime(staged, (stamp, stamp))
        package.normalize_zip_timestamp(staged)
        self.assertEqual(staged.stat().st_mtime, stamp)

    def test_missing_previous_archive_does_not_block_current_source_copy(self):
        self.assertFalse(Path(self.state['release']).exists())
        for refresh in (False, True):
            with self.subTest(refresh=refresh), self.assertRaises(SourceCopyReached):
                package.sources(refresh=refresh)
        self.assertEqual(self.lpac_install.call_count, 2)
        self.lpac_install.assert_called_with(self.root, package.LAYOUT['lpac_apks'], package.ROOT_IMAGE)
        self.assertEqual(json.loads((self.stage/'state.json').read_text()), self.state)

    def test_wrong_base_stops_before_copy(self):
        self.state['base'] = 'other-base'
        self.save()
        with self.assertRaisesRegex(ValueError, 'different OpenWrt base'):
            package.sources()
        self.copy.assert_not_called()

    def test_wrong_platform_stops_before_copy(self):
        (self.root/'etc/mu300/platform').write_text('f50\n')
        with self.assertRaisesRegex(ValueError, 'U30 Pro profile'):
            package.sources()
        self.copy.assert_not_called()

    def test_unowned_root_stops_before_copy(self):
        (self.stage/'.owner').write_text('another-task\n')
        with self.assertRaisesRegex(ValueError, 'Unowned'):
            package.sources()
        self.copy.assert_not_called()

    def test_unfinished_dependency_install_stops_before_copy(self):
        self.state['step'] = 'base-extracted'
        self.save()
        with self.assertRaisesRegex(ValueError, 'dependency installation'):
            package.sources()
        self.copy.assert_not_called()

    def test_symlinked_root_stops_before_copy(self):
        outside = self.work/'outside'
        self.root.rename(outside)
        try:
            self.root.symlink_to(outside, target_is_directory=True)
        except OSError:
            outside.rename(self.root)
            self.skipTest('Host does not permit directory symlinks')
        with self.assertRaisesRegex(ValueError, 'escaped'):
            package.sources()
        self.copy.assert_not_called()

    def test_new_applet_replaces_only_its_legacy_generated_shim(self):
        aliases=self.root/'opt/mu300/busybox-bin'
        aliases.mkdir(parents=True)
        (aliases/'mountpoint').write_text('#!/bin/sh\nlegacy shim\n')
        (self.root/'bin').mkdir()
        real=self.root/'bin/mountpoint'
        real.write_bytes(b'package-owned executable')
        package.busybox_aliases(self.root,['mountpoint'])
        self.assertTrue((aliases/'mountpoint').is_symlink())
        self.assertEqual(os.readlink(aliases/'mountpoint'),'../bin/busybox')
        self.assertEqual(real.read_bytes(),b'package-owned executable')
        package.busybox_aliases(self.root,['mountpoint'])
        self.assertTrue((aliases/'mountpoint').is_symlink())

    def test_applet_path_cannot_escape_generated_aliases(self):
        with self.assertRaisesRegex(ValueError,'Invalid busybox applet'):
            package.busybox_aliases(self.root,['../outside'])
        self.assertFalse((self.root/'opt/mu300/outside').exists())

    def test_root_archive_keeps_mount_points_without_runtime_files(self):
        for name in ['tmp/failed-test/config', 'run/modem/state', 'tmp2/keep', 'etc/mu300/model']:
            path=self.root/name;path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text('fixture')
        output=self.work/'root.tar.gz'
        with package.tarfile.open(output,'w:gz') as archive:
            for path in self.root.iterdir():
                archive.add(path,arcname=path.name,filter=package.root_archive_member)
        with package.tarfile.open(output) as archive:
            names=set(archive.getnames())
            self.assertIn('tmp',names);self.assertIn('run',names)
            self.assertIn('tmp2/keep',names);self.assertIn('etc/mu300/model',names)
            self.assertFalse(any(n.startswith(('tmp/','run/')) for n in names))

    def test_boot_validation_uses_the_selected_layout(self):
        config = json.loads((TOP.parents[1]/'tools/build-layout.json').read_text())['ums9632']
        config['kernel_objects'] = '{workspace}/selected-objects'
        config['boot_templates'] = '{workspace}/selected-templates'
        selected = self.work/'selected.json'
        selected.write_text(json.dumps({'ums9632': config}))
        original = package.runpy.run_path

        def inspect_inputs(paths):
            self.assertEqual(paths['kernel_objects'], self.work/'selected-objects')
            self.assertNotIn('boot_templates', paths)
            raise SourceCopyReached

        def load(path, *args, **kwargs):
            result = original(path, *args, **kwargs)
            if Path(path) == TOP/'tools/u30pro-build.py':
                result['check_sources'] = mock.Mock()
                result['check_inputs'] = inspect_inputs
            return result

        with mock.patch.dict(os.environ, {'U30PRO_BUILD_CONFIG': str(selected)}), \
                mock.patch.object(package.runpy, 'run_path', side_effect=load), \
                self.assertRaises(SourceCopyReached):
            package.canonical_boot()


@unittest.skipUnless(os.name == 'posix', 'firmware staging runs on Linux')
class WithdrawnOtaPlugin(unittest.TestCase):
    """The retained root still holds the fusion-1.0.0 OTA plugin; packaging removes it."""

    def test_retained_plugin_files_are_removed_and_neighbours_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ('etc/init.d/unisoc-ota', 'etc/unisoc-ota/current.json',
                         'etc/unisoc-ota/builder/state.json', 'usr/lib/lua/luci/i18n/unisoc-ota.tr.lmo',
                         'usr/lib/lua/luci/i18n/unisoc-ota.zh-cn.lmo', 'usr/lib/unisoc-ota/boot.py',
                         'usr/lib/unisoc-ota/generator/ota_engine.py', 'usr/lib/unisoc-ota/lz4raw-aarch64.so',
                         'usr/libexec/rpcd/unisoc-ota', 'usr/share/luci/menu.d/unisoc-ota.json',
                         'usr/share/rpcd/acl.d/unisoc-ota.json', 'www/luci-static/resources/unisoc-ota/errors.js',
                         'www/luci-static/resources/view/system/unisoc-ota.js',
                         'etc/init.d/mu300-extensions', 'usr/lib/lua/luci/i18n/mu300.zh-cn.lmo',
                         'www/luci-static/resources/view/system/system.js', 'usr/share/luci/menu.d/mu300.json'):
                (root/name).parent.mkdir(parents=True, exist_ok=True)
                (root/name).write_text('x')
            (root/'etc/rc.d').mkdir()
            (root/'etc/rc.d/S06unisoc-ota').symlink_to('../init.d/unisoc-ota')
            (root/'etc/rc.d/S99mu300-extensions').symlink_to('../init.d/mu300-extensions')
            package.remove_withdrawn(root)
            package.remove_withdrawn(root)  # a second package run finds nothing to do
            left = sorted(p.relative_to(root).as_posix() for p in root.rglob('*')
                          if p.is_file() or p.is_symlink())
            self.assertEqual(left, ['etc/init.d/mu300-extensions', 'etc/rc.d/S99mu300-extensions',
                                    'usr/lib/lua/luci/i18n/mu300.zh-cn.lmo', 'usr/share/luci/menu.d/mu300.json',
                                    'www/luci-static/resources/view/system/system.js'])
            self.assertFalse(any('unisoc-ota' in p.name for p in root.rglob('*')))

    def test_removal_runs_before_the_current_sources_and_no_source_ships_a_withdrawn_path(self):
        import inspect
        body = inspect.getsource(package.sources)
        self.assertLess(body.index('remove_withdrawn(ROOT)'), body.index("copy_tree(REPO / 'openwrt/overlay', ROOT)"))
        plugin = REPO/'openwrt/luci-app-mu300'
        trees = [(REPO/'openwrt/overlay', ''), (plugin/'root', ''), (plugin/'htdocs', 'www'),
                 (REPO/'rootfs/overlay', ''), (TOP/'rootfs/overlay', ''),
                 (TOP/'devices/u30pro/overlay', ''), (TOP/'devices/f50pro/overlay', '')]
        shipped = {(Path(prefix)/p.relative_to(tree)).as_posix()
                   for tree, prefix in trees if tree.is_dir() for p in tree.rglob('*')}
        for name in package.WITHDRAWN_OTA:
            self.assertFalse({s for s in shipped if s == name or s.startswith(name+'/')}, name)


class PlatformDefaults(unittest.TestCase):
    """99-u30pro runs on the first boot of every image, also after an update that kept /etc/config: it sets only the
    modem's wiring. The hostname, time zone, language and theme are 90-mu300's first-setup defaults."""

    def test_only_the_modem_wiring_and_the_same_first_setup_values_in_90_mu300(self):
        import inspect
        text = package.PLATFORM_DEFAULTS
        self.assertEqual(sorted({line.split()[2].split('=')[0].rsplit('.', 1)[0] for line in text.splitlines()
                                 if line.startswith('uci set ')}), ['unisoc_modem.main'])
        for kept in ('hostname', 'zonename', 'timezone', 'luci.main', 'system.'):
            self.assertNotIn(kept, text)
        self.assertIn("at_port='/dev/stty_nr2'", text)
        source = inspect.getsource(package)
        self.assertIn("(ROOT/'etc/uci-defaults/99-u30pro').write_text(PLATFORM_DEFAULTS)",
                      source.replace("defaults = ROOT/'etc/uci-defaults/99-u30pro'\n    defaults.",
                                     "(ROOT/'etc/uci-defaults/99-u30pro')."))
        self.assertNotIn('mediaurlbase', source)
        first = (REPO/'openwrt/overlay/etc/uci-defaults/90-mu300').read_text()
        for value in ("zonename='Asia/Singapore'", "timezone='<+08>-8'", "luci.main.lang='zh_cn'",
                      "luci.main.mediaurlbase='/luci-static/aurora'"):
            self.assertIn(value, first)


if __name__ == '__main__':
    unittest.main()


@unittest.skipUnless(os.name == 'posix', 'firmware staging runs on Linux')
class ModuleRoots(unittest.TestCase):
    """sources() keeps one module root: a kernel version change (6.18.54 -> 6.18.67) retires the earlier root only
    when it holds nothing but what sources() wrote there."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.modules = Path(self.tmp.name)/'lib/modules'
        self.current = self.modules/'6.18.67-u30pro-p1'
        self.current.mkdir(parents=True)
        (self.current/'modules.order').write_text('kernel/drivers/a.ko\n')

    def earlier(self, *extra):
        old = self.modules/'6.18.54-u30pro-p1'
        old.mkdir()
        (old/'modules.order').write_text('kernel/drivers/a.ko\nkernel/drivers/b.ko\n')
        for name in ('a.ko', 'b.ko', 'modules.builtin', 'modules.builtin.modinfo', 'modules.dep', 'modules.dep.bin',
                     'modules.alias', 'modules.symbols', 'modules.devname', 'modules.softdep') + extra:
            (old/name).write_text('x')
        return old

    def retire(self):
        package.retire_module_roots(self.modules, self.current, '6.12.112')

    def test_the_distribution_and_an_earlier_own_root_go_the_current_stays(self):
        (self.modules/'6.12.112').mkdir()
        (self.modules/'6.12.112/armsr.ko').write_text('x')
        old = self.earlier()
        self.retire()
        self.assertEqual(sorted(p.name for p in self.modules.iterdir()), ['6.18.67-u30pro-p1'])
        self.assertTrue((self.current/'modules.order').is_file())
        self.assertFalse(old.exists())

    def test_an_earlier_root_with_a_file_of_someone_else_stays_and_stops(self):
        old = self.earlier('user-built.ko')
        with self.assertRaisesRegex(ValueError, 'did not write: 6.18.54-u30pro-p1: user-built.ko'):
            self.retire()
        self.assertTrue((old/'user-built.ko').is_file())

    def test_other_module_roots_stop(self):
        for name in ('6.18.54', '6.18.54-custom', 'updates'):
            with self.subTest(name=name):
                (self.modules/name).mkdir()
                (self.modules/name/'modules.order').write_text('')
                with self.assertRaisesRegex(ValueError, 'Unregistered distribution module directory'):
                    self.retire()
                (self.modules/name/'modules.order').unlink()
                (self.modules/name).rmdir()
        (self.modules/'6.18.60-u30pro-p1').mkdir()
        with self.assertRaisesRegex(ValueError, 'Unregistered distribution module directory'):
            self.retire()   # no modules.order: not a root sources() wrote
