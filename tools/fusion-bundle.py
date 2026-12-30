#!/usr/bin/env python3
"""Combine verified model releases and the host programs into the downloadable Fusion ZIPs (bundle format 2).

Every file of the three installers is stored once under components/<sha256>
(installer/backend/fusion_components.py describes the format). Each root filesystem
archive becomes one gzip stream whose deflate parts are shared: the tar members
that are byte-identical in every image, those shared by the platform's products,
the product's own, and the tar end (tools/rootfs-archive.py makes identical files
identical members). The two records that hold the archive's hash
(payload/payload.sha256 and desktop/manifest.json) are updated to the new archive,
and every product is recomposed from the written bundle and verified again.

A release is four bundles of the same firmware (G4, the user's choice of 2026-12-06): one for each computer,
with its Go installers and pinned ADB from a host set of this checkout's installer/engine
(tools/fusion-host-set.py) at the top level, and the device update, with no host program, which the release
index names because a device's online update downloads it whole:

    MU300-<version>-windows-x64.zip    MU300-<version>-macos-arm64.zip    MU300-<version>-linux-x64.zip
    MU300-<version>-device-update.zip

Each catalog says which one it is (installer_set: windows, macos, linux or device; the release index copies it,
and the devices' updaters require the field) and lists the host files with their SHA-256 (host); each is signed
on its own. The model releases carry no host program. The conformance harness writes its reference bundle with
the same core (write_bundle) and the Python entry the reference runs (installer/conformance/make_bundle.py).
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
import stat
import struct
import subprocess
import tarfile
import tempfile
import zlib
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED, ZIP_STORED, BadZipFile

ROOT = Path(__file__).resolve().parents[1]
SHARED = ROOT / 'installer'
# the model releases a bundle holds: profile -> the inner installer's folder name (tools/fusion-install.py's
# until G5 retired the Python host installer; the Go engine's profiles are internal/profile)
PROFILES = {'mu300': 'mu300-family', 'u30pro': 'u30pro', 'f50pro': 'f50pro'}
COMPONENTS_FILE = SHARED / 'backend/fusion_components.py'
COMPONENTS = runpy.run_path(str(COMPONENTS_FILE))
SIGNATURE_FILE = SHARED / 'backend/fusion_signature.py'
SIGNATURE = runpy.run_path(str(SIGNATURE_FILE))
SIGNERS_FILE = SHARED / 'backend' / SIGNATURE['SIGNERS_FILE']
# the allowed signers the Go programs embed (a copy of SIGNERS_FILE, internal/sig TestSignersAreTheRepositorys);
# a release ships it so that tools/fusion-sign.py can tell whether its own installer accepts a signature
ENGINE_SIGNERS = SHARED / 'engine/internal/sig' / SIGNATURE['SIGNERS_FILE']
HOST = runpy.run_path(str(ROOT / 'tools/fusion-host-set.py'))
# The device updater an update over SSH uploads, in upload order: its name in the bundle's fusion-update/
# folder -> its source in this repository. The Go engine uploads them in this order (internal/update
# UpdaterFiles); the table was tools/fusion_remote.py's until G5 retired the Python host installer.
UPDATER_FILES = {
    'fusion-update': 'rootfs/overlay/opt/mu300/bin/fusion-update',
    'mu300-update': 'rootfs/overlay/opt/mu300/bin/mu300-update',
    'fusion_update.py': 'rootfs/overlay/opt/mu300/lib/fusion-update/fusion_update.py',
    'fusion_signature.py': 'installer/backend/fusion_signature.py',
    'fusion_index.py': 'installer/backend/fusion_index.py',
    'fusion_components.py': 'installer/backend/fusion_components.py',
    'fusion_extensions.py': 'installer/backend/fusion_extensions.py',
    'extension.py': 'installer/backend/extension.py',
    'fusion-signers': 'installer/backend/fusion-signers',
}


def updater_files():
    """The device updater an update over SSH uploads (name in fusion-update/ -> repository source)."""
    return dict(UPDATER_FILES)


# digest and payload_identity were tools/fusion-install.py's until G5 retired the Python host installer
def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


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


ROOTFS = COMPONENTS['ROOTFS']
PLATFORM_OF = {'mu300': 'ums9620', 'u30pro': 'ums9632', 'f50pro': 'ums9632'}
GZIP_HEADER = bytes.fromhex('1f8b08000000000000ff')  # deflate, no name, no time, unknown OS
TAR_END = bytes(1024)
TARGETS = tuple(PROFILES)
# a product carries its release description and no host program: the bundles have them (G4)
RELEASE_ENTRIES = {'desktop/release.json'}
HOST_FILES = ('OpenWrt-Installer.exe', 'OpenWrt-Installer-macOS.command', *sorted(HOST['host_names']()))
HOST_TREES = ('OpenWrt-Installer.app/', 'tools/backend/', 'tools/macos/', 'tools/linux/', 'OpenWrt-Diff-Studio',
              'tools/legacy/installer.exe')
UPDATER_EXECUTABLE = ('fusion-update', 'mu300-update', 'fusion_update.py')
SYSTEMS = tuple(HOST['SYSTEM_FILES'])
# the four bundles of a release and their names
EDITIONS = {'windows': 'windows-x64', 'macos': 'macos-arm64', 'linux': 'linux-x64', 'device': 'device-update'}
# how each computer opens the installer, in Chinese and English
OPEN = {
    'windows': ('双击 Fusion-Installer.exe（图形界面）；命令行用 fusion-install.exe。',
                'Open Fusion-Installer.exe (graphical); fusion-install.exe on the command line.'),
    'macos': ('打开 Fusion-Installer；命令行用 fusion-install。只支持 Apple 芯片的 Mac。程序没有经过 Apple 公证，第一次打开会被拦下：'
              '到“系统设置 → 隐私与安全性”点“仍要打开”（macOS 14 及以前也可以在访达里按住 Control 点按它，选“打开”）；'
              '或者在终端里对解压目录运行 xattr -dr com.apple.quarantine 目录。',
              'Open Fusion-Installer; fusion-install on the command line. Only Macs with Apple silicon are supported. '
              'The programs are not notarized by Apple, so the first start is blocked: allow it in System Settings, '
              'Privacy & Security, Open Anyway (up to macOS 14, Control-click and Open also works), or run '
              'xattr -dr com.apple.quarantine on the extracted folder.'),
    'linux': ('运行 Fusion-Installer（图形界面，需要 X11 或 Wayland）；命令行用 fusion-install。当前用户要能访问 USB 设备'
              '（Android 的 udev 规则，或用 sudo 运行）；WSL 里只能用无线 ADB。',
              'Run Fusion-Installer (graphical, needs X11 or Wayland); fusion-install on the command line. Your user '
              'needs access to the USB device (Android udev rules, or sudo); under WSL only wireless ADB works.'),
}
COMPUTER = {'windows': ('Windows x64', 'Windows x64'), 'macos': ('macOS（Apple 芯片）', 'macOS (Apple silicon)'),
            'linux': ('Linux x86_64', 'Linux x86_64')}
GUIDE = """# MU300 Fusion 安装包（{computer_zh}）

