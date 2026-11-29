#!/usr/bin/env python3
"""Combine verified model releases into one downloadable Fusion ZIP."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import tempfile
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED, ZIP_STORED, BadZipFile

ROOT = Path(__file__).resolve().parents[1]
INSTALL = ROOT / 'tools/fusion-install.py'
SHARED = ROOT / 'installer'
API = runpy.run_path(str(INSTALL))
TARGETS = tuple(API['PROFILES'])
ADB_FILES = tuple(name for group in API['HOST_ADB'].values() for name in group)
NATIVE_FILES = ('OpenWrt-Installer.exe', 'OpenWrt-Installer-macOS.command',
                'OpenWrt-Installer.app/Contents/MacOS/openwrt-installer',
                'OpenWrt-Tools.apk', 'tools/backend/openwrt-backend.exe',
                'tools/macos/backend/openwrt-backend')
NATIVE_TREES = ('OpenWrt-Installer.app/', 'tools/backend/', 'tools/macos/backend/')
PORTABLE_ENTRIES = {'OpenWrt-Installer.py', 'desktop/installer.py', 'desktop/release.json'}
# Windows entry: the py launcher is missing on many Python installs (python.org without the launcher,
# Microsoft Store, embedded), so try it first and then python itself, both required to be 3.11+.
# ASCII only: cmd.exe reads the file in the console code page.
START_FUSION_CMD = b'\r\n'.join([
    b'@echo off',
    b'setlocal',
    b'set "FUSION_PY="',
    b'py -3 -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1 && set "FUSION_PY=py -3"',
    b'if not defined FUSION_PY python -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1 && set "FUSION_PY=python"',
    b'if not defined FUSION_PY (',
    b'    echo Python 3.11 or newer was not found. Install it from https://www.python.org/ and run this again.',
    b'    pause',
    b'    exit /b 1',
    b')',
    b'%FUSION_PY% "%~dp0Fusion-Install.py" %*',
    b'if errorlevel 1 pause',
    b''])
GUIDE = """# MU300 Fusion 通用安装包

先解压本 ZIP。连接 Android 设备并在设备上授权 ADB，再运行：

{host_instructions}

入口先读取设备型号、板型和 SoC，再校验并解压匹配的内层安装包。
{entry_points}
实际写入、备份、分区及修复仍由原安装器确认和执行。

已有独立 OpenWrt 分区时，在安装器选择“重装”，核对目标分区和容量后再确认。
重装会替换该分区的 OpenWrt 和设置。开始前请导出需要保留的配置和插件数据。
若安装中断，请使用原设备、原安装包及原事务继续。

只准备选中的内层安装包可加 --extract-only。连了多台设备时使用
--serial 指定一台；无线 ADB 已连接的设备也可从同一列表选择。

