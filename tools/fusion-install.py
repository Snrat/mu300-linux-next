#!/usr/bin/env python3
"""Select and prepare the matching installer in an extracted Fusion bundle.

The bundle (format 2, installer/backend/fusion_components.py) stores every file once;
this entry verifies the components of the product ADB reports and composes its installer
directory, the same tree as that product's release ZIP.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import runpy
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
PROFILES = {'mu300': 'mu300-family', 'u30pro': 'u30pro', 'f50pro': 'f50pro'}
HOST_ADB = {
    'win32': ('tools/adb.exe', 'tools/AdbWinApi.dll', 'tools/AdbWinUsbApi.dll', 'tools/ADB-NOTICE.txt'),
    'darwin': ('tools/macos/adb', 'tools/macos/ADB-NOTICE.txt'),
}
PROPERTIES = ('ro.product.model', 'ro.product.device', 'ro.board.platform')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def variant(properties, compatible):
    model, board, platform = (properties.get(k, '').strip() for k in PROPERTIES)
    if not model or not board or not platform:
        raise ValueError('Android did not report the model, board and SoC')
    if platform == 'ums9632':
        # Reject conflicting identities before using the shared adapter classifier.
        identities = {
            profile for name in (model, board) for profile in ('u30pro', 'f50pro')
            if compatible(name, '', platform, profile)[1] is None
        }
        if len(identities) != 1:
            raise ValueError('Ambiguous or unsupported UMS9632 model')
        return identities.pop()
    if platform == 'ums9620':
        profile, warning = compatible(model, board, platform, 'mu300-family')
        if warning is None and profile in ('f50', 'u30air', 'v50'):
            return 'mu300'
    raise ValueError('Device does not match a Fusion firmware profile')


def connected_android(adb, serial):
    def call(*args):
        return subprocess.run([adb, *args], check=True, capture_output=True,
                              text=True, encoding='utf-8', errors='replace', timeout=15).stdout
    entries = {}
    for line in call('devices').splitlines()[1:]:
        fields = line.split()
        if len(fields) == 2:
            entries[fields[0]] = fields[1]
    if serial is None:
        if len(entries) != 1:
            raise ValueError('Connect exactly one Android device or select it with --serial')
        serial = next(iter(entries))
    if entries.get(serial) != 'device':
        raise ValueError('Selected Android device is offline or has not authorized ADB')
    values = {field: call('-s', serial, 'shell', 'getprop', field).strip() for field in PROPERTIES}
    return serial, values


def components():
    """The bundle's copy of the format module; in the source tree, the installer backend's."""
    for path in (HERE / 'fusion_components.py', HERE.parent / 'installer/backend/fusion_components.py'):
        if path.is_file():
            return runpy.run_path(str(path))
    raise ValueError('fusion_components.py is missing; extract the whole Fusion ZIP again')


def payload_identity(read):
    """Model and release of an installer, given read(name) -> bytes for its files."""
    manifest = json.loads(read('desktop/manifest.json'))
    release = json.loads(read('desktop/release.json'))
    platform, product = manifest.get('platform'), manifest.get('product')
    if platform == 'u30pro' and product in ('u30pro', 'f50pro'):
        target = product
    elif platform in (None, 'mu300') and product in (None, 'mu300'):
        target = 'mu300'
    else:
        raise ValueError('Unrecognized model metadata in native package')
    if release.get('profile') != target:
        raise ValueError('Native manifest and release profile disagree')
    kernel = release.get('kernel_release', '')
    required = '6.18.'
    if not isinstance(kernel, str) or not kernel.startswith(required):
        raise ValueError(f'{target} requires Linux {required[:-1]} on this release line')
    return target, release


def bundle_reader(root):
    """open_member for an extracted bundle: regular files inside ROOT, within their size limit."""
    root = root.resolve()

    def open_member(name, limit):
        path = root.joinpath(*components()['safe_path'](name).parts)
        if path.is_symlink() or not path.is_file() or path.resolve().parent != path.parent.resolve() \
                or not path.resolve().is_relative_to(root) or path.stat().st_size > limit:
            raise ValueError('Missing or invalid Fusion bundle member: ' + name)
        return path.open('rb')
    return open_member


def prepare(root, target, output):
    """Verify TARGET's components in the extracted bundle ROOT and compose its installer at OUTPUT."""
    output = output.expanduser().absolute()
    if output.exists() or output.is_symlink():
        raise ValueError(f'Installer directory already exists: {output}')
    api = components()
    read = bundle_reader(root)
    catalog = api['load_catalog'](read)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.fusion-', dir=output.parent) as work:
        stage = Path(work) / 'installer'
        stage.mkdir()
        api['compose'](read, catalog, target, stage)
        found, release = payload_identity(lambda name: (stage / name).read_bytes())
        row = catalog['payloads'][target]
        if (found != target or release.get('source_commit') != catalog['source_commit']
                or release.get('image_version') != row['image_version']):
            raise ValueError('Selected installer belongs to another profile or release')
        if output.exists() or output.is_symlink():
            raise ValueError(f'Installer directory already exists: {output}')
        stage.rename(output)
    return output