本包给 {computer_zh} 电脑用；其他电脑请下载对应的安装包，设备在线升级用的是 device-update 包。

先完整解压本 ZIP。用数据线连接设备，在设备上允许 USB 调试；也可以用无线 ADB。然后{open_zh}

安装器自带 ADB（tools/），不需要另装 Python 或 platform-tools。它先读取设备型号，核对本包的签名和组件，
再为这个机型准备安装文件。写入、备份和分区之前都会先显示计划，确认后才开始。记录和备份放在 fusion-state 目录，
中断后从“续装”继续。

已经装好 Fusion 的设备，用“升级”经 SSH（默认 root@192.168.77.1）升到本包的版本，设置保留；“回退”回到设备保留的
上一版本。命令行的全部选项见 fusion-install --help。

已有独立 OpenWrt 分区时，在“其他方式”里选“重装”，核对目标分区和容量后再确认。重装会替换该分区的 OpenWrt 和设置，
开始前请导出需要保留的配置和插件数据。

## English

This package is for {computer_en} computers; others have packages of their own, and a device's online update
uses the device-update package.

Extract the whole ZIP first. Connect the device by USB and allow USB debugging on it, or use wireless ADB.
{open_en}

The installer brings its own ADB (tools/); Python and platform-tools are not needed. It reads the device model,
checks this package's signature and components and prepares the files for that model. It shows the plan before
anything is written, backed up or repartitioned, and starts only after you confirm. Records and backups are kept
in the fusion-state folder; after an interruption, continue with Resume.

On a device that already runs Fusion, Update moves it to this package's release over SSH (root@192.168.77.1 by
default) and keeps the settings; Roll back returns to the release the device kept. fusion-install --help lists
every command-line option.
"""
DEVICE_GUIDE = """# MU300 Fusion 设备升级包

本包没有电脑端安装器：它给已经装好 Fusion 的设备在线升级用（设备网页“系统更新”或设备上的 fusion-update），
也可以在同一页面上传。在电脑上安装、卸载或经 SSH 升级，请下载对应系统的安装包（windows-x64、macos-arm64、linux-x64）。

## English

