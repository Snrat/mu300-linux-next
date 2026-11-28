#!/usr/bin/env python3
"""Select the native build profile for each MU300 Fusion product."""
import argparse
import json
import runpy
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
TARGETS = {
    'mu300': ('.', 'mu300-6.18', 'UMS9620', '6.18'),
    'u30pro': ('platforms/u30pro', 'u30pro-6.18', 'UMS9632', '6.18'),
    'f50pro': ('platforms/u30pro', 'f50pro-6.18', 'UMS9632', '6.18'),
}
ALIASES = {
    'mu300': 'mu300', 'u30air': 'mu300', 'm3': 'mu300', 'mu5352': 'mu300',
    'f50': 'mu300', 'v50': 'mu300',
    'u30pro': 'u30pro', 'mu5358': 'u30pro', 'mu5358d': 'u30pro', 'mu5358e': 'u30pro',
    'f50pro': 'f50pro', 'mu3356': 'f50pro',
}


def resolve(names):
    if names == ['all']:
        return list(TARGETS)
    selected = []
    for name in names:
        key = name.casefold().strip().replace(' ', '').replace('-', '').replace('_', '')
        if key not in ALIASES:
            raise ValueError(f'Unknown build model {name!r}. Choose all, U30 Air, M3, F50, V50, U30 Pro or F50 Pro.')
        target = ALIASES[key]
        if target not in selected:
            selected.append(target)
    return selected


def build_plan(opts):
    version = (ROOT / 'release-version').read_text(encoding='utf-8').strip()
    steps = []
    for model in resolve(opts.models):
        location, profile, platform, series = TARGETS[model]
        directory = ROOT / location
        if (directory / 'release-version').read_text(encoding='utf-8').strip() != version:
            raise ValueError(f'{model} release-version differs from the Fusion release')
        config = opts.mu300_config if location == '.' else opts.pro_config
        arguments = ['--profiles', profile, '--workspace', str(opts.workspace.resolve())]
        if config:
            arguments += ['--config', str(config.resolve())]
        steps.append({
            'target': model,
            'platform': platform,
            'kernel_series': series,
            'profile': profile,
            'source': location,
            'version': version,
            'arguments': arguments,
            'output': str(directory / 'release'),
        })
    return steps


def execute(step, action):
    directory = ROOT / step['source']
    print(f"[{step['target']}] {action} ({step['platform']}, Linux {step['kernel_series']})", flush=True)
    return subprocess.run(
        [sys.executable, str(directory / 'tools/build-release.py'), action, *step['arguments']],
        cwd=directory,
    ).returncode


def main():
    if sys.argv[1:2] == ['bundle']:
        return runpy.run_path(str(ROOT / 'tools/fusion-bundle.py'))['main'](sys.argv[2:])
    if sys.argv[1:2] == ['build']:
        return runpy.run_path(str(ROOT / 'tools/fusion-source-build.py'))['main'](sys.argv[2:])
    parser = argparse.ArgumentParser(description=__doc__,
        epilog='Use fusion-build.py bundle --help to combine validated native installer ZIPs.')
    parser.add_argument('action', choices=('plan', 'check', 'package'))
    parser.add_argument('--model', dest='models', action='append', default=None,
                        help='model or all; repeat for several models (default: all)')
    parser.add_argument('--workspace', type=Path, default=Path.home() / 'openwrt-build')
    parser.add_argument('--mu300-config', type=Path)
    parser.add_argument('--pro-config', type=Path)
    opts = parser.parse_args()
    opts.models = opts.models or ['all']
    try:
        steps = build_plan(opts)
    except ValueError as error:
        parser.error(str(error))
    if opts.action == 'plan':
        print(json.dumps(steps, ensure_ascii=False, indent=2))
        return 0
    # Run every selected preflight before writing any image. Serial packaging
    # preserves the existing workspace lock and model-specific staging.
    checks = [execute(step, 'check') for step in steps]
    if any(checks):
        return 1
    if opts.action == 'package':
        for step in steps:
            if execute(step, 'package'):
                return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
