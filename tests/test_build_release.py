#!/usr/bin/env python3
"""Build orchestration boundaries: no compilation, containers or device access."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from helpers import requires
import zipfile

TOP = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('build_release', TOP / 'tools/build-release.py')
build = importlib.util.module_from_spec(spec); spec.loader.exec_module(build)


class Layout(unittest.TestCase):
    def test_installer_defaults_match_native_builder_directories(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(build.installer_artifact('windows-x64'), TOP / 'installer/artifacts/windows')
            self.assertEqual(build.installer_artifact('macos-arm64'), TOP / 'installer/artifacts/macos-arm64')
        with patch.dict(os.environ, {'OPENWRT_GUI_ARTIFACT': '/verified/windows',
                                    'OPENWRT_GUI_MACOS_ARTIFACT': '/verified/mac'}):
            self.assertEqual(build.installer_artifact('windows-x64'), Path('/verified/windows'))
            self.assertEqual(build.installer_artifact('macos-arm64'), Path('/verified/mac'))

    def test_registry_covers_every_model_without_copying_or_creating(self):
        with tempfile.TemporaryDirectory() as folder:
            workspace = Path(folder).resolve() / 'not-created'
            common, rows = build.layout(TOP / 'tools/build-layout.json', workspace, build.PROFILES)
            self.assertEqual(set(rows), set(build.PROFILES))
            self.assertEqual(rows['mu300-7.2']['kernel'], workspace / 'kernels/mu300-7.2.8')
            self.assertEqual(common['inputs'], workspace / 'artifacts/mu300-tools')
            self.assertFalse(workspace.exists())

    def test_missing_inputs_stop_before_any_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve(); missing = root / 'missing'
            with self.assertRaisesRegex(ValueError, 'Missing registered inputs'):
                build.input_check({'base': missing}, {})
            self.assertFalse(missing.exists())

    def test_unknown_profile_and_unsafe_workspace(self):
        with self.assertRaisesRegex(ValueError, 'Unknown'):
            build.layout(TOP / 'tools/build-layout.json', Path('/tmp/e5-build'), ['other'])
        with self.assertRaisesRegex(ValueError, 'dedicated'):
            build.layout(TOP / 'tools/build-layout.json', Path('/'), ['mu300-7.2'])
        with self.assertRaisesRegex(ValueError, 'C:'):
            build.layout(TOP / 'tools/build-layout.json', Path('/mnt/c/build'), ['mu300-7.2'])


@unittest.skipIf(os.name == 'nt', 'Linux workspace lock and mount checks')
class Ownership(unittest.TestCase):
    def test_second_owner_is_blocked_and_lock_releases_after_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            workspace = Path(folder).resolve()
            with self.assertRaisesRegex(RuntimeError, 'fixture'):
                with build.workspace_lock(workspace):
                    with self.assertRaisesRegex(ValueError, 'Another build'):
                        with build.workspace_lock(workspace):self.fail('lock bypass')
                    raise RuntimeError('fixture')
            with build.workspace_lock(workspace):pass

    @requires('/proc/self/mountinfo', why='build-release refuses to delete staging that is a live mount')
    def test_only_owned_staging_deleted_caches_and_backups_remain(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            for name in ['sources/kernel', 'objects/e5', 'cache/input', 'backups/boot.img']:
                path = root / name; path.parent.mkdir(parents=True, exist_ok=True); path.write_text('keep')
            stage = build.stage_path(root, 'mu300-7.2'); stage.mkdir(parents=True)
            (stage / 'root').mkdir()
            with self.assertRaises(FileNotFoundError):build.clean_stage(root, 'mu300-7.2')
            build.write_json(stage / '.build-owner.json', {'owner': build.OWNER, 'profile': 'invalid'})
            with self.assertRaisesRegex(ValueError, 'unowned'):build.clean_stage(root, 'mu300-7.2')
            build.write_json(stage / '.build-owner.json', {'owner': build.OWNER, 'profile': 'mu300-7.2'})
            build.clean_stage(root, 'mu300-7.2')
            self.assertFalse(stage.exists())
            self.assertTrue(all((root / n).exists() for n in
                ['sources/kernel', 'objects/e5', 'cache/input', 'backups/boot.img']))

    def test_symlink_escape_and_live_mount_are_not_deleted(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve(); outside = root / 'outside'; outside.mkdir()
            workspace = root / 'workspace'; parent = workspace / 'package-work/mu300-release'
            parent.mkdir(parents=True)
            target = parent / 'mu300-7.2'; target.symlink_to(outside, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, 'symlinks'):build.clean_stage(workspace, 'mu300-7.2')
            target.unlink(); target.mkdir()
            build.write_json(target / '.build-owner.json', {'owner': build.OWNER, 'profile': 'mu300-7.2'})
            read_text = Path.read_text
            def read(path, *args, **kwargs):
                if str(path) == '/proc/self/mountinfo':
                    return '1 2 3 / ' + str(target / 'assembly/root') + ' rw - ext4 /dev/loop0 rw\n'
                return read_text(path, *args, **kwargs)
            with patch.object(Path, 'read_text', read):
                with self.assertRaisesRegex(ValueError, 'Unmount'):build.clean_stage(workspace, 'mu300-7.2')
            self.assertTrue(target.exists()); self.assertTrue(outside.exists())


class Archives(unittest.TestCase):
    def test_entry_repair_keeps_firmware_and_native_files_identical(self):
        spec=importlib.util.spec_from_file_location('entry_repack',TOP/'tools/repack-with-diff.py')
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder).resolve();studio=root/'studio';(studio/'docs').mkdir(parents=True)
            files={'payload/boot-linux.img':b'boot','payload/mu300-openwrt.tar.gz':b'rootfs',
                   'OpenWrt-Installer.py':b'old entry','desktop/installer.py':b'old entry',
                   'tools/backend/openwrt-backend.exe':b'native runtime','START-HERE.md':b'guide',
                   'docs/DIFF-STUDIO.md':b'diff guide'}
            tool={'files':{'tools/backend/openwrt-backend.exe':hashlib.sha256(b'native runtime').hexdigest()}}
            files['diff-tool.json']=json.dumps(tool).encode()
            (studio/'diff-tool.json').write_bytes(files['diff-tool.json'])
            (studio/'docs/DIFF-STUDIO.md').write_bytes(b'diff guide')
            manifest={'magisk_layout':{'boot-linux.img':'payload/boot-linux.img','mu300-openwrt.tar.gz':'payload/mu300-openwrt.tar.gz'},
                      'magisk':{k:hashlib.sha256(v).hexdigest() for k,v in files.items() if k.startswith('payload/')},
                      'desktop':{k:hashlib.sha256(v).hexdigest() for k,v in files.items() if not k.startswith('payload/')},
                      'source':{'installer.py':'old'}}
            source=root/'old.zip';target=root/'fixed.zip'
            with zipfile.ZipFile(source,'w') as z:
                for k,v in files.items():z.writestr(k,v)
                z.writestr('desktop/manifest.json',json.dumps(manifest))
            module.repack(source,target,studio,dict(source_commit='abc',source_fingerprint='def'),repair_installer=True)
            with zipfile.ZipFile(target) as z:
                revised=json.loads(z.read('desktop/manifest.json'))
                for k,v in files.items():
                    self.assertEqual(z.read(k),(TOP/'desktop/installer.py').read_bytes() if k in ('OpenWrt-Installer.py','desktop/installer.py') else v)
                for k,h in {**revised['magisk'],**revised['desktop']}.items():
                    self.assertEqual(hashlib.sha256(z.read(k)).hexdigest(),h)
                self.assertEqual(json.loads(z.read('desktop/TOOLS-REVISION.json'))['kind'],'installer-entry-repair')

    def fixture(self, path, *, corrupt=False, extra=None, windows=False, release=None):
        files = {'payload/boot-linux.img': b'boot', 'payload/mu300-openwrt.tar.gz': b'root', 'OpenWrt-Installer.py': b'cli'}
        runtime={'OpenWrt-Diff-Studio.exe':b'diff GUI','OpenWrt-Diff-Studio.py':b'diff CLI',
                 'OpenWrt-Diff-Studio.app/Contents/MacOS/openwrt-installer':b'mac GUI',
                 'tools/backend/openwrt-backend.exe':b'windows backend','tools/macos/backend/openwrt-backend':b'mac backend'}
        if windows:
            runtime = {name: data for name, data in runtime.items()
                       if '.app/' not in name and not name.startswith('tools/macos/')}
            files.update({'OpenWrt-Installer.exe': b'installer', 'tools/adb.exe': b'adb',
                          'tools/AdbWinApi.dll': b'api', 'tools/AdbWinUsbApi.dll': b'usb'})
        files.update(runtime)
        files['diff-tool.json']=json.dumps({'protocol':1,
            'platform':'windows-x64' if windows else 'windows-x64+macos-arm64',
            'files':{n:hashlib.sha256(v).hexdigest() for n,v in runtime.items()}}).encode()
        if release:
            files['desktop/release.json'] = json.dumps(release).encode()
        if extra:files[extra] = b'duplicate root'
        manifest = {'magisk_layout': {'boot-linux.img':'payload/boot-linux.img', 'mu300-openwrt.tar.gz':'payload/mu300-openwrt.tar.gz'},
                    'magisk': {k:hashlib.sha256(v).hexdigest() for k,v in files.items() if k.startswith('payload/')},
                    'desktop': {n:hashlib.sha256(v).hexdigest() for n,v in files.items() if not n.startswith('payload/')}}
        if corrupt:files['payload/boot-linux.img'] = b'wrong'
        with zipfile.ZipFile(path, 'w') as archive:
            for k,v in files.items():archive.writestr(k,v)
            archive.writestr('desktop/manifest.json', json.dumps(manifest))

    def test_full_archive_and_corruption(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder).resolve() / 'test.zip'; self.fixture(path); build.verify_archive(path)
            self.fixture(path, corrupt=True)
            with self.assertRaisesRegex(ValueError, 'checksum mismatch'):build.verify_archive(path)

    def test_duplicate_payloads_and_missing_checksum_coverage(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder).resolve() / 'test.zip'
            for extra in ['other/mu300-openwrt.tar.gz', 'other/openwrt.ext4.gz', 'rootfs.tar.gz']:
                self.fixture(path, extra=extra)
                with self.assertRaisesRegex(ValueError, 'one boot'):build.verify_archive(path)
            self.fixture(path)
            with zipfile.ZipFile(path, 'a') as archive:archive.writestr('unrecorded', b'extra')
            with self.assertRaisesRegex(ValueError, 'Incomplete'):build.verify_archive(path)


class TaskState(unittest.TestCase):
    @staticmethod
    def package_inputs():
        return {'inputs': Path('/input'), 'desktop_tools': Path('/tools'),
                'lpac_apks': Path('/lpac'), 'iwinfo_apks': Path('/iwinfo'),
                'bluetooth_decoder':Path('/bluetooth-decoder'),
                'wifi_apks':Path('/wifi'), 'block_apk':Path('/block.apk')}

    def fake_assembly(self, task, model, args, extra_env=None):
        current = model.removesuffix('-package')
        active = [p.name for p in (task.workspace / 'package-work/mu300-release').iterdir()]
        self.assertEqual(active, [current])
        stage = Path(extra_env['MU300_PACKAGE_WORK'])
        (stage / 'temporary-image').write_bytes(b'temporary root')
        Archives().fixture(Path(args[-1]))
        series = extra_env['MU300_KERNEL']
        (stage / ('release-' + series + '.json')).write_text(json.dumps({'package_name':current+'-release'}))

    @requires('/proc/self/mountinfo', why='build-release refuses to delete staging that is a live mount')
    def test_serial_success_cleans_only_staging_and_publishes_at_end(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(build, 'TOP', Path(folder).resolve()), \
             patch.object(build.os, 'geteuid', return_value=0), patch.object(build, 'input_check', return_value=False), \
             patch.object(build, 'verify_archive'), patch.object(build.runpy, 'run_path', return_value={
                'identify': lambda *a: {'private_version':'r-test','source_fingerprint':'same'},
                'verify_archive': lambda archive: None}):
            task = build.Task(Path(folder).resolve() / 'native', 'fixture')
            with patch.object(task, 'run', side_effect=lambda model,args,**kw:self.fake_assembly(task,model,args,**kw)):
                build.package(task, self.package_inputs(), {'mu300-7.2': {'kernel':Path('/kernel')}, 'mu300-6.18': {'kernel':Path('/kernel2')}})
            destination = Path(folder).resolve() / 'release' / task.id
            self.assertTrue(destination.is_dir())
            self.assertFalse(destination.with_name('.building-' + task.id).exists())
            self.assertEqual(len(list(destination.glob('*.zip'))), 2)
            self.assertFalse(build.stage_path(task.workspace, 'mu300-7.2').exists())
            self.assertFalse(build.stage_path(task.workspace, 'mu300-6.18').exists())
            self.assertEqual(task.data['state'], 'complete')

    @requires('/proc/self/mountinfo', why='build-release refuses to delete staging that is a live mount')
    def test_changed_sources_block_publication_after_assembly(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(build, 'TOP', Path(folder).resolve()), \
             patch.object(build.os, 'geteuid', return_value=0), patch.object(build, 'input_check', return_value=False), \
             patch.object(build, 'verify_archive'):
            identify = unittest.mock.Mock(side_effect=[
                {'private_version':'r-test','source_fingerprint':'before'},
                {'private_version':'r-test','source_fingerprint':'after'}])
            with patch.object(build.runpy, 'run_path', return_value={
                    'identify': identify, 'verify_archive': lambda archive: None}):
                task = build.Task(Path(folder).resolve() / 'native', 'fixture')
                with patch.object(task, 'run', side_effect=lambda model,args,**kw:self.fake_assembly(task,model,args,**kw)):
                    with self.assertRaisesRegex(ValueError, 'sources changed'):
                        build.package(task, self.package_inputs(), {'mu300-7.2': {'kernel':Path('/kernel')}})
                self.assertFalse((Path(folder).resolve() / 'release' / task.id).exists())
                self.assertTrue((Path(folder).resolve() / 'release' / ('.building-' + task.id)).exists())

    def test_publish_completed_keeps_the_original_windows_installer_set(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root/'installer/backend').mkdir(parents=True)
            for helper in ('package_gui.py', 'backend/boot_payload.py'):
                (root/'installer'/helper).write_bytes((TOP/'installer'/helper).read_bytes())
            workspace = root/'work'
            pending = root/'release/.building-old'
            pending.mkdir(parents=True)
            status = root/'out/build-logs/old/status.json'
            status.parent.mkdir(parents=True)
            status.write_text(json.dumps({'state': 'failed', 'task': 'old',
                'pending_output': str(pending), 'workspace': str(workspace), 'installer_set': 'windows',
                'steps': [{'stage': 'mu300-6.18-package', 'state': 'complete'}]}))
            tree = b'current git tree\n'
            record = {'kernel_release': '6.18.54', 'package_name': 'mu300-test', 'source_commit': 'a'*40,
                      'private_version': 'fixture', 'source_fingerprint': hashlib.sha256(tree).hexdigest()}
            archive = pending/'mu300-test.zip'
            Archives().fixture(archive, windows=True, release=record)
            (pending/(archive.name+'.sha256')).write_text(build.digest(archive)+'  '+archive.name+'\n')
            with patch.object(build, 'TOP', root), patch.object(build.subprocess, 'check_output', return_value=tree):
                task = build.Task(workspace, 'fixture')
                args = (task, self.package_inputs(), {'mu300-6.18': {}}, pending)
                with patch.object(build, 'input_check', return_value=False), \
                        self.assertRaisesRegex(ValueError, 'original installer set'):
                    build.publish_completed(*args)
                self.assertTrue(archive.is_file())
                with patch.object(build, 'input_check', return_value=True):
                    build.publish_completed(*args)
                published = root/'release'/task.id
                self.assertTrue((published/archive.name).is_file())
                self.assertEqual(json.loads((published/'BUILD-RUN.json').read_text())['installer_set'], 'windows')

    def test_real_child_logs_and_failure_status(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(build, 'TOP', Path(folder).resolve()):
            workspace = Path(folder).resolve() / 'native'
            task = build.Task(workspace, 'fixture')
            task.run('ok', [sys.executable, '-c', 'print("test-log-output")'])
            self.assertIn('test-log-output', (task.logs / 'ok.log').read_text())
            with self.assertRaises(subprocess.CalledProcessError):
                task.run('error', [sys.executable, '-c', 'raise SystemExit(3)'])
            status = json.loads((task.logs / 'status.json').read_text())
            self.assertEqual(status['state'], 'failed')
            self.assertEqual([x['state'] for x in status['steps']], ['complete', 'failed'])
            self.assertFalse((Path(folder).resolve() / 'release').exists())
            self.assertEqual(list((workspace / 'tmp').iterdir()), [])

    def test_failure_keeps_owned_staging_and_unpublished_archive(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(build, 'TOP', Path(folder).resolve()):
            root = Path(folder).resolve(); workspace = root / 'native'
            with patch.object(build.runpy, 'run_path', return_value={
                'identify': lambda *a: {'private_version':'r-test','source_fingerprint':'same'}}), \
                 patch.object(build, 'input_check', return_value=False), patch.object(build.os, 'geteuid', return_value=0):
                task = build.Task(workspace, 'fixture')
                def fail(*args, **kwargs):raise RuntimeError('assembler failed')
                with patch.object(task, 'run', side_effect=fail):
                    with self.assertRaisesRegex(RuntimeError, 'assembler failed'):
                        build.package(task, self.package_inputs(), {'mu300-7.2': {'kernel':Path('/kernel')}})
                stage = build.stage_path(workspace, 'mu300-7.2')
                self.assertTrue((stage / '.build-owner.json').exists())
                self.assertEqual([p.name for p in (root / 'release').iterdir()], ['.building-' + task.id])

    def test_preflight_failure_creates_no_root_staging_or_release(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(build, 'TOP', Path(folder).resolve()), \
             patch.object(build.os, 'geteuid', return_value=0), \
             patch.object(build, 'input_check', side_effect=ValueError('stale GUI')):
            task = build.Task(Path(folder).resolve() / 'native', 'fixture')
            with self.assertRaisesRegex(ValueError, 'stale GUI'):build.package(task, self.package_inputs(), {'mu300-7.2': {'kernel':Path('/kernel')}})
            self.assertFalse((Path(folder).resolve() / 'native/package-work').exists())
            self.assertFalse((Path(folder).resolve() / 'release').exists())


if __name__ == '__main__':unittest.main()