This package has no installer for a computer: a device that runs Fusion updates from it online (the device page
System Update, or fusion-update on the device), or from an upload on the same page. To install, remove or update
over SSH from a computer, download the package for that computer (windows-x64, macos-arm64, linux-x64).
"""


def guide(edition):
    """START-HERE.md of EDITION."""
    if edition == 'device':
        return DEVICE_GUIDE
    (computer_zh, computer_en), (open_zh, open_en) = COMPUTER[edition], OPEN[edition]
    return GUIDE.format(computer_zh=computer_zh, computer_en=computer_en, open_zh=open_zh, open_en=open_en)


def add_bytes(archive, name, data, executable=False):
    member = ZipInfo(name)
    member.create_system = 3
    member.external_attr = (0o100755 if executable else 0o100644) << 16
    archive.writestr(member, data, compress_type=ZIP_DEFLATED)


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



def check_product(path, names):
    """A model release carries its release description and no host program."""
    if not RELEASE_ENTRIES.issubset(names):
        raise ValueError(f'Release description missing in {path}')
    if names.intersection(HOST_FILES) or any(n.startswith(HOST_TREES) for n in names):
        raise ValueError(f'The release {path} carries a host program; the bundles have them')


def prepare(inputs, version, verify):
    """The verified model releases INPUTS, layered once for every bundle written from them (write)."""
    if set(inputs) != set(TARGETS):
        raise ValueError('All three model profiles are required for a universal bundle')
    if not re.fullmatch(r'fusion-[A-Za-z0-9.-]+', version):
        raise ValueError('Invalid Fusion version')
    records = {}
    commit = None
    for target in TARGETS:
        path = inputs[target]
        verify(target, path)
        with ZipFile(path) as archive:
            check_product(path, set(archive.namelist()))
            profile, release = payload_identity(archive.read)
        source = release['source_commit']
        if (profile != target or release['source_dirty'] is not False
                or not release['private_version'].startswith(version + '-r')
                or not re.fullmatch(r'[0-9a-f]{40}', source)
                or (commit is not None and source != commit)):
            raise ValueError(f'Wrong profile, version or source revision in {path}')
        commit = source
        records[target] = {'kernel_release': release['kernel_release'],
                           'image_version': release['image_version'],
                           'release_sha256': digest(path)}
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
    return {'version': version, 'commit': commit, 'records': records, 'releases': releases, 'rootfs': rootfs,
            'components': components, 'rootfs_parts': {sha(part) for target in TARGETS for part in parts[target]}}


def write(prepared, destination, verify, *, top, catalog_extra, signing_key=None):
    """Writes DESTINATION (and its .sha256) from PREPARED: the files TOP ([(name, bytes, executable)]) first, the
    device updater, the catalog (CATALOG_EXTRA after the identity) and its signature, then the components; every
    product is composed from the written bundle and checked."""
    components = prepared['components']
    destination = Path(destination).absolute()
    checksum = destination.with_name(destination.name + '.sha256')
    if destination.exists() or destination.is_symlink() or checksum.exists() or checksum.is_symlink():
        raise ValueError('An existing release will not be overwritten')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.fusion-build-', dir=destination.parent) as temp:
        pending = Path(temp) / 'bundle.zip'
        with ZipFile(pending, 'x') as archive:
            for name, data, executable in top:
                add_bytes(archive, name, data, executable=executable)
            # --update / --rollback: the device updater an update uploads; the signed catalog lists its digests,
            # and the engine uploads only files that match
            updater = {}
            for name, source in updater_files().items():
                data = (ROOT / source).read_bytes()
                updater[name] = hashlib.sha256(data).hexdigest()
                add_bytes(archive, 'fusion-update/' + name, data, executable=name in UPDATER_EXECUTABLE)
            catalog = COMPONENTS['check_catalog'](
                {'format': COMPONENTS['FORMAT'], 'version': prepared['version'], 'source_commit': prepared['commit'],
                 **catalog_extra, 'updater': updater,
                 'components': {key: {'bytes': len(data)} for key, data in sorted(components.items())},
                 'payloads': prepared['records']})
            catalog_bytes = json.dumps(catalog, indent=2).encode() + b'\n'
            add_bytes(archive, COMPONENTS['CATALOG'], catalog_bytes)
            if signing_key is not None:
                add_bytes(archive, SIGNATURE['SIGNATURE_MEMBER'], sign(catalog_bytes, signing_key))
            for key, data in sorted(components.items()):
                member = ZipInfo(COMPONENTS['component'](key))
                member.create_system = 3
                member.external_attr = 0o100644 << 16
                # Root filesystem parts are deflate data already.
                archive.writestr(member, data, compress_type=ZIP_STORED if key in prepared['rootfs_parts'] else ZIP_DEFLATED)
        self_check(pending, prepared['releases'], prepared['rootfs'], verify)
        pending_hash = digest(pending)
        # Hard-link from the same filesystem so a concurrent release cannot be overwritten.
        os.link(pending, destination)
        try:
            with checksum.open('x', encoding='ascii') as stream:
                stream.write(f'{pending_hash}  {destination.name}\n')
        except OSError:
            destination.unlink()
            raise
    return destination


def write_bundle(inputs, destination, version, verify, *, top, catalog_extra, signing_key=None):
    """One bundle of the model releases INPUTS (prepare, then write)."""
    return write(prepare(inputs, version, verify), destination, verify, top=top, catalog_extra=catalog_extra,
                 signing_key=signing_key)


def edition_top(edition, host=None, record=None):
    """The top-level files and catalog fields of EDITION: the guide, the installer's licence, the allowed signers
    the programs embed, and a computer's host files from the checked host set HOST (RECORD) under its bundle names."""
    top = [('START-HERE.md', guide(edition).encode(), False),
           ('LICENSE-OpenWrt-Tools', (SHARED / 'LICENSE').read_bytes(), False),
           (SIGNATURE['SIGNERS_FILE'], ENGINE_SIGNERS.read_bytes(), False)]
    if edition == 'device':
        return top, {'installer_set': 'device'}
    mapping = HOST['SYSTEM_FILES'][edition]
    top += [(name, (Path(host) / source).read_bytes(), source in HOST['EXECUTABLE']) for name, source in mapping.items()]
    return top, {'installer_set': edition,
                 'host': {name: record['files'][source] for name, source in mapping.items()}}


