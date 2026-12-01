#!/usr/bin/env python3
"""Canonical clone-to-ZIP pipeline, always under build-release.py's lock."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import stat
import subprocess
import sys
import time

TOP = Path(__file__).resolve().parents[1]
REPO = TOP.parents[1]  # repository root: shared sources
# The release checks of a compiled root, in two groups with a receipt each.
# The source checks read the repository's sources (shared and Pro), the installer, the shared kernel and
# the ARM64 runtime of the prepared root (every product installs the same
# package database), not the selected product, so one passed run covers each
# product of a build. The root check reads the product's prepared root and
# runs for every product. Unchanged inputs are not checked again
# (U30PRO_FORCE_TESTS=1 reruns them).
SOURCE_STEPS = (('sh', 'tools/test-u30pro-native.sh'),
                ('python', 'tests/u30pro_boot_adapter.py'))
ROOT_STEPS = (('python', 'tools/test-u30pro-root.py'),)
# Written by package() for each release: they carry the build's version, so
# they differ between builds without any input change. The compile-time checks
# do not read them.
RELEASE_FILES = frozenset(('etc/mu300/release.json', 'etc/mu300/image-version',
                           'etc/unisoc-ota/current.json'))


def load(name):
    return runpy.run_path(str(TOP/'tools'/name))


def call(*args):
    print('Build step: '+' '.join(map(str, args)), flush=True)
    subprocess.run(list(map(str, args)), cwd=TOP, check=True)


def root_manifest(root):
    """Digest of every entry's path, type, mode, owner and content (not times)."""
    total = hashlib.sha256()
    root = Path(root)
    for directory, dirs, files in os.walk(root):
        dirs.sort()
        for name in sorted(dirs + files):
            path = Path(directory)/name
            rel = path.relative_to(root).as_posix()
            if rel in RELEASE_FILES:
                continue
            info = os.lstat(path)
            total.update(f'{rel}\0{info.st_mode:o}\0{info.st_uid}:{info.st_gid}\0'.encode())
            if stat.S_ISLNK(info.st_mode):
                total.update(os.readlink(path).encode())
            elif stat.S_ISREG(info.st_mode):
                with open(path, 'rb') as stream:
                    total.update(hashlib.file_digest(stream, 'sha256').digest())
            total.update(b'\n')
    return total.hexdigest()


def git(*args):
    return subprocess.check_output(['git', '-c', 'safe.directory=*', *args], text=True).strip()


def tree_of(path):
    """The committed tree id of a directory (through a symlink, in whichever repository
    holds it: the submodule or the parent tree), or None while it has uncommitted changes."""
    real = Path(path).resolve()
    top = Path(git('-C', str(real), 'rev-parse', '--show-toplevel')).resolve()
    rel = real.relative_to(top).as_posix()
    if git('-C', str(top), 'status', '--porcelain', '--untracked-files=no', '--', rel):
        return None
    return git('-C', str(top), 'rev-parse', 'HEAD:'+rel if rel != '.' else 'HEAD^{tree}')


def test_inputs(package):
    """What each check group reads: (source inputs, root inputs), or (None, None)
    while the Pro sources or installer have uncommitted changes."""
    sources, installer = tree_of(REPO), tree_of(REPO/'installer')
    if sources is None or installer is None:
        return None, None
    shared = {'sources': sources,
              'installer': installer,
              'kernel_image': package['digest'](package['KERNEL']/'arch/arm64/boot/Image'),
              'packages': package['digest'](package['ROOT']/'lib/apk/db/installed')}
    return shared, dict(shared, product=package['MODEL']['id'], root=root_manifest(package['ROOT']))


def release_checks(run, steps, inputs, receipts, force=False):
    """Run steps unless a receipt records these steps and inputs as passed; record a pass."""
    if inputs is not None:
        inputs = dict(inputs, steps=[' '.join(step) for step in steps])
    key = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest() if inputs else None
    receipt = receipts/(key+'.json') if key else None
    names = ', '.join(Path(script).name for _, script in steps)
    if receipt and receipt.is_file() and not force:
        passed = json.loads(receipt.read_text())
        if passed.get('inputs') == inputs:
            print(f"Release checks skipped ({names}): inputs unchanged since {passed['passed_at']} "
                  f"(receipt {key[:12]}; U30PRO_FORCE_TESTS=1 reruns them)", flush=True)
            return False
    reason = ('forced by U30PRO_FORCE_TESTS' if force else 'uncommitted Pro sources' if not inputs
              else 'no passed run for these inputs')
    print(f'Release checks run ({names}): '+reason, flush=True)
    for program, script in steps:
        started = time.monotonic()
        run(sys.executable if program == 'python' else program, TOP/script)
        print(f'Release check passed in {time.monotonic()-started:.0f} s: {script}', flush=True)
    if receipt:
        receipts.mkdir(parents=True, exist_ok=True)
        pending = receipt.with_suffix('.tmp')
        pending.write_text(json.dumps({'inputs': inputs, 'key': key,
                                       'passed_at': time.strftime('%Y-%m-%dT%H:%M:%S%z')}, indent=2)+'\n')
        pending.replace(receipt)
    return True


