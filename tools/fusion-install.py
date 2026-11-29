#!/usr/bin/env python3
"""Select and prepare the matching installer in an extracted Fusion bundle."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import runpy
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
PROFILES = {'mu300': 'mu300-family', 'u30pro': 'u30pro', 'f50pro': 'f50pro'}
HOST_ADB = {
    'win32': ('tools/adb.exe', 'tools/AdbWinApi.dll', 'tools/AdbWinUsbApi.dll', 'tools/ADB-NOTICE.txt'),
    'darwin': ('tools/macos/adb', 'tools/macos/ADB-NOTICE.txt'),
}
PROPERTIES = ('ro.product.model', 'ro.product.device', 'ro.board.platform')
WINDOWS_DEVICE = re.compile(r'(?:con|conin\$|conout\$|prn|aux|nul|(?:com|lpt)[1-9¹²³])', re.I)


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


def payload_identity(archive):
    manifest = json.loads(archive.read('desktop/manifest.json'))
    release = json.loads(archive.read('desktop/release.json'))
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


def find_payload(root, target):
    catalog = json.loads((root / 'fusion-bundle.json').read_text(encoding='utf-8'))
    if catalog.get('format') != 1 or set(catalog.get('payloads', {})) != set(PROFILES):
        raise ValueError('Invalid Fusion bundle catalog')
    record = catalog['payloads'][target]
    path = root / 'payloads' / f'{target}.zip'
    if (path.is_symlink() or path.resolve().parent != root.resolve() / 'payloads'
            or path.stat().st_size != record['bytes'] or digest(path) != record['sha256']):
        raise ValueError('Selected installer archive failed its integrity check')
    with zipfile.ZipFile(path) as archive:
        found, release = payload_identity(archive)
    if (found != target or release['source_commit'] != catalog['source_commit']
            or release['image_version'] != record['image_version']):
        raise ValueError('Selected archive belongs to another profile or release')
    return path


def safe_members(archive):
    seen = set()
    for member in archive.infolist():
        name = member.filename.removesuffix('/')
        path = PurePosixPath(name)
        kind = stat.S_IFMT(member.external_attr >> 16)
        if (not name or '\\' in name or any(ord(c) < 32 for c in name)
                or path.is_absolute() or path.as_posix() != name
                or any(p in ('.', '..') or p.endswith((' ', '.')) or any(c in p for c in ':"<>|?*')
                       or WINDOWS_DEVICE.fullmatch(p.partition('.')[0].rstrip(' ')) for p in path.parts)
                or kind not in (0, stat.S_IFDIR if member.is_dir() else stat.S_IFREG)
                or name.casefold() in seen):
            raise ValueError(f'Unsafe or duplicate archive member: {name!r}')
        seen.add(name.casefold())
        yield member, path


def prepare(archive_path, output):
    output = output.expanduser().absolute()
    if output.exists() or output.is_symlink():
        raise ValueError(f'Installer directory already exists: {output}')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.fusion-', dir=output.parent) as work:
        stage = Path(work) / 'installer'
        stage.mkdir()
        with zipfile.ZipFile(archive_path) as archive:
            members = list(safe_members(archive))
            for member, relative in members:
                path = stage.joinpath(*relative.parts)
                if member.is_dir():
                    path.mkdir(parents=True, exist_ok=True)
                    continue
                path.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as source, path.open('xb') as dest:
                    shutil.copyfileobj(source, dest, length=1 << 20)
                path.chmod(0o755 if member.external_attr >> 16 & 0o111 else 0o644)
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
        path = find_payload(HERE, target)
        output = prepare(path, opts.output or HERE / f'Fusion-{target}-installer')
        print(f'Selected {target}; verified installer: {output}', flush=True)
        if not opts.extract_only:
            if portable:
                host_requirements()
            return launch(output, adb, serial, portable=portable)
    except (KeyError, ValueError, OSError, zipfile.BadZipFile, subprocess.SubprocessError) as error:
        parser.exit(1, f'Fusion installer: {error}\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
