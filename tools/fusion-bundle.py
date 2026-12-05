#!/usr/bin/env python3
"""Combine verified model releases into one downloadable Fusion ZIP (bundle format 2).

Every file of the three installers is stored once under components/<sha256>
(installer/backend/fusion_components.py describes the format). Each root filesystem
archive becomes one gzip stream whose deflate parts are shared: the tar members
that are byte-identical in every image, those shared by the platform's products,
the product's own, and the tar end (tools/rootfs-archive.py makes identical files
identical members). The two records that hold the archive's hash
(payload/payload.sha256 and desktop/manifest.json) are updated to the new archive,
and every product is recomposed from the written bundle and verified again.
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
from posixpath import dirname
import re
import runpy
import shutil
import stat
import struct
import subprocess
import tarfile
import tempfile
import zlib
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED, ZIP_STORED, BadZipFile

ROOT = Path(__file__).resolve().parents[1]
INSTALL = ROOT / 'tools/fusion-install.py'
SHARED = ROOT / 'installer'
API = runpy.run_path(str(INSTALL))
COMPONENTS_FILE = SHARED / 'backend/fusion_components.py'
COMPONENTS = runpy.run_path(str(COMPONENTS_FILE))
SIGNATURE_FILE = SHARED / 'backend/fusion_signature.py'
SIGNATURE = runpy.run_path(str(SIGNATURE_FILE))
SIGNERS_FILE = SHARED / 'backend' / SIGNATURE['SIGNERS_FILE']
DRIVER = ROOT / 'tools/fusion_driver.py'
REMOTE = ROOT / 'tools/fusion_remote.py'


def updater_files():
    """The device updater the portable entry uploads (name in fusion-update/ -> repository source)."""
    return runpy.run_path(str(REMOTE))['UPDATER_FILES']
ROOTFS = COMPONENTS['ROOTFS']
PLATFORM_OF = {'mu300': 'ums9620', 'u30pro': 'ums9632', 'f50pro': 'ums9632'}
GZIP_HEADER = bytes.fromhex('1f8b08000000000000ff')  # deflate, no name, no time, unknown OS
TAR_END = bytes(1024)
TARGETS = tuple(API['PROFILES'])
ADB_FILES = tuple(name for group in API['HOST_ADB'].values() for name in group)
NATIVE_FILES = ('OpenWrt-Installer.exe', 'OpenWrt-Installer-macOS.command',
                'OpenWrt-Installer.app/Contents/MacOS/openwrt-installer',
                'tools/backend/openwrt-backend.exe',
                'tools/macos/backend/openwrt-backend')
NATIVE_TREES = ('OpenWrt-Installer.app/', 'tools/backend/', 'tools/macos/backend/')
# a product carries its release description; the host Python installer is no longer part of it (G6f)
PORTABLE_ENTRIES = {'desktop/release.json'}
HOST_INSTALLER = {'OpenWrt-Installer.py', 'desktop/installer.py'}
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

入口先读取设备型号、板型和 SoC，再校验通用包里的组件，拼出匹配机型的安装目录。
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


def backend_files():
    """installer/ files that Fusion-Install.py --install/--uninstall run from source: the backend
    package and its entry, the online F2FS resize helper, the MU300 storage library, and the boot
    codec the backend loads through installer/resources.py."""
    names = ['backend_entry.py', 'resources.py', 'device/f2fs-online-arm64', 'device/build.json',
             'device/f2fs-online.c', 'runtime/storage-mu300.sh']
    for top in ('backend', 'runtime/boot-codec'):
        names += sorted(path.relative_to(SHARED).as_posix() for path in (SHARED / top).rglob('*')
                        if path.is_file() and '__pycache__' not in path.parts and path.suffix != '.pyc')
    return names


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


def sha(data):
    return hashlib.sha256(data).hexdigest()


def inner_files(path):
    """One verified model release as {name: (data, mode)}; only regular files and directories."""
    files, directories = {}, set()
    with ZipFile(path) as archive:
        for member in archive.infolist():
            name = member.filename.removesuffix('/')
            COMPONENTS['safe_path'](name)
            kind = stat.S_IFMT(member.external_attr >> 16)
            if member.is_dir():
                if kind not in (0, stat.S_IFDIR):
                    raise ValueError(f'Unsafe archive member: {name!r}')
                directories.add(name)
                continue
            if kind not in (0, stat.S_IFREG) or name in files:
                raise ValueError(f'Unsafe or duplicate archive member: {name!r}')
            files[name] = (archive.read(member), 0o755 if member.external_attr >> 16 & 0o111 else 0o644)
    for directory in directories:
        if not any(name.startswith(directory + '/') for name in files):
            raise ValueError(f'Empty directory in {path}: {directory}')
    if ROOTFS not in files:
        raise ValueError(f'No {ROOTFS} in {path}')
    return files


def tar_members(data):
    """The members of a gzip tar archive as (TarInfo, raw header and data blocks), in order."""
    raw = zlib.decompress(data, 31)
    archive = tarfile.open(fileobj=io.BytesIO(raw), mode='r:')
    members = archive.getmembers()
    if raw[archive.offset:].strip(bytes(1)):
        raise ValueError('Data after the end of the root filesystem archive')
    ends = [member.offset for member in members[1:]] + [archive.offset]
    return [(member, raw[member.offset:end]) for member, end in zip(members, ends)]


def layer_levels(rootfs):
    """Level of every member of every product: 0 shared by all, 1 by the platform's products, 2 own.

    A member never sits below its parent directories or, for a hard link, its target, so each
    product's reordered archive still creates them first; and a shared member has one level in
    every product that shares it, so the shared parts are identical."""
    blocks = {t: {m.name: b for m, b in rows} for t, rows in rootfs.items()}
    mates = {t: [q for q in TARGETS if PLATFORM_OF[q] == PLATFORM_OF[t]] for t in TARGETS}

    def same(name, group):
        first = blocks[group[0]].get(name)
        return first is not None and all(blocks[q].get(name) == first for q in group)

    level = {t: {m.name: 0 if same(m.name, TARGETS) else 1 if len(mates[t]) > 1 and same(m.name, mates[t]) else 2
                 for m, _ in rootfs[t]} for t in TARGETS}
    changed = True
    while changed:
        changed = False
        for t in TARGETS:
            for member, _ in rootfs[t]:
                need = level[t][member.name]
                parent = dirname(member.name)
                while parent:
                    need = max(need, level[t].get(parent, 0))
                    parent = dirname(parent)
                if member.islnk():
                    need = max(need, level[t][member.linkname])
                if need != level[t][member.name]:
                    level[t][member.name], changed = need, True
        for t in TARGETS:
            for name, value in level[t].items():
                if value == 0 and any(level[q][name] for q in TARGETS):
                    for q in TARGETS:
                        level[q][name] = max(level[q][name], 1)
                    changed = True
                if value == 1 and len(mates[t]) > 1:
                    top = max(level[q][name] for q in mates[t])
                    if top > 1:
                        for q in mates[t]:
                            level[q][name] = 2
                        changed = True
    return level


def deflate(data, final=False):
    """Raw deflate data that does not depend on what comes before it."""
    compressor = zlib.compressobj(6, zlib.DEFLATED, -15)
    return compressor.compress(data) + compressor.flush(zlib.Z_FINISH if final else zlib.Z_FULL_FLUSH)


def layered_rootfs(rootfs):
    """{target: [part bytes]} whose concatenation is one gzip stream of the reordered archive."""
    level = layer_levels(rootfs)
    chunks = {t: [b''.join(b for m, b in rootfs[t] if level[t][m.name] == n) for n in range(3)] for t in TARGETS}
    if len({chunks[t][0] for t in TARGETS}) != 1:
        raise ValueError('Shared root filesystem part differs between products')
    for t in TARGETS:
        if any(chunks[q][1] != chunks[t][1] for q in TARGETS if PLATFORM_OF[q] == PLATFORM_OF[t]):
            raise ValueError('Platform root filesystem part differs between products of ' + PLATFORM_OF[t])
    end = deflate(TAR_END, final=True)
    parts = {}
    for t in TARGETS:
        crc, size, body = 0, 0, [GZIP_HEADER]
        for chunk in chunks[t] + [TAR_END]:
            crc, size = zlib.crc32(chunk, crc), size + len(chunk)
        body += [deflate(chunk) for chunk in chunks[t] if chunk] + [end, struct.pack('<II', crc, size & 0xffffffff)]
        parts[t] = body
    return parts


def rewrite_records(files, rootfs):
    """Point the release's two records of the archive hash at the layered archive."""
    old, new = sha(files[ROOTFS][0]), sha(rootfs)
    listing = 'payload/payload.sha256'
    text = files[listing][0].decode('ascii')
    line = f'{old}  mu300-openwrt.tar.gz'
    if text.splitlines().count(line) != 1:
        raise ValueError('payload.sha256 does not record the root filesystem archive once')
    updated = text.replace(line, f'{new}  mu300-openwrt.tar.gz').encode('ascii')
    manifest = json.loads(files['desktop/manifest.json'][0])
    magisk = manifest['magisk']
    if (manifest['magisk_layout'].get('mu300-openwrt.tar.gz') != ROOTFS or magisk.get(ROOTFS) != old
            or magisk.get(listing) != sha(files[listing][0])):
        raise ValueError('desktop/manifest.json does not record the root filesystem archive')
    magisk[ROOTFS], magisk[listing] = new, sha(updated)
    files = dict(files)
    files[ROOTFS] = (rootfs, 0o644)
    files[listing] = (updated, files[listing][1])
    files['desktop/manifest.json'] = (json.dumps(manifest, indent=2).encode() + b'\n', files['desktop/manifest.json'][1])
    return files


