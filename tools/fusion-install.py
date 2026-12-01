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


def shipped(name, source, root=HERE):
    """A support file the bundle ROOT ships next to its entry; in the source tree, the installer backend's."""
    for path in (Path(root) / name, HERE.parent / 'installer/backend' / source):
        if path.is_file():
            return path
    raise ValueError(f'{name} is missing; extract the whole Fusion ZIP again')


def components():
    return runpy.run_path(str(shipped('fusion_components.py', 'fusion_components.py')))


def signatures():
    return runpy.run_path(str(shipped('fusion_signature.py', 'fusion_signature.py')))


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


def check_signature(root, read, allow_unsigned):
    """The catalog's exact bytes after its signature check, and who signed them (None: unsigned, allowed)."""
    sign = signatures()
    with read(components()['CATALOG'], 16 << 20) as stream:
        raw = stream.read()
    armored = None
    if (root / sign['SIGNATURE_MEMBER']).exists():
        with read(sign['SIGNATURE_MEMBER'], 64 << 10) as stream:
            armored = stream.read().decode('ascii', 'replace')
    signers = shipped(sign['SIGNERS_FILE'], sign['SIGNERS_FILE'], root).read_text(encoding='utf-8')
    return raw, sign['check_bundle'](raw, armored, signers, allow_unsigned)


def prepare(root, target, output, *, allow_unsigned=False):
    """Verify the bundle's signature and TARGET's components in the extracted bundle ROOT, then compose
    its installer at OUTPUT. Returns the output directory and the signer (None if unsigned and allowed)."""
    output = output.expanduser().absolute()
    if output.exists() or output.is_symlink():
        raise ValueError(f'Installer directory already exists: {output}')
    api = components()
    read = bundle_reader(root)
    raw, signer = check_signature(Path(root), read, allow_unsigned)
    catalog = api['check_catalog'](json.loads(raw))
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
    return output, signer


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


MENU = """\
1. Install OpenWrt and keep Android's data (recommended) / 安装 OpenWrt，保留 Android 数据（推荐）
2. Remove OpenWrt and give its space back to Android / 卸载 OpenWrt，空间还给 Android
3. Update an installed Fusion OpenWrt to this release (over SSH, settings kept) / 升级已安装的 Fusion OpenWrt（经 SSH，保留设置）
4. Roll back to the version the device kept / 回退到设备保留的上一版本
5. Other: TF card, reinstall, resume, formatting install / 其他：TF 卡、重装、续装、格式化安装
"""
MODES = {'1': 'install', '2': 'uninstall', '3': 'update', '4': 'rollback', '5': 'other'}


def driver():
    return runpy.run_path(str(shipped('fusion_driver.py', 'fusion_driver.py')))


def backend_mode(opts, mode, adb):
    """Install or remove OpenWrt through the installer backend, keeping Android's data."""
    api = driver()
    missing = api['missing_modules']()
    if missing:
        raise ValueError(f'this Python lacks {", ".join(missing)}; run: "{sys.executable}" -m pip install --user '
                         'paramiko lz4 / 缺少 Python 模块，请先运行上面的命令（设备未做改动）')
    state = (opts.state or HERE / 'fusion-state').expanduser().absolute()
    print(f'Records and backups / 记录和备份: {state}', flush=True)
    backend = api['start_backend'](api['backend_root'](HERE), HERE, state, adb)
    try:
        if mode == 'resume':
            return api['resume'](backend, opts.resume, serial=opts.serial or opts.address)
        return api['operate'](backend, HERE, 'part' if mode == 'install' else 'uninstall', serial=opts.serial,
                              address=opts.address, size_gib=opts.size, allow_unsigned=opts.allow_unsigned)
    except api['DriverError'] as error:
        raise ValueError(str(error)) from None
    finally:
        backend.close()


def remote():
    return runpy.run_path(str(shipped('fusion_remote.py', 'fusion_remote.py')))


def updater_files(api, root=HERE):
    """The device updater to upload: the bundle's fusion-update/ folder, or the repository's sources."""
    found = {}
    for name, source in api['UPDATER_FILES'].items():
        for path in (Path(root) / 'fusion-update' / name, HERE.parent / source):
            if path.is_file():
                found[name] = path
                break
        else:
            raise ValueError(f'fusion-update/{name} is missing; extract the whole Fusion ZIP again')
    return found


def signed_bundle(root=HERE):
    """What --update sends: this extracted bundle's catalog after its signature check (signed only)."""
    read = bundle_reader(Path(root))
    raw, signer = check_signature(Path(root), read, allow_unsigned=False)
    sign = signatures()
    with read(sign['SIGNATURE_MEMBER'], 64 << 10) as stream:
        armored = stream.read().decode('ascii')
    index = runpy.run_path(str(shipped('fusion_index.py', 'fusion_index.py', root)))
    return {'read': read, 'raw': raw, 'armored': armored, 'signer': signer,
            'catalog': components()['check_catalog'](json.loads(raw)),
            'signers': shipped(sign['SIGNERS_FILE'], sign['SIGNERS_FILE'], root).read_text(encoding='utf-8'),
            'version_key': index['version_key'], 'release_version': index['release_version']}


