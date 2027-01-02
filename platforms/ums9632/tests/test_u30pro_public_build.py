"""Real downloader/extractor fixtures; no external network, Docker or device."""
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
import runpy
import subprocess
from unittest import mock

TOP = Path(__file__).resolve().parents[1]
REPO = TOP.parents[1]  # repository root: shared sources
spec = importlib.util.spec_from_file_location('public_bootstrap', TOP/'tools/u30pro-bootstrap.py')
bootstrap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bootstrap)


class PublicInputs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def record(self, content):
        return {'url': 'https://downloads.example.test/pinned.tar',
                'sha256': hashlib.sha256(content).hexdigest()}

    def test_check_inputs_reads_every_registered_input(self):
        build=runpy.run_path(str(TOP/'tools/u30pro-build.py'))
        # the bundle carries the host programs (G4): no native installer input is registered
        self.assertNotIn('installer_paths', build)
        lpac=self.root/'lpac';lpac.mkdir()
        inspect=mock.Mock()
        original=runpy.run_path

        def load(path,*args,**kwargs):
            if Path(path)==REPO/'openwrt/lpac-state.py':
                return {'inspect':inspect}
            if Path(path)==TOP/'openwrt/wifi-sae-state.py':
                return {'inspect':mock.Mock()}
            if Path(path)==REPO/'tools/ble-decoder/build.py':
                return {'check':mock.Mock()}
            return original(path,*args,**kwargs)

        with mock.patch.object(runpy,'run_path',side_effect=load),                 self.assertRaisesRegex(FileNotFoundError,'Makefile'):
            build['check_inputs']({'kernel_source':self.root,'lpac_apks':lpac,
                                  'wifi_apks':self.root,'bluetooth_decoder':self.root})
        inspect.assert_called_once_with(lpac)
        with self.assertRaisesRegex(ValueError,'missing-input'):
            build['check_inputs']({'kernel_source':self.root/'missing-input'})

    def archive(self, members):
        path = self.root/'input.tar'
        with tarfile.open(path, 'w') as tar:
            for name, content, kind in members:
                info = tarfile.TarInfo(name)
                if kind == 'file':
                    info.size = len(content)
                    info.mode = 0o755
                    tar.addfile(info, io.BytesIO(content))
                else:
                    info.type = tarfile.SYMTYPE
                    info.linkname = content
                    tar.addfile(info)
        return path

    def test_download_verifies_and_reuses_without_network(self):
        content = b'pinned input\n'
        target = self.root/'cache/input'
        record = self.record(content)
        with mock.patch.object(bootstrap.urllib.request, 'urlopen', return_value=io.BytesIO(content)) as get:
            bootstrap.fetch(record, target)
            self.assertEqual(get.call_count, 1)
            bootstrap.fetch(record, target)
            self.assertEqual(get.call_count, 1)
        self.assertEqual(target.read_bytes(), content)

    def test_bad_download_never_becomes_valid_cache(self):
        target = self.root/'input'
        with mock.patch.object(bootstrap.urllib.request, 'urlopen', return_value=io.BytesIO(b'wrong')):
            with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
                bootstrap.fetch(self.record(b'right'), target)
        self.assertFalse(target.exists())
        self.assertTrue(target.with_name('input.partial').exists())

    def test_transient_failure_retries_only_the_same_pinned_url(self):
        content = b'pinned input'
        failures = [bootstrap.urllib.error.URLError('temporary DNS failure'), io.BytesIO(content)]
        with mock.patch.object(bootstrap.urllib.request,'urlopen',side_effect=failures) as get:
            with mock.patch.object(bootstrap.time,'sleep'):
                bootstrap.fetch(self.record(content),self.root/'input')
        self.assertEqual(get.call_count,2)
        self.assertEqual(get.call_args_list[0].args[0].full_url,get.call_args_list[1].args[0].full_url)

    def test_interrupted_download_resumes_or_restarts_when_range_is_ignored(self):
        content = b'pinned input'
        for honors_range in (True, False):
            with self.subTest(honors_range=honors_range):
                target = self.root / f'input-{honors_range}'
                first = io.BytesIO(content[:4])
                first.headers = {'Content-Length': str(len(content))}
                if honors_range:
                    second = io.BytesIO(content[4:])
                    second.status = 206
                    second.headers = {'Content-Range': f'bytes 4-{len(content)-1}/{len(content)}'}
                else:
                    second = io.BytesIO(content)
                with mock.patch.object(bootstrap.urllib.request, 'urlopen', side_effect=[first, second]) as get:
                    with mock.patch.object(bootstrap.time, 'sleep'):
                        bootstrap.fetch(self.record(content), target)
                self.assertEqual(get.call_args_list[1].args[0].get_header('Range'), 'bytes=4-')
                self.assertEqual(target.read_bytes(), content)

    def test_missing_public_asset_is_not_retried_or_substituted(self):
        error = bootstrap.urllib.error.HTTPError('https://example.test/missing',404,'missing',None,None)
        with mock.patch.object(bootstrap.urllib.request,'urlopen',side_effect=error) as get:
            with self.assertRaisesRegex(ValueError,'download failed'):
                bootstrap.fetch(self.record(b'content'),self.root/'input')
        self.assertEqual(get.call_count,1)
        self.assertFalse((self.root/'input').exists())

    def test_toolchain_mirror_resumes_with_the_same_checksum(self):
        content = b'pinned toolchain'
        record = self.record(content)
        record['mirrors'] = ['https://mirror.example.test/toolchain']
        first = io.BytesIO(content[:4])
        first.headers = {'Content-Length': str(len(content))}
        mirror = io.BytesIO(content[4:])
        mirror.status = 206
        mirror.headers = {'Content-Range': f'bytes 4-{len(content)-1}/{len(content)}'}
        with mock.patch.object(bootstrap.urllib.request, 'urlopen', side_effect=[first, mirror]) as get:
            with mock.patch.object(bootstrap.time, 'sleep'):
                target = bootstrap.fetch(record, self.root/'toolchain')
        request = get.call_args_list[1].args[0]
        self.assertEqual(request.full_url, record['mirrors'][0])
        self.assertEqual(request.get_header('Range'), 'bytes=4-')
        self.assertEqual(target.read_bytes(), content)

    def test_modified_cache_is_not_overwritten_or_redownloaded(self):
        target = self.root/'input'
        target.write_bytes(b'locally modified')
        with mock.patch.object(bootstrap.urllib.request, 'urlopen') as get:
            with self.assertRaisesRegex(ValueError, 'Cached input checksum'):
                bootstrap.fetch(self.record(b'right'), target)
            get.assert_not_called()
        self.assertEqual(target.read_bytes(), b'locally modified')

    def test_insecure_download_is_rejected(self):
        record = self.record(b'x')
        record['url'] = 'http://example.test/input'
        with self.assertRaisesRegex(ValueError, 'HTTPS'):
            bootstrap.fetch(record, self.root/'input')

    def test_source_extraction_strips_one_root_and_keeps_mode(self):
        archive = self.archive([('version/file', b'hello', 'file')])
        destination = self.root/'tree'
        bootstrap.extract(archive, destination, strip_root=True)
        self.assertEqual((destination/'file').read_bytes(), b'hello')
        if os.name == 'posix':
            self.assertTrue((destination/'file').stat().st_mode & 0o100)

    def test_path_traversal_is_rejected(self):
        archive = self.archive([('../outside', b'bad', 'file')])
        with self.assertRaisesRegex(ValueError, 'Unsafe archive path'):
            bootstrap.extract(archive, self.root/'tree')
        self.assertFalse((self.root/'outside').exists())

    def test_absolute_link_is_rejected(self):
        archive = self.archive([('link', '/etc/passwd', 'link')])
        with self.assertRaisesRegex(ValueError, 'symlink escaped'):
            bootstrap.extract(archive, self.root/'tree')

    def test_parent_link_is_rejected(self):
        archive = self.archive([('link', '../outside', 'link')])
        with self.assertRaisesRegex(ValueError, 'symlink escaped'):
            bootstrap.extract(archive, self.root/'tree')

    def test_duplicate_file_is_rejected(self):
        archive = self.archive([('file', b'one', 'file'), ('file', b'two', 'file')])
        with self.assertRaisesRegex(ValueError, 'Duplicate archive file'):
            bootstrap.extract(archive, self.root/'tree')

    def test_source_tree_identity_prevents_silent_cache_substitution(self):
        archive = self.archive([('version/file', b'hello', 'file')])
        target = self.root/'source'
        identity = self.record(archive.read_bytes())
        bootstrap.materialize(archive, target, identity)
        bootstrap.materialize(archive, target, identity)
        with self.assertRaisesRegex(ValueError, 'Unowned/stale'):
            bootstrap.materialize(archive, target, self.record(b'other'))
        # a mirror added later does not make the tree another one, a changed file does
        mirrored = {**identity, 'mirrors': ['https://mirror.example.test/input']}
        self.assertEqual(bootstrap.materialize(archive, target, mirrored), target)
        with self.assertRaisesRegex(ValueError, 'Unowned/stale'):
            bootstrap.materialize(archive, target, {**mirrored, 'sha256': '0'*64})
        other = self.root/'mirrored'
        bootstrap.materialize(archive, other, mirrored)
        self.assertEqual((other/'.u30pro-input.json').read_text(), (target/'.u30pro-input.json').read_text())

    def test_default_paths_do_not_require_the_maintainers_machine(self):
        config = json.loads((TOP.parents[1]/'tools/build-layout.json').read_text())['ums9632']
        text = json.dumps(config).lower()
        for value in ('/mnt/d/', '/home/kano', 'd:/git', 'e5-linux', 'e5-openwrt-src', 'stock_capture', 'partition_reference'):
            self.assertNotIn(value, text)
        self.assertEqual(config['compiler']['kind'], 'toolchain')
        self.assertNotIn('installer_artifacts', config)

    def test_installer_is_an_ordinary_directory(self):
        repo = TOP.parents[1]
        # installer/ is an ordinary directory of this repository, not a submodule gitlink.
        entry = subprocess.check_output(['git', '-C', str(repo), 'ls-tree', 'HEAD', 'installer'], text=True).split()
        self.assertEqual(entry[:2], ['040000', 'tree'])
        self.assertNotIn('installer_commit', bootstrap.LOCK)

    def test_public_lock_has_only_repository_files_or_anonymous_https_and_sha256(self):
        for name, entry in bootstrap.LOCK['assets'].items():
            with self.subTest(asset=name):
                self.assertRegex(entry['sha256'], r'^[0-9a-f]{64}$')
                self.assertEqual(int('path' in entry)+int('url' in entry), 1)
                if 'path' in entry:
                    self.assertTrue(bootstrap.repository_input(entry).is_file())
                else:
                    self.assertTrue(entry['url'].startswith('https://'))
                    self.assertNotIn('@', entry['url'])

    def test_reference_samples_are_test_inputs_only(self):
        for name in ('native', 'native_manifest'):
            record = bootstrap.LOCK['assets'][name]
            with mock.patch.object(bootstrap.urllib.request, 'urlopen', side_effect=AssertionError('network access')):
                source = bootstrap.repository_input(record)
            self.assertTrue(source.is_relative_to(TOP))
        config = json.loads((TOP.parents[1]/'tools/build-layout.json').read_text())['ums9632']
        self.assertTrue({'input_archive','input_manifest','boot_templates','board_bundle'}.isdisjoint(config))

    def test_repository_input_rejects_escape_corruption_and_stale_override(self):
        with mock.patch.object(bootstrap, 'TOP', self.root):
            record = {'path': 'input', 'sha256': hashlib.sha256(b'right').hexdigest()}
            (self.root/'input').write_bytes(b'right')
            self.assertEqual(bootstrap.repository_input(record), self.root/'input')
            with self.assertRaisesRegex(ValueError, 'update explicit'):
                bootstrap.repository_input(record, self.root/'old-private-cache')
            (self.root/'input').write_bytes(b'wrong')
            with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
                bootstrap.repository_input(record)
            for name in ('../outside', '/outside', r'..\outside'):
                with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'Invalid repository'):
                    bootstrap.repository_input(dict(record, path=name))


