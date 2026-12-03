#!/usr/bin/env python3
"""Run the bundle's backend (installer/backend_entry.py) ending the process at one point of the ledger, as the Go
engine's conformance build does (internal/txn/conformance.go): reference.py starts this instead of the entry when
the scenario says where to crash.

    python3 crash_backend.py BUNDLE/installer/backend_entry.py ARGUMENTS...

FUSION_CONFORMANCE_CRASH is EFFECT:POINT, EFFECT an effect's name or its prefix, POINT one of
  before  the effect will run (after a done one is skipped or an interrupted one refused), nothing saved yet;
  begin   "started" is saved, the write has not begun;
  end     the write returned, "done" is not saved;
  done    "done" is saved.
The process ends with os._exit(137), as when it is killed: no cleanup, the kernel releases the device locks. The
backend's own code is not changed; Context.effect is wrapped around it.
"""
import os
import runpy
import sys

entry = os.path.abspath(sys.argv[1])
sys.argv = [entry] + sys.argv[2:]
sys.path.insert(0, os.path.dirname(entry))

from backend import state  # noqa: E402  (the bundle's backend, from the entry's folder)

EFFECT, _, POINT = os.environ.get('FUSION_CONFORMANCE_CRASH', '').partition(':')
original = state.Context.effect


def crash():
    sys.stdout.flush()
    os._exit(137)


def effect(self, name, operation, *, retry_safe=False):
    if not EFFECT or not name.startswith(EFFECT):
        return original(self, name, operation, retry_safe=retry_safe)
    entry_state = self.record['effects'].get(name)
    if entry_state and (entry_state['state'] == 'done' or not retry_safe):
        return original(self, name, operation, retry_safe=retry_safe)  # skipped or refused as usual
    if POINT == 'before':
        crash()

    def wrapped():
        if POINT == 'begin':
            crash()
        result = operation()
        if POINT == 'end':
            crash()
        return result
    result = original(self, name, wrapped, retry_safe=retry_safe)
    if POINT == 'done':
        crash()
    return result


state.Context.effect = effect
runpy.run_path(entry, run_name='__main__')