def remote_mode(opts, mode, ask=input, ask_password=None):
    """Update or roll back an installed Fusion device over SSH (no ADB, no Android change)."""
    if importlib.util.find_spec('paramiko') is None:
        raise ValueError(f'this Python lacks paramiko; run: "{sys.executable}" -m pip install --user paramiko'
                         ' / 缺少 paramiko，请先运行上面的命令（设备未做改动）')
    import getpass
    api = remote()
    ask_password = ask_password or getpass.getpass
    updater = updater_files(api)
    try:
        if mode == 'update':
            return api['update'](signed_bundle(), opts.host, ask, ask_password, updater,
                                 extensions=getattr(opts, 'extension', None) or ())
        return api['rollback'](opts.host, ask, ask_password, updater)
    except api['RemoteError'] as error:
        raise ValueError(str(error)) from None


def chosen_mode(opts, portable):
    if opts.install:
        return 'install'
    if opts.uninstall:
        return 'uninstall'
    if opts.resume:
        return 'resume'
    if opts.update:
        return 'update'
    if opts.rollback:
        return 'rollback'
    if not portable or opts.extract_only or not sys.stdin.isatty():
        return 'other'
    print(MENU, flush=True)
    return MODES.get(input('Choose / 选择 [1]: ').strip() or '1') or 'other'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--serial', help='ADB device serial, required when several devices are attached')
    parser.add_argument('--adb', help='Path to an installed ADB executable (or adb on PATH)')
    parser.add_argument('--output', type=Path, help='Where to prepare the selected installer')
    parser.add_argument('--extract-only', action='store_true', help='Prepare without opening the installer')
    parser.add_argument('--allow-unsigned', action='store_true',
                        help='Accept a bundle without a signature (only one you built yourself)')
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--install', action='store_true',
                       help="Install OpenWrt into a new partition and keep Android's data (installer backend)")
    modes.add_argument('--uninstall', action='store_true',
                       help="Remove OpenWrt and give its space back to Android, keeping Android's data")
    modes.add_argument('--resume', metavar='ID', help='Continue an unfinished --install or --uninstall')
    modes.add_argument('--update', action='store_true',
                       help='Update an installed Fusion OpenWrt to this signed release over SSH, keeping settings')
    modes.add_argument('--rollback', action='store_true',
                       help='Go back to the previous version the device kept after an update (over SSH)')
    parser.add_argument('--host', default='192.168.77.1', help='OpenWrt address for --update/--rollback')
    parser.add_argument('--extension', action='append', default=[], type=Path, metavar='FILE',
                        help='--update: an extension package for the new system (repeatable); the installed '
                             'extensions otherwise come from the device or the extension catalog')
    parser.add_argument('--address', help='Wireless ADB address (host[:port]) for --install/--uninstall')
    parser.add_argument('--size', type=float, default=4, help='OpenWrt partition size in GiB for --install')
    parser.add_argument('--state', type=Path, help='Folder for the records and backups of --install/--uninstall')
    opts = parser.parse_args(argv)
    try:
        catalog = json.loads((HERE / 'fusion-bundle.json').read_text(encoding='utf-8'))
        portable = catalog.get('installer_set') == 'portable'
        mode = chosen_mode(opts, portable)
        if opts.extension and mode != 'update':
            raise ValueError('--extension gives packages to --update; a new installation imports them in the '
                             'command-line installer / --extension 只用于 --update')
        if mode in ('update', 'rollback'):
            if opts.extract_only:
                raise ValueError('--extract-only prepares the command-line installer only')
            return remote_mode(opts, mode)
        adb = adb_program(opts.adb, portable=portable)
        if mode != 'other':
            if opts.extract_only:
                raise ValueError('--extract-only prepares the command-line installer only')
            return backend_mode(opts, mode, adb)
        compatible = runpy.run_path(str(HERE / 'fusion_model_compat.py'))['mu300_android']
        serial, properties = connected_android(adb, opts.serial)
        target = variant(properties, compatible)
        output, signer = prepare(HERE, target, opts.output or HERE / f'Fusion-{target}-installer',
                                 allow_unsigned=opts.allow_unsigned)
        if signer is None:
            print('WARNING: unsigned bundle, its origin is not verified / 警告：未签名的通用包，来源未经验证', flush=True)
        else:
            print(f'Signed by {signer} / 签名者：{signer}', flush=True)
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
