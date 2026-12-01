#!/usr/bin/env python3
"""Build orchestration boundaries: no compilation, containers or device access."""
from argparse import Namespace
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

TOP = Path(__file__).resolve().parents[1]
REPO = TOP.parents[1]  # repository root: shared sources
spec = importlib.util.spec_from_file_location('build_release', TOP / 'tools/build-release.py')
build = importlib.util.module_from_spec(spec); spec.loader.exec_module(build)


native = runpy.run_path(str(TOP/'tools/u30pro-build.py'))
CONFIG = TOP/'tools/build-layout.json'
PROFILES = ('u30pro-6.18', 'f50pro-6.18')


class Layout(unittest.TestCase):
    def test_profiles_share_the_verified_kernel_cache_and_keep_distinct_roots(self):
        with tempfile.TemporaryDirectory() as folder:
            workspace = Path(folder) / 'not-created'
            _, u30 = native['load_layout'](CONFIG, workspace, 'u30pro')
            _, f50 = native['load_layout'](CONFIG, workspace, 'f50pro')
            self.assertEqual(u30['kernel_source'], f50['kernel_source'])
            self.assertEqual(u30['kernel_objects'], f50['kernel_objects'])
            self.assertNotEqual(u30['maintenance'], f50['maintenance'])
            self.assertFalse(workspace.exists())

    def test_missing_inputs_stop_before_any_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            workspace = Path(folder) / 'not-created'
            _, paths = native['load_layout'](CONFIG, workspace, 'u30pro')
            with self.assertRaisesRegex(ValueError, 'Missing registered inputs'):
                native['check_inputs'](paths)
            self.assertFalse(workspace.exists())

    def test_unknown_product_and_unsafe_workspace(self):
        with self.assertRaisesRegex(ValueError, 'Unknown Pro product'):
            native['load_layout'](CONFIG, Path('/tmp/pro-build'), 'other')
        with self.assertRaisesRegex(ValueError, 'dedicated'):
            native['load_layout'](CONFIG, Path('/'), 'u30pro')
        with self.assertRaisesRegex(ValueError, 'C:'):
            native['load_layout'](CONFIG, Path('/mnt/c/build'), 'u30pro')


@unittest.skipIf(os.name == 'nt', 'Linux workspace lock and mount checks')
class Ownership(unittest.TestCase):
    def test_second_owner_is_blocked_and_lock_releases_after_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            workspace = Path(folder)
            with self.assertRaisesRegex(RuntimeError, 'fixture'):
                with build.workspace_lock(workspace):
                    with self.assertRaisesRegex(ValueError, 'Another build'):
                        with build.workspace_lock(workspace):self.fail('lock bypass')
                    raise RuntimeError('fixture')
            with build.workspace_lock(workspace):pass



class Archives(unittest.TestCase):
    def test_entry_repair_keeps_firmware_and_native_files_identical(self):
        spec=importlib.util.spec_from_file_location('entry_repack',REPO/'tools/repack-with-diff.py')
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);studio=root/'studio';(studio/'docs').mkdir(parents=True)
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

    def fixture(self, path, *, corrupt=False, extra=None, windows=False):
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
            path = Path(folder) / 'test.zip'; self.fixture(path); build.verify_archive(path)
            self.fixture(path, corrupt=True)
            with self.assertRaisesRegex(ValueError, 'checksum mismatch'):build.verify_archive(path)

    def test_duplicate_payloads_and_missing_checksum_coverage(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'test.zip'
            for extra in ['other/mu300-openwrt.tar.gz', 'other/openwrt.ext4.gz', 'rootfs.tar.gz']:
                self.fixture(path, extra=extra)
                with self.assertRaisesRegex(ValueError, 'one boot'):build.verify_archive(path)
            self.fixture(path)
            with zipfile.ZipFile(path, 'a') as archive:archive.writestr('unrecorded', b'extra')
            with self.assertRaisesRegex(ValueError, 'Incomplete'):build.verify_archive(path)


@unittest.skipIf(os.name == 'nt', 'Linux workspace locking')
class TaskState(unittest.TestCase):
    def test_compiles_products_serially_in_the_same_locked_workspace(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(build, 'TOP', Path(folder)):
            workspace = Path(folder) / 'native'
            calls = []

            def compile_task(task, label, command, extra_env):
                self.assertEqual(task.workspace, workspace)
                self.assertIn('--compile-only', command)
                self.assertEqual(extra_env['U30PRO_BUILD_LOCKED'], '1')
                with self.assertRaisesRegex(ValueError, 'Another build'):
                    with build.workspace_lock(workspace):
                        self.fail('compiler executed without the workspace lock')
                calls.append(extra_env['UMS9632_MODEL'])

            args = Namespace(action='compile', config=CONFIG, jobs=4, label='fixture')
            with patch.object(build.Task, 'run', compile_task):
                native['dispatch_release'](args, [], workspace, list(PROFILES),
                                           workspace_lock=build.workspace_lock, task_type=build.Task)
            self.assertEqual(calls, ['u30pro', 'f50pro'])
            state = json.loads((Path(folder)/'out/build-state/latest.json').read_text())
            self.assertEqual((state['state'], state['profile']), ('complete', 'f50pro-6.18'))
            self.assertFalse((Path(folder)/'release').exists())

    def test_package_with_invalid_inputs_does_not_create_staging(self):
        with tempfile.TemporaryDirectory() as folder:
            workspace = Path(folder)/'native'
            args = Namespace(action='package', config=CONFIG, jobs=4, label='fixture')
            with self.assertRaisesRegex(ValueError, 'Missing registered inputs'):
                native['dispatch_release'](args, [], workspace, ['u30pro-6.18'],
                                           workspace_lock=build.workspace_lock, task_type=build.Task)
            self.assertFalse(workspace.exists())

    def test_real_child_logs_and_failure_status(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(build, 'TOP', Path(folder)):
            workspace = Path(folder) / 'native'
            task = build.Task(workspace, 'fixture')
            task.run('ok', [sys.executable, '-c', 'print("test-log-output")'])
            self.assertIn('test-log-output', (task.logs / 'ok.log').read_text())
            with self.assertRaises(subprocess.CalledProcessError):
                task.run('error', [sys.executable, '-c', 'raise SystemExit(3)'])
            status = json.loads((task.logs / 'status.json').read_text())
            self.assertEqual(status['state'], 'failed')
            self.assertEqual([x['state'] for x in status['steps']], ['complete', 'failed'])
            self.assertFalse((Path(folder) / 'release').exists())
            self.assertEqual(list((workspace / 'tmp').iterdir()), [])



if __name__ == '__main__':
    unittest.main()