def self_check(bundle, expected, rootfs, verify):
    """Compose every product from the written bundle; it must be the expected release, verified again."""
    with ZipFile(bundle) as archive:
        def open_member(name, limit):
            member = archive.getinfo(name)
            if member.file_size > limit:
                raise ValueError('Fusion member exceeds its limit: ' + name)
            return archive.open(member)
        catalog = COMPONENTS['load_catalog'](open_member)
        listed = catalog.get('updater')
        if not isinstance(listed, dict) or set(listed) != set(updater_files()) or any(
                hashlib.sha256(archive.read('fusion-update/' + name)).hexdigest() != digest
                for name, digest in listed.items()):
            raise ValueError('The device updater differs from the digests in the catalog')
        for target in TARGETS:
            with tempfile.TemporaryDirectory(prefix='.fusion-check-', dir=Path(bundle).parent) as temp:
                staging = Path(temp) / 'installer'
                staging.mkdir()
                COMPONENTS['compose'](open_member, catalog, target, staging)
                composed = {p.relative_to(staging).as_posix(): p.read_bytes() for p in staging.rglob('*') if p.is_file()}
                if composed != {name: data for name, (data, _) in expected[target].items()}:
                    raise ValueError(f'{target}: the composed installer differs from its release')
                if sorted(b for _, b in tar_members(composed[ROOTFS])) != sorted(b for _, b in rootfs[target]):
                    raise ValueError(f'{target}: the layered root filesystem lost or changed a member')
                inner = Path(temp) / f'{target}.zip'
                with ZipFile(inner, 'x') as release:
                    for name, (data, mode) in sorted(expected[target].items()):
                        add_bytes(release, name, data, executable=mode == 0o755)
                verify(target, inner)


