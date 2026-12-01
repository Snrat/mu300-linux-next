"""Test helpers for the UMS9632 platform tests.

The shared helpers live in the repository's tests/helpers.py; this module loads
them and keeps TOP as the platform directory (platforms/u30pro: devices/, the
Pro tools and tests). REPO is the repository root, where every shared source
lives (BIN, the ucode modules and stubs come from there), and the repository's
tests/ directory is importable for the shared test modules. Platform tests take
only the shared helpers from here and compute TOP/REPO from their own location,
so they also run when a shared test imports them under the repository's helpers.
"""
import importlib.util
import sys
from pathlib import Path

TOP = Path(__file__).resolve().parents[1]
REPO = TOP.parents[1]
if str(REPO/'tests') not in sys.path:
    sys.path.append(str(REPO/'tests'))
_spec = importlib.util.spec_from_file_location('shared_test_helpers', REPO/'tests/helpers.py')
_shared = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_shared)
globals().update({name: value for name, value in vars(_shared).items()
                  if not name.startswith('__') and name not in ('TOP', 'Path', 'sys', 'importlib')})
