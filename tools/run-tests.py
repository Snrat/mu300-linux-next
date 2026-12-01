#!/usr/bin/env python3
"""Run the repository's tests: the shared tests/ and each platform's tests.

Each directory runs in its own unittest process: the platform tests keep some
module names of the shared tests (test_build_release, test_update, ...), and a
platform test imports the shared modules through its tests/helpers.py.
Tests that need a tool, an image or an environment variable skip themselves.
usage: run-tests.py [-v] [--only shared|ums9632]
"""
import argparse
from pathlib import Path
import subprocess
import sys

TOP = Path(__file__).resolve().parents[1]
SUITES = {'shared': TOP / 'tests', 'ums9632': TOP / 'platforms/u30pro/tests'}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('-v', '--verbose', action='store_true')
    parser.add_argument('--only', choices=tuple(SUITES))
    args = parser.parse_args(argv)
    failed = []
    for name, directory in SUITES.items():
        if args.only and name != args.only:
            continue
        print(f'== {name}: {directory.relative_to(TOP)}', flush=True)
        command = [sys.executable, '-m', 'unittest', 'discover', '-s', '.'] + (['-v'] if args.verbose else [])
        if subprocess.run(command, cwd=directory).returncode:
            failed.append(name)
    if failed:
        print('Failed suites: ' + ', '.join(failed), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