def sign(catalog, key):
    """An SSH signature of CATALOG by KEY (a public key whose private half is in ssh-agent),
    checked against the installer's allowed signers before it is used."""
    with tempfile.TemporaryDirectory(prefix='.fusion-sign-') as temp:
        target = Path(temp) / COMPONENTS['CATALOG']
        target.write_bytes(catalog)
        subprocess.run(['ssh-keygen', '-q', '-Y', 'sign', '-f', str(key), '-n', SIGNATURE['NAMESPACE'], str(target)],
                       check=True, stdin=subprocess.DEVNULL)
        armored = target.with_name(target.name + '.sig').read_text(encoding='ascii')
    SIGNATURE['verify'](catalog, armored, SIGNERS_FILE.read_text(encoding='utf-8'))
    return armored.encode('ascii')


def assemble(inputs, destination, version, verify, *, windows_only=False, portable=False, signing_key=None):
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
        + '- Apple Silicon Mac 打开 OpenWrt-Installer-macOS.command。\n')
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
        entry_points = ('运行后先选择：\n\n'
                        '1. 安装 OpenWrt 并保留 Android 数据（推荐）：Android 运行时在线缩小数据分区，'
                        '再把 OpenWrt 装进新分区；\n'
                        '2. 卸载 OpenWrt：删除它的分区，空间还给 Android，数据保留；\n'
                        '3. 升级 OpenWrt：经 SSH 把本包的新版本装到已安装 Fusion 的设备上，设置保留；\n'
                        '4. 回退：回到设备保留的上一版本；\n'
                        '5. 其他：TF 卡、重装、续装，以及会格式化 Android 数据的安装方式，进入命令行安装器。\n\n'
                        '1 和 2 由安装器后端执行，先显示计划，输入 yes 后才开始；记录和备份在 fusion-state 目录，'
                        '中断后用 --resume 记录号继续。也可以直接用 --install、--uninstall 运行。\n'
                        '3 和 4 连接 OpenWrt 的 SSH（默认 root@192.168.77.1，可用 --host 指定），先显示计划，'
                        '输入 yes 后才开始；也可以直接用 --update、--rollback 运行。\n'
                        '有多套 ADB 时可用 --adb 指定可执行文件。'
                        '需要为同一 Python 环境安装 lz4 和 paramiko：'
                        'python -m pip install --user lz4 paramiko。\n')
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
                    raise ValueError(f'Release description missing in {path}')
                if names & HOST_INSTALLER or any(n.startswith('launchers/') for n in names):
                    raise ValueError(f'Product still carries the host Python installer: {path}')
                if (names.intersection(NATIVE_FILES) or
                        any(n.startswith((*NATIVE_TREES, 'OpenWrt-Diff-Studio', 'tools/legacy/installer.exe'))
                            for n in names)):
                    raise ValueError(f'Portable release contains a native installer or Diff Studio: {path}')
            profile, release = API['payload_identity'](archive.read)
        source = release['source_commit']
        if (profile != target or release['source_dirty'] is not False
                or not release['private_version'].startswith(version + '-r')
                or not re.fullmatch(r'[0-9a-f]{40}', source)
                or (commit is not None and source != commit)):
            raise ValueError(f'Wrong profile, version or source revision in {path}')
        commit = source
        records[target] = {'kernel_release': release['kernel_release'],
                           'image_version': release['image_version'],
                           'release_sha256': API['digest'](path)}
    files = {target: inner_files(inputs[target]) for target in TARGETS}
    rootfs = {target: tar_members(files[target][ROOTFS][0]) for target in TARGETS}
    parts = layered_rootfs(rootfs)
    releases = {target: rewrite_records(files[target], b''.join(parts[target])) for target in TARGETS}
    components = {}
    for target in TARGETS:
        listed = []
        for name, (data, mode) in sorted(releases[target].items()):
            if name != ROOTFS:
                components[sha(data)] = data
                listed.append({'path': name, 'sha256': sha(data), 'mode': mode})
        for part in parts[target]:
            components[sha(part)] = part
        records[target].update(files=listed, rootfs={'sha256': sha(releases[target][ROOTFS][0]),
                                                     'bytes': len(releases[target][ROOTFS][0]),
                                                     'parts': [sha(part) for part in parts[target]]})
    rootfs_parts = {sha(part) for target in TARGETS for part in parts[target]}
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
            add_bytes(archive, 'fusion_components.py', COMPONENTS_FILE.read_bytes())
            add_bytes(archive, 'fusion_signature.py', SIGNATURE_FILE.read_bytes())
            add_bytes(archive, SIGNATURE['SIGNERS_FILE'], SIGNERS_FILE.read_bytes())
            add_bytes(archive, 'LICENSE-OpenWrt-Tools', (SHARED / 'LICENSE').read_bytes())
            add_bytes(archive, 'Start-Fusion.cmd', START_FUSION_CMD)
            add_bytes(archive, 'fusion_driver.py', DRIVER.read_bytes())
            for name in backend_files():
                add_bytes(archive, 'installer/' + name, (SHARED / name).read_bytes())
            # --update / --rollback: the SSH side, the index's version order, and the device updater it uploads
            add_bytes(archive, 'fusion_remote.py', REMOTE.read_bytes())
            add_bytes(archive, 'fusion_index.py', (SHARED / 'backend/fusion_index.py').read_bytes())
            # the signed catalog lists the updater's digests: the Go engine uploads only files that match
            updater = {}
            for name, source in updater_files().items():
                data = (ROOT / source).read_bytes()
                updater[name] = hashlib.sha256(data).hexdigest()
                add_bytes(archive, 'fusion-update/' + name, data,
                          executable=name in ('fusion-update', 'mu300-update', 'fusion_update.py'))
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
            catalog = COMPONENTS['check_catalog'](
                {'format': COMPONENTS['FORMAT'], 'version': version, 'source_commit': commit,
                 'installer_set': 'portable' if portable else 'windows' if windows_only else 'all',
                 'adb': adb, 'updater': updater,
                 'components': {key: {'bytes': len(data)} for key, data in sorted(components.items())},
                 'payloads': records})
            catalog_bytes = json.dumps(catalog, indent=2).encode() + b'\n'
            add_bytes(archive, COMPONENTS['CATALOG'], catalog_bytes)
            if signing_key is not None:
                add_bytes(archive, SIGNATURE['SIGNATURE_MEMBER'], sign(catalog_bytes, signing_key))
            for key, data in sorted(components.items()):
                member = ZipInfo(COMPONENTS['component'](key))
                member.create_system = 3
                member.external_attr = 0o100644 << 16
                # Root filesystem parts are deflate data already.
                archive.writestr(member, data, compress_type=ZIP_STORED if key in rootfs_parts else ZIP_DEFLATED)
        self_check(pending, releases, rootfs, verify)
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
    parser.add_argument('--sign', type=Path, metavar='PUBLIC_KEY',
                        help='Sign the catalog with this key through ssh-agent (docs/FUSION-SIGNING.zh-CN.md)')
    opts = parser.parse_args(argv)
    version = (ROOT / 'release-version').read_text(encoding='utf-8').strip()
    edition = '-portable' if opts.portable else '-windows' if opts.windows_only else ''
    output = opts.output or ROOT / 'release' / f'MU300-{version}-universal{edition}.zip'

    def verify(target, path):
        # One build-release.py verifies every profile's archive.
        checker = runpy.run_path(str(ROOT / 'tools/build-release.py'))['verify_archive']
        checker(path, windows_only=opts.windows_only, portable=opts.portable)

    try:
        print(assemble({t: getattr(opts, f'{t}_zip') for t in TARGETS}, output, version, verify,
                       windows_only=opts.windows_only, portable=opts.portable, signing_key=opts.sign))
    except (KeyError, ValueError, OSError, BadZipFile, subprocess.CalledProcessError) as error:
        parser.exit(1, f'Fusion bundle: {error}\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