def names(version, editions=tuple(EDITIONS)):
    """{edition: file name} of a release's bundles."""
    return {edition: f'MU300-{version}-{EDITIONS[edition]}.zip' for edition in editions}


def assemble(inputs, directory, version, verify, *, host=None, editions=tuple(EDITIONS), signing_key=None,
             identity=None):
    """The release bundles EDITIONS of the model releases INPUTS in DIRECTORY, each with its .sha256: the computers'
    with the host set HOST, checked against this checkout's installer/engine tree and platform-tools pins
    (IDENTITY: (tree, pins) instead), and the device update. Returns {edition: path}."""
    unknown = set(editions) - set(EDITIONS)
    if unknown or not editions or len(set(editions)) != len(editions):
        raise ValueError('Choose the bundles among ' + ', '.join(EDITIONS))
    record = None
    if set(editions) & set(SYSTEMS):
        if host is None:
            raise ValueError('The bundles for a computer need a host set (--host-set)')
        tree, pins = identity or (HOST['engine_identity']()[0], HOST['pins']())
        record = HOST['check'](host, tree, pins)
    targets = {edition: Path(directory).absolute() / name for edition, name in names(version, editions).items()}
    for path in targets.values():
        if path.exists() or path.is_symlink() or path.with_name(path.name + '.sha256').exists():
            raise ValueError(f'An existing release will not be overwritten: {path}')
    prepared = prepare(inputs, version, verify)
    out = {}
    for edition, path in targets.items():
        top, extra = edition_top(edition, host, record)
        out[edition] = write(prepared, path, verify, top=top, catalog_extra=extra, signing_key=signing_key)
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    for target in TARGETS:
        parser.add_argument(f'--{target}-zip', type=Path, required=True)
    parser.add_argument('--host-set', type=Path,
                        help='the host programs of this checkout (tools/fusion-host-set.py build); needed for the '
                             'computers\' bundles')
    parser.add_argument('--bundles', default=','.join(EDITIONS),
                        help='which bundles to write (default: all of ' + ', '.join(EDITIONS) + ')')
    parser.add_argument('--output-dir', type=Path, default=ROOT / 'release')
    parser.add_argument('--sign', type=Path, metavar='PUBLIC_KEY',
                        help='Sign each catalog with this key through ssh-agent (docs/FUSION-SIGNING.zh-CN.md)')
    opts = parser.parse_args(argv)
    version = (ROOT / 'release-version').read_text(encoding='utf-8').strip()

    def verify(target, path):
        # One build-release.py verifies every profile's archive.
        runpy.run_path(str(ROOT / 'tools/build-release.py'))['verify_archive'](path)

    try:
        written = assemble({t: getattr(opts, f'{t}_zip') for t in TARGETS}, opts.output_dir, version, verify,
                           host=opts.host_set, editions=tuple(e for e in opts.bundles.split(',') if e),
                           signing_key=opts.sign)
        for path in written.values():
            print(path)
    except (KeyError, ValueError, OSError, BadZipFile, subprocess.CalledProcessError) as error:
        parser.exit(1, f'Fusion bundle: {error}\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