如果已经在 Fusion-机型-installer 目录准备好安装包，直接打开该目录的
安装器。重新准备到另一目录可用 --output。
"""


def add_bytes(archive, name, data, executable=False):
    member = ZipInfo(name)
    member.create_system = 3
    member.external_attr = (0o100755 if executable else 0o100644) << 16
    archive.writestr(member, data, compress_type=ZIP_DEFLATED)


def add_native(archive, original, hashes, windows_only):
    files = ('OpenWrt-Installer.exe', 'tools/backend/openwrt-backend.exe') if windows_only else NATIVE_FILES
    trees = ('tools/backend/',) if windows_only else NATIVE_TREES
    missing = set(files) - hashes.keys()
    if missing:
        raise ValueError('Missing native Fusion entry: ' + ', '.join(sorted(missing)))
    for name, wanted in sorted(hashes.items()):
        if name not in files and not name.startswith(trees):
            continue
        member = original.getinfo(name)
        copy = ZipInfo(name)
        copy.create_system = member.create_system
        copy.external_attr = member.external_attr
        copy.compress_type = ZIP_DEFLATED
        with original.open(member) as source:
            if hashlib.file_digest(source, 'sha256').hexdigest() != wanted:
                raise ValueError('Native Fusion entry checksum mismatch: ' + name)
        with original.open(member) as source, archive.open(copy, 'w') as dest:
            shutil.copyfileobj(source, dest, 1 << 20)


def assemble(inputs, destination, version, verify, *, windows_only=False, portable=False):
    if set(inputs) != set(TARGETS):
        raise ValueError('All three model profiles are required for a universal bundle')
    if not re.fullmatch(r'fusion-[A-Za-z0-9.-]+', version):
        raise ValueError('Invalid Fusion version')
    records = {}
    commit = None
    if windows_only and portable:
        raise ValueError('Choose one Fusion installer edition')
    win_instructions = '- Windows 打开 OpenWrt-Installer.exe。\n'
    linux_instructions = '- Linux 安装 ADB 后运行 python3 Fusion-Install.py。\n'
    host_instructions = (win_instructions + linux_instructions
        + '- Apple Silicon Mac 打开 OpenWrt-Installer-macOS.command。\n'
        + '- Android 打开随包的 OpenWrt-Tools.apk，在应用内选择完整通用 ZIP。\n')
    entry_points = 'Windows 和 Apple Silicon Mac 打开原生安装器，Linux 和 Intel Mac 打开命令行安装器。'
    adb_files = ADB_FILES
    if windows_only:
        host_instructions = win_instructions + linux_instructions
        entry_points = 'Windows 打开原生安装器，Linux 打开命令行安装器。'
        adb_files = API['HOST_ADB']['win32']
        verify_windows = runpy.run_path(str(SHARED/'package_gui.py'))['verify_windows_members']
    if portable:
        host_instructions = ('安装 Python 3.11 或更新版本及 Android platform-tools。\n'
                             '- Windows 运行 Start-Fusion.cmd。\n'
                             '- macOS 和 Linux 运行 python3 Fusion-Install.py。\n')
        entry_points = ('有多套 ADB 时可用 --adb 指定可执行文件。'
                        '安装和卸载都需要为同一 Python 环境安装 lz4，通过 SSH 维护时还需要 paramiko：'
                        'python -m pip install --user lz4 paramiko。')
    guide = GUIDE.format(host_instructions=host_instructions, entry_points=entry_points)
    for target in TARGETS:
        path = inputs[target]
        verify(target, path)
        with ZipFile(path) as archive:
            if windows_only:
                verify_windows(archive.namelist())
            if portable:
                names = set(archive.namelist())
                if not PORTABLE_ENTRIES.issubset(names):
                    raise ValueError(f'Python installer entry missing in {path}')
                if (names.intersection(NATIVE_FILES) or
                        any(n.startswith((*NATIVE_TREES, 'OpenWrt-Diff-Studio', 'tools/legacy/installer.exe'))
                            for n in names)):
                    raise ValueError(f'Portable release contains a native installer or Diff Studio: {path}')
            list(API['safe_members'](archive))
            profile, release = API['payload_identity'](archive)
        source = release['source_commit']
        if (profile != target or release['source_dirty'] is not False
                or not release['private_version'].startswith(version + '-r')
                or not re.fullmatch(r'[0-9a-f]{40}', source)
                or (commit is not None and source != commit)):
            raise ValueError(f'Wrong profile, version or source revision in {path}')
        commit = source
        records[target] = {'bytes': path.stat().st_size, 'sha256': API['digest'](path),
                           'kernel_release': release['kernel_release'],
                           'image_version': release['image_version']}
    destination = Path(destination).absolute()
    checksum = destination.with_name(destination.name + '.sha256')
    if destination.exists() or destination.is_symlink() or checksum.exists() or checksum.is_symlink():
        raise ValueError('An existing release will not be overwritten')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.fusion-build-', dir=destination.parent) as temp:
        pending = Path(temp) / 'bundle.zip'
        with ZipFile(pending, 'x') as archive:
            add_bytes(archive, 'START-HERE.md', guide.encode())
            add_bytes(archive, 'Fusion-Install.py', INSTALL.read_bytes())
            add_bytes(archive, 'fusion_model_compat.py', (SHARED / 'backend/model_compat.py').read_bytes())
            add_bytes(archive, 'LICENSE-OpenWrt-Tools', (SHARED / 'LICENSE').read_bytes())
            add_bytes(archive, 'Start-Fusion.cmd', START_FUSION_CMD)
            adb = {}
            if not portable:
                with ZipFile(inputs['mu300']) as native:
                    expected = json.loads(native.read('desktop/manifest.json'))['desktop']
                    add_native(archive, native, expected, windows_only)
                    for name in adb_files:
                        data = native.read(name)
                        adb[name] = hashlib.sha256(data).hexdigest()
                        if adb[name] != expected[name]:
                            raise ValueError(f'Bundled ADB file differs from the native manifest: {name}')
                        add_bytes(archive, name, data, executable=name == 'tools/macos/adb')
            add_bytes(archive, 'fusion-bundle.json', json.dumps(
                {'format': 1, 'version': version, 'source_commit': commit,
                 'installer_set': 'portable' if portable else 'windows' if windows_only else 'all',
                 'payloads': records, 'adb': adb}, indent=2).encode() + b'\n')
            for target, path in inputs.items():
                archive.write(path, f'payloads/{target}.zip', compress_type=ZIP_STORED)
        with ZipFile(pending) as archive:
            for target, record in records.items():
                with archive.open(f'payloads/{target}.zip') as member:
                    if hashlib.file_digest(member, 'sha256').hexdigest() != record['sha256']:
                        raise ValueError(f'{target} bundle copy differs from its verified input')
        pending_hash = API['digest'](pending)
        # Hard-link from the same filesystem so a concurrent release cannot be overwritten.
        os.link(pending, destination)
        try:
            with checksum.open('x', encoding='ascii') as stream:
                stream.write(f'{pending_hash}  {destination.name}\n')
        except OSError:
            destination.unlink()
            raise
    return destination


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for target in TARGETS:
        parser.add_argument(f'--{target}-zip', type=Path, required=True)
    parser.add_argument('--output', type=Path)
    editions = parser.add_mutually_exclusive_group()
    editions.add_argument('--windows-only', action='store_true', help='Bundle Windows edition payloads')
    editions.add_argument('--portable', action='store_true', help='Bundle the Python and host ADB edition')
    opts = parser.parse_args(argv)
    version = (ROOT / 'release-version').read_text(encoding='utf-8').strip()
    edition = '-portable' if opts.portable else '-windows' if opts.windows_only else ''
    output = opts.output or ROOT / 'release' / f'MU300-{version}-universal{edition}.zip'

    def verify(target, path):
        source = ROOT if target == 'mu300' else ROOT / 'platforms/u30pro'
        checker = runpy.run_path(str(source / 'tools/build-release.py'))['verify_archive']
        checker(path, require_diff=not opts.portable, require_android=not (opts.windows_only or opts.portable),
                windows_only=opts.windows_only, portable=opts.portable)

    try:
        print(assemble({t: getattr(opts, f'{t}_zip') for t in TARGETS}, output, version, verify,
                       windows_only=opts.windows_only, portable=opts.portable))
    except (KeyError, ValueError, OSError, BadZipFile) as error:
        parser.exit(1, f'Fusion bundle: {error}\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