def adb_program(explicit, *, portable=False):
    if explicit:
        adb = shutil.which(str(Path(explicit).expanduser()))
        if not adb:
            raise ValueError(f'ADB executable not found: {explicit}')
        return str(Path(adb).resolve())
    files = None if portable else HOST_ADB.get(sys.platform)
    if files:
        bundle = json.loads((HERE / 'fusion-bundle.json').read_text(encoding='utf-8'))
        if sys.platform == 'darwin' and bundle.get('installer_set') == 'windows':
            files = None
    if files:
        declared = bundle['adb']
        for name in files:
            path = HERE / name
            if path.is_symlink() or not path.resolve().is_relative_to(HERE) or digest(path) != declared[name]:
                raise ValueError(f'Bundled ADB file failed verification: {name}')
        return str(HERE / files[0])
    adb = shutil.which('adb')
    if not adb:
        raise ValueError('ADB was not found; install Android platform-tools or use --adb')
    return adb


def host_requirements():
    """The Python installer builds the boot image's LZ4 ramdisk on this computer."""
    if importlib.util.find_spec('lz4') is None:
        raise ValueError('this Python needs the lz4 module to build the boot image; run: '
                         f'"{sys.executable}" -m pip install --user lz4 paramiko'
                         ' / 安装需要 Python 的 lz4 模块来构建启动镜像，请先运行上面的命令')


def launch(output, adb, serial, *, portable=False):
    if portable:
        command = [sys.executable, str(output / 'OpenWrt-Installer.py'), '--adb', adb, '--serial', serial]
    elif sys.platform == 'win32':
        command = [str(output / 'OpenWrt-Installer.exe')]
    elif (sys.platform == 'darwin' and platform.machine() == 'arm64'
          and (output / 'OpenWrt-Installer.app').is_dir()):
        command = ['/usr/bin/open', str(output / 'OpenWrt-Installer.app')]
    else:
        command = [sys.executable, str(output / 'OpenWrt-Installer.py'), '--adb', adb, '--serial', serial]
    return subprocess.run(command, cwd=output, env={**os.environ, 'ANDROID_SERIAL': serial}).returncode


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--serial', help='ADB device serial, required when several devices are attached')
    parser.add_argument('--adb', help='Path to an installed ADB executable (or adb on PATH)')
    parser.add_argument('--output', type=Path, help='Where to prepare the selected installer')
    parser.add_argument('--extract-only', action='store_true', help='Prepare without opening the installer')
    opts = parser.parse_args(argv)
    try:
        catalog = json.loads((HERE / 'fusion-bundle.json').read_text(encoding='utf-8'))
        portable = catalog.get('installer_set') == 'portable'
        adb = adb_program(opts.adb, portable=portable)
        compatible = runpy.run_path(str(HERE / 'fusion_model_compat.py'))['mu300_android']
        serial, properties = connected_android(adb, opts.serial)
        target = variant(properties, compatible)
        output = prepare(HERE, target, opts.output or HERE / f'Fusion-{target}-installer')
        print(f'Selected {target}; verified installer: {output}', flush=True)
        if not opts.extract_only:
            if portable:
                host_requirements()
            return launch(output, adb, serial, portable=portable)
    except (KeyError, ValueError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f'Fusion installer: {error}\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