@unittest.skipUnless(os.name == 'posix', 'target symlinks use Linux semantics')
class TargetRootLinks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)/'target'
        (self.root/'usr/lib').mkdir(parents=True)
        self.resolve = runpy.run_path(str(TOP.parents[1]/'tools/target-root.py'))['target_file']

    def test_absolute_library_link_stays_in_target_root(self):
        (self.root/'lib').mkdir()
        (self.root/'usr/lib/target.so').write_bytes(b'ARM64 target')
        (self.root/'lib/library.so').symlink_to('/usr/lib/target.so')
        self.assertEqual(self.resolve(self.root,'lib/library.so').read_bytes(),b'ARM64 target')

    def test_absolute_parent_directory_link_stays_in_target_root(self):
        (self.root/'lib').symlink_to('/usr/lib',target_is_directory=True)
        (self.root/'usr/lib/target.so').write_bytes(b'ARM64 target')
        (self.root/'usr/lib/library.so').symlink_to('target.so')
        self.assertEqual(self.resolve(self.root,'lib/library.so').read_bytes(),b'ARM64 target')

    def test_missing_target_cannot_use_a_host_file(self):
        (self.root/'lib').mkdir()
        (self.root/'lib/library.so').symlink_to('/etc/passwd')
        with self.assertRaises(FileNotFoundError):
            self.resolve(self.root,'lib/library.so')

    def test_link_loop_is_rejected(self):
        (self.root/'a').symlink_to('b')
        (self.root/'b').symlink_to('a')
        with self.assertRaisesRegex(ValueError,'loop'):
            self.resolve(self.root,'a')

    def test_parent_escape_is_rejected(self):
        (self.root/'a').symlink_to('../outside')
        with self.assertRaisesRegex(ValueError,'escaped'):
            self.resolve(self.root,'a')


if __name__ == '__main__':
    unittest.main()
