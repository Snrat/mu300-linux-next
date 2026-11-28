#!/usr/bin/env python3
"""Build the three Fusion device payloads, then assemble their native ZIP."""
import argparse
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
PRO = ROOT/'platforms/u30pro'
PYTHON = sys.executable
MU300 = 'mu300-6.18'
KERNEL = '6.18.54'
IMAGE = 'mu300-mainline-build'
VOLUME = 'mu300-mainline'
HELPERS = ('logdw/logdw', 'keys/mu300-keys', 'bt-init/mu300-bt-init', 'atd-io/mu300-atd-io')


def call(root, *args, env=None):
    subprocess.run(list(map(str, args)), cwd=root, env=env, check=True)


def build_mu300(work, env):
    tools = work/'artifacts/mu300-tools'
    output = work/'kernels'/('mu300-'+KERNEL)
    for path in (tools, output, work/'artifacts/mu300-apks'):
        path.mkdir(parents=True, exist_ok=True)

    def logged(label, *command):
        call(ROOT, PYTHON, 'tools/build-release.py', 'run', '--workspace', work,
             '--profiles', MU300, '--label', label, '--', *command, env=env)

    logged('fusion-mainline-image', 'docker', 'build', '-t', IMAGE, 'upstream')
    logged('fusion-mainline-workspace', 'docker', 'volume', 'create', VOLUME)
    common = ['docker', 'run', '--rm', '-e', 'KV='+KERNEL, '-e', 'MU300_OUT_DIR=/out',
              '-v', VOLUME+':/src', '-v', str(ROOT/'upstream')+':/work', '-v', str(output)+':/out', IMAGE]
    for script in ('build.sh','build-modules.sh'):
        logged('fusion-'+script.removesuffix('.sh'), *common, 'bash', '/work/'+script)

    (tools/'tools').mkdir(exist_ok=True)
    shutil.copy2(work/'artifacts/u30pro-tools/busybox', tools/'busybox')
    for name in HELPERS:
        target = tools/'tools'/name
        target.parent.mkdir(parents=True, exist_ok=True)
        source = ROOT/'tools'/Path(name+'.c')
        logged('fusion-'+target.name, 'docker', 'run', '--rm',
               '-v', str(source)+':/helper.c:ro', '-v', str(target.parent)+':/out',
               IMAGE, 'aarch64-linux-gnu-gcc', '-O2', '-static', '-pthread', '/helper.c', '-o', '/out/'+target.name)
        call(ROOT, PYTHON, 'tools/atd-io/artifact.py', 'stamp', target, source)
    for script, out in (('build-block-mount.sh','block-mount-mu300.apk'),
                        ('build-hostapd.sh','wifi-sae'), ('build-iwinfo-ap-scan.sh','iwinfo-ap-scan')):
        logged('fusion-'+script.removesuffix('.sh'), 'sh', ROOT/'openwrt'/script,
               work/'artifacts/mu300-apks'/out)
    call(ROOT, PYTHON, 'tools/build-release.py', 'package', '--workspace', work,
         '--profiles', MU300, '--label', 'fusion-mu300-release', env=env)


def outputs(before, location, profile):
    paths = [p for p in (location/'release').rglob(profile+'-openwrt-*.zip')
             if p not in before and not any(part.startswith('.') for part in p.relative_to(location/'release').parts)]
    if len(paths) != 1:
        raise ValueError('Expected exactly one newly built release for '+profile)
    return paths[0]


def native_env(work):
    revision = subprocess.check_output(['git','-C',str(ROOT/'installer'),'rev-parse','HEAD'], text=True).strip()
    folder = work/'artifacts/openwrt-tools'/revision[:7]
    env = os.environ.copy()
    for name, directory in (('OPENWRT_GUI_ARTIFACT','windows'), ('OPENWRT_GUI_MACOS_ARTIFACT','macos-arm64'),
                            ('OPENWRT_GUI_ANDROID_ARTIFACT','android')):
        env.setdefault(name, str(folder/directory))
    sys.path.insert(0, str(ROOT/'installer'))
    gui = runpy.run_path(str(ROOT/'installer/package_gui.py'))
    source = gui['sources']()
    for key, platform in (('OPENWRT_GUI_ARTIFACT','windows-x64'), ('OPENWRT_GUI_MACOS_ARTIFACT','macos-arm64')):
        gui['validate_artifact'](env[key], platform, source)
    runpy.run_path(str(ROOT/'installer/package_android.py'))['artifact'](env['OPENWRT_GUI_ANDROID_ARTIFACT'])
    return env


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', type=Path, required=True)
    parser.add_argument('--jobs', type=int, default=4)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args(argv)
    work = args.workspace.expanduser().resolve()
    if not 1 <= args.jobs <= 256:
        parser.error('--jobs must be between 1 and 256')
    try:
        if not shutil.which('docker') or os.geteuid() != 0:
            raise ValueError('Source release needs a Linux build host with Docker, ARM64 binfmt and rootfs assembly permissions')
        if subprocess.check_output(['git','status','--porcelain'],cwd=ROOT,text=True).strip():
            raise ValueError('Build the release from committed firmware and installer sources')
        env = native_env(work)
        prior = {p for tree in (ROOT,PRO) for p in (tree/'release').rglob('*.zip')}
        call(PRO, PYTHON, 'tools/build-release.py', 'build', '--workspace', work,
             '--profiles', 'all', '--jobs', args.jobs, '--label', 'fusion-pro-release', env=env)
        build_mu300(work, env)
        command = []
        for name, tree in (('mu300',ROOT), ('u30pro',PRO), ('f50pro',PRO)):
            command.extend(['--'+name+'-zip', outputs(prior, tree, name)])
        if args.output:
            command.extend(['--output', args.output.resolve()])
        call(ROOT, PYTHON, 'tools/fusion-build.py', 'bundle', *command, env=env)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, 'Fusion source build stopped: '+str(error)+'\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
