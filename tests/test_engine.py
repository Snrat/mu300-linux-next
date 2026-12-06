"""The Go installer engine (installer/engine) against the Python implementation it replaces.

The vectors under installer/engine/internal/*/testdata were decided by the Python modules; if one of those
modules changes, --check fails here until the vectors are regenerated and the Go port follows. The
extension reader's vectors (internal/extension/testdata) are that Go package's own golden file since G6d-4
(D50): its rules are no longer the Python module's. The Go tests
run where Go 1.27 or newer is installed (the WSL build host); elsewhere they are skipped, never downloaded.
"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

TOP = Path(__file__).resolve().parents[1]
ENGINE = TOP / 'installer' / 'engine'


class Vectors(unittest.TestCase):
    def test_stored_vectors_still_match_the_python_implementation(self):
        result = subprocess.run([sys.executable, str(ENGINE / 'vectors' / 'generate.py'), '--check'],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def go_version():
    go = shutil.which('go')
    if not go:
        return None, None
    env = {**os.environ, 'GOTOOLCHAIN': 'local'}
    out = subprocess.run([go, 'env', 'GOVERSION'], capture_output=True, text=True, env=env).stdout.strip()
    m = re.match(r'go(\d+)\.(\d+)', out)
    return go, (int(m.group(1)), int(m.group(2))) if m else None


class GoTests(unittest.TestCase):
    def test_go_packages(self):
        go, version = go_version()
        if not go or not version or version < (1, 27):
            self.skipTest('Go 1.27 or newer is not installed')
        env = {**os.environ, 'GOTOOLCHAIN': 'local', 'CGO_ENABLED': '0', 'GOFLAGS': '-mod=mod'}
        for args in (['vet', './...'], ['test', '-count=1', './...']):
            result = subprocess.run([go, *args], cwd=ENGINE, capture_output=True, text=True, env=env)
            self.assertEqual(result.returncode, 0, ' '.join(args) + '\n' + result.stdout + result.stderr)
        result = subprocess.run(['gofmt', '-l', '.'], cwd=ENGINE, capture_output=True, text=True, env=env)
        self.assertEqual(result.stdout.strip(), '', 'gofmt would change these files')


class Conformance(unittest.TestCase):
    """installer/conformance: the Python reference, run again on the fake devices from a freshly built
    synthetic bundle, still gives the committed baselines. A change of the reference's device traffic
    must come with new baselines (run.py --reference) in the same commit. Needs Linux with bubblewrap and
    Go 1.27 (the fake adb); skipped elsewhere."""

    def test_reference_still_matches_the_baselines(self):
        go, version = go_version()
        if not sys.platform.startswith('linux') or not shutil.which('bwrap'):
            self.skipTest('the storage level needs Linux with bubblewrap')
        if not go or not version or version < (1, 27):
            self.skipTest('Go 1.27 or newer is not installed')
        result = subprocess.run([sys.executable, str(TOP / 'installer/conformance/run.py'), '--reference',
                                 '--compare'], capture_output=True, text=True, timeout=1800)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_go_engine_matches_the_baselines(self):
        """Every scenario with a "go" section, run by the Go engine, is the same in both layers
        (installer/conformance/compare.py): the reference's baseline on the device side and by its
        conclusions, and the Go engine's own baseline (baselines-go/) in everything. The others are reported
        as pending."""
        go, version = go_version()
        if not sys.platform.startswith('linux') or not shutil.which('bwrap'):
            self.skipTest('the storage level needs Linux with bubblewrap')
        if not go or not version or version < (1, 27):
            self.skipTest('Go 1.27 or newer is not installed')
        # the runs are kept when a scenario differs, so an intermittent difference can be read afterwards
        # (G5 round 1 saw cli-reinstall-apn differ once under load, and never again)
        work = Path(tempfile.mkdtemp(prefix='fusion-conformance-'))
        result = subprocess.run([sys.executable, str(TOP / 'installer/conformance/run.py'), '--work', str(work)],
                                capture_output=True, text=True, timeout=1800)
        if result.returncode == 0 and 'different' not in result.stdout:
            shutil.rmtree(work, ignore_errors=True)
            return
        self.fail(f'the runs are kept in {work}: ' + result.stdout + result.stderr)


class RealBoot(unittest.TestCase):
    """Local only: a device's stock boot (FUSION_TEST_BOOT_TEMPLATE) and a release's boot-components.bin
    (FUSION_TEST_BOOT_PAYLOAD). The Python codec builds the generic boot and lists its ramdisk; the Go
    port must give the same hashes. Device images stay outside the repository."""

    def test_generic_boot_agrees_with_the_python_codec(self):
        template, payload = os.environ.get('FUSION_TEST_BOOT_TEMPLATE'), os.environ.get('FUSION_TEST_BOOT_PAYLOAD')
        go, version = go_version()
        if not template or not payload or not go or not version or version < (1, 27):
            self.skipTest('FUSION_TEST_BOOT_TEMPLATE / FUSION_TEST_BOOT_PAYLOAD or Go 1.27 are not available')
        import hashlib
        import json
        import runpy
        boot = runpy.run_path(str(TOP / 'installer/runtime/boot-codec/boot.py'))
        image = boot['generic_image'](Path(template).read_bytes(), Path(payload).read_bytes())
        meta = {name: [hashlib.sha256(data).hexdigest(), mode]
                for name, (data, mode) in boot['metadata'](image, 'mu300', lambda name: True).items()}
        text = json.dumps(meta, sort_keys=True, separators=(',', ':')).encode()
        expect = hashlib.sha256(image).hexdigest() + ' ' + hashlib.sha256(text).hexdigest()
        env = {**os.environ, 'GOTOOLCHAIN': 'local', 'CGO_ENABLED': '0', 'FUSION_TEST_BOOT_EXPECT': expect}
        result = subprocess.run([go, 'test', '-count=1', '-run', 'TestRealGenericImage', '-v', './internal/boot'],
                                cwd=ENGINE, capture_output=True, text=True, env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('agree with the Python codec', result.stdout)


if __name__ == '__main__':
    unittest.main()
