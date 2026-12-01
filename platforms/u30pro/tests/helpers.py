"""Test helpers for the UMS9632 platform tests: the repository's tests/helpers.py.

This module loads the shared helpers unchanged (TOP, BIN and the ucode paths
name the repository root, where every shared source lives) and puts the
repository's tests/ directory on sys.path for the shared test modules. Platform
tests compute their own platform directory from their location, so a shared
test imported here and a platform test imported by a shared test both see the
same helpers.
"""
import importlib.util
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
if str(REPO/'tests') not in sys.path:
    sys.path.append(str(REPO/'tests'))
_spec = importlib.util.spec_from_file_location('shared_test_helpers', REPO/'tests/helpers.py')
_shared = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_shared)
globals().update({name: value for name, value in vars(_shared).items()
                  if not name.startswith('__') and name not in ('Path', 'sys', 'importlib')})
