#!/usr/bin/env python3
"""Run the repository's tests: the shared tests/ and each platform's tests.

Each directory runs in its own unittest process: a platform's tests import the
shared modules through their own tests/helpers.py entry, so the two directories
must not share one module namespace.
Tests that need a tool, an image, an environment variable or UID 0 skip
themselves, and the skip names what is missing (tests/helpers.py requires()).
--root runs only the tests marked requires('root', ...), such as the OTA
transactions that apply root-owned files; run it as root (CI: sudo).
usage: run-tests.py [-v] [--only shared|ums9632] [--root]
"""
import argparse
import os
from pathlib import Path
import subprocess
import sys

TOP = Path(__file__).resolve().parents[1]
SUITES = {'shared': TOP / 'tests', 'ums9632': TOP / 'platforms/ums9632/tests'}

# Runs in a suite's directory: discover as unittest does, keep the tests that need UID 0, run those.
ROOT_ONLY = '''
import sys, unittest
sys.path.insert(0, '.')

def cases(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from cases(test)
        else:
            yield test

def needs_root(test):
    method = getattr(test, getattr(test, '_testMethodName', ''), None)
    return any('root' in getattr(owner, 'mu300_needs', ()) for owner in (method, type(test)))

tests = [test for test in cases(unittest.defaultTestLoader.discover('.')) if needs_root(test)]
print(f'{len(tests)} tests need UID 0', flush=True)
result = unittest.TextTestRunner(verbosity=2 if '-v' in sys.argv else 1).run(unittest.TestSuite(tests))
sys.exit(0 if result.wasSuccessful() else 1)
'''


def command(root, verbose):
    if root:
        return [sys.executable, '-c', ROOT_ONLY] + (['-v'] if verbose else [])
    return [sys.executable, '-m', 'unittest', 'discover', '-s', '.'] + (['-v'] if verbose else [])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('-v', '--verbose', action='store_true')
    parser.add_argument('--only', choices=tuple(SUITES))
    parser.add_argument('--root', action='store_true', help='run only the tests that need UID 0, as root')
    args = parser.parse_args(argv)
    if args.root and not (hasattr(os, 'geteuid') and os.geteuid() == 0):
        parser.error('--root runs the tests that need UID 0: run it as root')
    # Root must not leave root-owned bytecode in the checkout.
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1') if args.root else None
    failed = []
    for name, directory in SUITES.items():
        if args.only and name != args.only:
            continue
        print(f'== {name}: {directory.relative_to(TOP)}', flush=True)
        if subprocess.run(command(args.root, args.verbose), cwd=directory, env=env).returncode:
            failed.append(name)
    if failed:
        print('Failed suites: ' + ', '.join(failed), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