def root_image(work, layout):
    image = layout['rootfs_image']
    dockerfile = TOP/'tools/build/u30pro-rootfs.Dockerfile'
    bootstrap = load('u30pro-bootstrap.py')
    expected = {'org.u30pro.base-sha256': bootstrap['LOCK']['assets']['rootfs']['sha256'],
                'org.u30pro.builder-sha256': bootstrap['sha'](dockerfile)}
    result = subprocess.run(['docker', 'image', 'inspect', image], capture_output=True, text=True)
    if result.returncode == 0:
        info = json.loads(result.stdout)[0]
        labels = info.get('Config', {}).get('Labels') or {}
        if info['Architecture'] != 'arm64' or any(labels.get(k) != v for k,v in expected.items()):
            raise ValueError('Build image tag has an unreviewed recipe; inspect '+image)
    else:
        call('docker', 'build', '--platform', 'linux/arm64', '-t', image,
             *[arg for k,v in expected.items() for arg in ('--label', k+'='+v)],
             '-f', dockerfile, work/'cache/u30pro-root')
    # This also reports missing host ARM64 binfmt support before root mutation.
    call('docker', 'run', '--rm', '--platform', 'linux/arm64', '--entrypoint', '/usr/bin/ucode',
         image, '-e', "import * as fs from 'fs'; print('ARM64 target ucode ready\\n');")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--jobs', type=int, default=2)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument('--prepare-only', action='store_true')
    mode.add_argument('--compile-only', action='store_true')
    args = p.parse_args()
    if not 1 <= args.jobs <= 256:
        p.error('--jobs must be between 1 and 256')
    if os.environ.get('U30PRO_BUILD_LOCKED') != '1':
        raise ValueError('Use tools/build-release.py build')
    _, work, layout = load('build-settings.py')['settings']()
    if os.geteuid() != 0:
        raise ValueError('Rootfs assembly needs root ownership and permissions; run sudo python3 '
                         'tools/build-release.py build --workspace '+str(work)+' --jobs '+str(args.jobs))
    required = ('docker', 'git', 'make', 'gcc', 'cmake', 'clang', 'ld.lld',
                'llvm-ar', 'llvm-nm', 'llvm-objcopy', 'llvm-objdump', 'llvm-readelf',
                'llvm-size', 'llvm-strip', 'zstd', 'xz', 'lz4', 'patch', 'cpio',
                'openssl', 'depmod', 'readelf')
    compiler = load('u30pro-compiler.py')
    external_compiler = layout['compiler']['kind'] == 'docker-volume'
    if external_compiler:
        required += ('aarch64-linux-gnu-g++', 'aarch64-linux-gnu-strip')
    missing = [name for name in required if shutil.which(name) is None]
    if missing:
        raise ValueError('Install the documented Linux build dependencies: '+', '.join(missing))
    # installer/ is part of this source tree; the clean-tree checks of the release runner cover it.
    if not (REPO/'installer/package_gui.py').is_file():
        raise ValueError('installer/ is missing from this checkout')
    load('u30pro-bootstrap.py')['provision'](layout, work)
    root_image(work, layout)
    call('sh', REPO/'openwrt/build-lpac.sh', layout['lpac_apks'])
    call('sh', TOP/'openwrt/build-hostapd.sh', layout['wifi_apks'])
    decoder = [sys.executable, REPO/'tools/ble-decoder/build.py', '--output', layout['bluetooth_decoder']]
    if external_compiler:
        call(*decoder)
    else:
        # The OpenWrt wrapper adds --sysroot only when STAGING_DIR is set. Without it GCC also
        # searches the build host's /usr/include and mixes glibc headers into the musl C++ build.
        compiler['execute'](decoder + ['--cross-compile', compiler['prefix'](layout)], layout, work)
    package = load('u30pro-package.py')
    if not package['STAGE'].exists():
        package['bootstrap']()
    package['owned']()
    state = json.loads((package['STAGE']/'state.json').read_text())
    if state.get('base') != package['BASE_SHA']:
        raise ValueError('Prepared root belongs to a different OpenWrt base')
    if state['step'] == 'base-extracted':
        package['dependencies']()
    # A retained root installed from another package list stops here, before the kernel build.
    package['check_dependencies']()
    compiler['static_tools'](layout, work, args.jobs)
    compiler['development_libraries'](layout, work, args.jobs)
    if not args.compile_only:
        sys.path.insert(0, str(REPO/'installer'))
        gui = runpy.run_path(str(REPO/'installer/package_gui.py'))
        selected = load('u30pro-build.py')['installer_paths'](layout)
        source = gui['sources']()
        for name, platform in (('windows','windows-x64'), ('macos-arm64','macos-arm64')):
            if name in selected:
                gui['validate_artifact'](selected[name], platform, source)
        if 'android' in selected:
            runpy.run_path(str(REPO/'installer/package_android.py'))['artifact'](selected['android'])
        call(sys.executable, TOP/'tools/u30pro-build.py', 'check')
    if args.prepare_only:
        print('Public dependencies and static tools ready; no kernel/firmware package built', flush=True)
        return
    call(sys.executable, TOP/'tools/u30pro-build.py', 'kernel', '--jobs', args.jobs)
    call(sys.executable, TOP/'tools/u30pro-runtime.py')
    package['sources']()
    package['finish']()
    source_inputs, root_inputs = test_inputs(package)
    force = os.environ.get('U30PRO_FORCE_TESTS') == '1'
    receipts = work/'state/u30pro-release-checks'
    release_checks(call, SOURCE_STEPS, source_inputs, receipts, force=force)
    release_checks(call, ROOT_STEPS, root_inputs, receipts, force=force)
    wrapped = package['STAGE']/'Image.wrapped'
    if wrapped.exists():
        proof = json.loads(wrapped.with_suffix('.manifest.json').read_text())
        if proof['input_sha256'] != package['digest'](package['KERNEL']/'arch/arm64/boot/Image'):
            package['clean_staging']()
    if args.compile_only:
        print('Firmware ready for packaging; native installer binaries were not used', flush=True)
        return
    package['package']()


if __name__ == '__main__':
    main()
