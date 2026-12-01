"""Explicit build paths, shared by the runner and its child tools."""
import json
import os
from pathlib import Path
import subprocess

TOP = Path(__file__).resolve().parents[1]
REPO = TOP.parents[1]


def installer_tree():
    """installer/ is a directory of this repository; its git tree id names the native artifact cache."""
    tree = subprocess.check_output(['git', '-c', 'safe.directory='+str(REPO), '-C', str(REPO),
                                    'rev-parse', 'HEAD:installer'], text=True).strip()
    if len(tree) not in (40, 64) or any(c not in '0123456789abcdef' for c in tree):
        raise ValueError('Expected installer/ to be a tracked directory of this repository')
    return tree


def settings(config=None, workspace=None, product=None):
    # One repository layout; the UMS9632 products read its ums9632 section. A local
    # override extends it and lists only the keys it changes, in its own ums9632 section.
    config = Path(config or os.environ.get('U30PRO_BUILD_CONFIG') or REPO/'tools/build-layout.json').resolve()
    raw = json.loads(config.read_text())
    if 'extends' in raw:
        if raw['extends'] != 'build-layout.json' or config.parent != (REPO/'tools').resolve():
            raise ValueError('Local build overrides must explicitly extend tools/build-layout.json')
        base = json.loads((REPO/'tools/build-layout.json').read_text())
        raw = {**base, 'ums9632': {**base['ums9632'], **raw.get('ums9632', {})}}
    if not isinstance(raw.get('ums9632'), dict):
        raise ValueError('Expected a build layout with a ums9632 section')
    data = raw['ums9632']
    if data.get('format') != 1 or data.get('family') != 'u30pro':
        raise ValueError('Expected an explicit U30 Pro build layout')
    selected = Path(workspace or os.environ.get('U30PRO_WORKSPACE') or data['workspace']).expanduser()
    if not selected.is_absolute() or str(selected).lower().startswith(('/mnt/c/', 'c:')):
        raise ValueError('Select an absolute build workspace outside C:')
    work = selected.resolve()
    if work in (Path('/'), Path.home().resolve()) or str(work).lower().startswith(('/mnt/c/', 'c:')):
        raise ValueError('Select a dedicated build workspace outside C:')
    lock = json.loads((TOP/'tools/public-inputs.lock.json').read_text())
    installer = installer_tree()
    product = product or os.environ.get('UMS9632_MODEL', 'u30pro')
    if product not in ('u30pro','f50pro'):
        raise ValueError('Unknown Pro product')
    values = {'product': product, 'repo': str(TOP), 'workspace': str(work),
              'installer_tree': installer, 'installer_revision': installer[:7],
              'kernel': lock['kernel'], 'openwrt': lock['openwrt']}
    def expand(value):
        if isinstance(value, str):
            return value.format(**values)
        if isinstance(value, dict):
            return {k: expand(v) for k, v in value.items()}
        return value
    return config, work, expand(data)
