"""The Go installer engine (installer/engine) against the Python implementation it replaces.

The vectors under installer/engine/internal/*/testdata were decided by the Python modules; if one of those
modules changes, --check fails here until the vectors are regenerated and the Go port follows. The Go tests
run where Go 1.27 or newer is installed (the WSL build host); elsewhere they are skipped, never downloaded.
"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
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


if __name__ == '__main__':
    unittest.main()
