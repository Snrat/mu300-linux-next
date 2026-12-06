#!/usr/bin/env python3
"""A synthetic Fusion bundle for the conformance harness.

The three model releases are assembled the way the release build does it (the Magisk stage of
tools/build-openwrt-tf-magisk.sh and platforms/ums9632/tools/u30pro-package.py, desktop/package.py as
it was before G6f (r2_package.py: the Python reference needs the host installer it shipped),
tools/tf-payload-manifest.py), then joined by tools/fusion-bundle.py's core into the portable edition the
Python reference runs from (reference_bundle; a release bundle carries the Go host programs instead). Every
script, installer and check is the repository's own; only the large build products are small
synthetic stand-ins: the root filesystem (the files the payload checks require), the kernel and
ramdisk of boot-components.bin (built by the boot codec) and the ARM64 binaries (busybox, the
maintenance tools: ELF headers). The same repository revision always gives the same bundle.

    python3 installer/conformance/make_bundle.py OUTPUT_DIR

writes OUTPUT_DIR/Fusion-conformance.zip and its extracted tree OUTPUT_DIR/bundle. The bundle is
unsigned; the scenarios run with --allow-unsigned (allow_unsigned in protocol 1).
"""
import argparse
import gzip
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import runpy
import shutil
import struct
import sys
import tarfile
import tempfile
import zipfile

TOP = Path(__file__).resolve().parents[2]
PRO = TOP / 'platforms/ums9632'
CODEC = runpy.run_path(str(TOP / 'installer/runtime/boot-codec/boot.py'))
# the retired host installer's files, at their recorded bytes (frozen.py): src() of a repository path
FROZEN = runpy.run_path(str(Path(__file__).resolve().parent / 'frozen.py'))
src = FROZEN['src']
REPAIR_FILES = runpy.run_path(str(TOP / 'desktop/prepare-tools.py'))['FILES']
VERSION = 'fusion-0.0.0'
COMMIT = '0123456789abcdef0123456789abcdef01234567'
EPOCH = 1796169600  # 2026-12-02 00:00 UTC, every timestamp of the bundle
STAMP = 'r20261202.000000-g01234567-sconform'
KERNELS = {'mu300': '6.18.54', 'u30pro': '6.18.54-u30pro-p1', 'f50pro': '6.18.54-u30pro-p1'}
ANDROID_MODELS = {'u30pro': ['MU5358', 'MU5358D', 'MU5358E'], 'f50pro': ['MU3356']}
SCRIPTS = ('android-install.sh', 'android-bootchain.sh', 'mu300-vendor-from-device.sh', 'tf-storage.sh',
           'tf-stage.sh', 'tf-install-worker.sh')


# The portable edition before G4, which the Python reference ran from: the bundle's Python entry, its
# installer backend and the guide that went with them. tools/fusion-bundle.py wrote it until G4; a release
# bundle now carries the Go host programs (tools/fusion-host-set.py) instead. G5 retired that installer:
# its files come from frozen-r2/ (frozen.py), so the bundle is the one the baselines were recorded with.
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
REFERENCE_GUIDE = """# MU300 Fusion 通用安装包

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
REFERENCE_HOST = ('安装 Python 3.11 或更新版本及 Android platform-tools。\n'
                  '- Windows 运行 Start-Fusion.cmd。\n'
                  '- macOS 和 Linux 运行 python3 Fusion-Install.py。\n')
REFERENCE_ENTRY = ('运行后先选择：\n\n'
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


def backend_files():
    """installer/ files that Fusion-Install.py --install/--uninstall run from source: the backend
    package and its entry, the online F2FS resize helper, the MU300 storage library, and the boot
    codec the backend loads through installer/resources.py."""
    names = ['backend_entry.py', 'resources.py', 'device/f2fs-online-arm64', 'device/build.json',
             'device/f2fs-online.c', 'runtime/storage-mu300.sh']
    for top in ('backend', 'runtime/boot-codec'):
        names += [top + '/' + name for name in FROZEN['listing']('installer/' + top)]
    return names


def reference_top(bundler):
    """The portable edition's top-level files, in the order the bundle held them; the allowed signers are the
    file BUNDLER (tools/fusion-bundle.py, loaded) checks a signature against."""
    signers = bundler['write_bundle'].__globals__['SIGNERS_FILE']  # the module's own, as sign() reads it
    guide = REFERENCE_GUIDE.format(host_instructions=REFERENCE_HOST, entry_points=REFERENCE_ENTRY)
    top = [('START-HERE.md', guide.encode()),
           ('Fusion-Install.py', src('tools/fusion-install.py').read_bytes()),
           ('fusion_model_compat.py', src('installer/backend/model_compat.py').read_bytes()),
           ('fusion_components.py', src('installer/backend/fusion_components.py').read_bytes()),
           ('fusion_signature.py', src('installer/backend/fusion_signature.py').read_bytes()),
           (bundler['SIGNATURE']['SIGNERS_FILE'], signers.read_bytes()),
           ('LICENSE-OpenWrt-Tools', src('installer/LICENSE').read_bytes()),
           ('Start-Fusion.cmd', START_FUSION_CMD),
           ('fusion_driver.py', src('tools/fusion_driver.py').read_bytes())]
    top += [('installer/' + name, src('installer/' + name).read_bytes()) for name in backend_files()]
    # --update / --rollback: the SSH side and the index's version order
    top += [('fusion_remote.py', src('tools/fusion_remote.py').read_bytes()),
            ('fusion_index.py', src('installer/backend/fusion_index.py').read_bytes())]
    return [(name, data, False) for name, data in top]


def reference_bundle(inputs, destination, version, verify=lambda target, path: None, signing_key=None, bundler=None):
    """A bundle of the model releases INPUTS in the portable edition, with tools/fusion-bundle.py's core
    (BUNDLER: that module, already loaded)."""
    bundler = bundler or runpy.run_path(str(TOP / 'tools/fusion-bundle.py'))
    return bundler['write_bundle'](inputs, destination, version, verify, top=reference_top(bundler),
                                   catalog_extra={'installer_set': 'portable', 'adb': {}}, signing_key=signing_key)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def elf_arm64(tag):
    """An ELF header that the packaging checks accept as ARM64, then TAG, so every tool differs."""
    header = bytearray(64)
    header[:7] = b'\x7fELF\x02\x01\x01'
    struct.pack_into('<HH', header, 16, 2, 183)  # ET_EXEC, EM_AARCH64
    return bytes(header) + b'conformance stand-in: ' + tag.encode() + b'\n'


# The payload's busybox, which the installers run on the device ("$BB"), stands in as a script for the host's
# busybox in the fake device's sandbox; "$BB nsenter -t 1 -m CMD" (init's mount namespace on Android) runs
# CMD. The root filesystem's own bin/busybox stays an ARM64 stand-in: only the installed system runs it.
BUSYBOX = chr(10).join([
    '#!/bin/sh',
    '# conformance stand-in for busybox',
    '# "--install -s DIR" (each run.sh puts DIR first in PATH): the fake device tools, Android-like',
    '# (blockdev on partition files, getprop, df, ...) take the place of the busybox applets of the same name',
    'if [ "$1" = --install ]; then',
    '    "$(command -v busybox)" "$@" || exit',
    '    for tool in "${FUSION_FAKEADB_STATE:?}"/tools/*; do',
    '        case "${tool##*/}" in fakeadb-tool) ;; *) ln -sf "$tool" "$3/${tool##*/}" ;; esac',
    '    done',
    '    exit 0',
    'fi',
    'if [ "$1" = nsenter ]; then',
    '    shift',
    '    while [ $# -gt 0 ]; do case "$1" in -t|--target) shift 2;; -*) shift;; *) break;; esac; done',
    '    exec "$@"',
    'fi',
    '# by its absolute path: "busybox --install" links to argv[0] (the sandbox has no /proc/self/exe)',
    'exec "$(command -v busybox)" "$@"',
    ''])


def release(profile):
    data = {'format': 1, 'private_version': f'{VERSION}-{STAMP}', 'image_version': f'{profile}-{VERSION}-{STAMP}',
            'package_name': f'{profile}-openwrt-25.12.6-{VERSION}-{STAMP}-k6.18.54', 'profile': profile,
            'openwrt': '25.12.6', 'kernel_release': KERNELS[profile], 'source_commit': COMMIT,
            'source_fingerprint': '0' * 64, 'source_dirty': False, 'build_epoch': EPOCH,
            'build_time_utc': '2026-12-02T00:00:00+00:00'}
    if profile in ANDROID_MODELS:
        data.update(android_models=ANDROID_MODELS[profile], distribution='portable-installer',
                    storage_layout='mu300root-container', hardware_reference='0' * 40)
    return data


def rootfs(profile):
    """A gzip tar holding what tools/tf-payload-manifest.py and the installers require of a root."""
    meta = release(profile)
    files = {
        'bin/busybox': (elf_arm64('busybox'), 0o755),
        'sbin/procd': (elf_arm64('procd'), 0o755),
        'etc/uci-defaults/90-mu300': (b'#!/bin/sh\nexit 0\n', 0o755),
        'etc/init.d/mu300-vendor': (b'#!/bin/sh /etc/rc.common\nSTART=10\n', 0o755),
        'etc/openwrt_release': b"DISTRIB_ID='OpenWrt'\nDISTRIB_RELEASE='25.12.6'\n",
        # what an extension package must match (payload_target): the release above and this architecture
        'etc/apk/arch': b'aarch64_generic\n',
        'etc/mu300/image-version': (meta['image_version'] + '\n').encode(),
        'etc/mu300/release.json': (json.dumps(meta, indent=2) + '\n').encode(),
        'etc/mu300/conformance': (profile + '\n').encode(),
    }
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode='w', format=tarfile.GNU_FORMAT) as archive:
        directories = sorted({str(PurePosixPath(name).parents[i]) for name in files
                              for i in range(len(PurePosixPath(name).parents) - 1)})
        for name in directories:
            info = tarfile.TarInfo(name)
            info.type, info.mode, info.mtime = tarfile.DIRTYPE, 0o755, EPOCH
            archive.addfile(info)
        for name, value in sorted(files.items()):
            data, mode = value if isinstance(value, tuple) else (value, 0o644)
            info = tarfile.TarInfo(name)
            info.size, info.mode, info.mtime = len(data), mode, EPOCH
            archive.addfile(info, io.BytesIO(data))
        link = tarfile.TarInfo('sbin/init')
        link.type, link.linkname, link.mtime, link.mode = tarfile.SYMTYPE, 'procd', EPOCH, 0o777
        archive.addfile(link)
    packed = io.BytesIO()
    with gzip.GzipFile(fileobj=packed, mode='wb', mtime=0) as stream:
        stream.write(raw.getvalue())
    return packed.getvalue()


def boot_components(profile):
    kernel = b'ARM64 Image stand-in for ' + profile.encode() + b'\n' + bytes(4096)
    # the lines of boot/init that a removal's maintenance boot hooks (uninstall_boot.build): its boot-log
    # writer, and the root selection it stops before
    init = (b'#!/bin/sh\n'
            b'persist() {\n    [ -w /persist ] && echo "$*" >> /persist/boot.log\n}\n'
            b'echo conformance\n'
            b'ROOT_OFFSET=27762098176\n'
            b'exec switch_root /newroot /sbin/init\n')
    ramdisk = CODEC['overlay']({'init': (init, 0o100755)})
    return CODEC['generic_payload'](kernel, ramdisk)


def magisk_stage(stage, profile):
    """The Magisk-format stage that desktop/package.py turns into a desktop installer."""
    stage.mkdir(parents=True)
    shutil.copyfile(TOP / 'tools/android-linux-switch.sh', stage / 'switch.sh')
    for name in SCRIPTS:
        shutil.copyfile(TOP / 'tools' / name, stage / name)
    shutil.copyfile(TOP / 'tools/android-bootchain.sh', stage / 'bootchain.sh')
    meta = release(profile)
    (stage / 'module.prop').write_text(
        f'id=mu300_linux_tf_deploy\nname=MU300 OpenWrt (desktop installer)\nversion={meta["image_version"]}\n'
        f'versionCode={EPOCH}\nauthor=mu300-linux\ndescription=conformance bundle\n', newline='\n')
    (stage / 'customize.sh').write_text(
        '#!/system/bin/sh\nabort "Open this Fusion ZIP in OpenWrt Installer; choose TF for a card install."\n',
        newline='\n')
    (stage / 'busybox').write_bytes(BUSYBOX.encode())
    (stage / 'mu300-openwrt.tar.gz').write_bytes(rootfs(profile))
    (stage / 'boot-components.bin').write_bytes(boot_components(profile))
    if profile == 'mu300':
        evidence = stage / 'kernel-evidence'
        evidence.mkdir()
        for name in ('kernel.config', 'modules.in-tree', 'kernel.sha256', 'modules.sha256'):
            (evidence / name).write_text(f'conformance {name}\n', newline='\n')
    else:
        shutil.copyfile(PRO / 'devices/u30pro/modem-map.tsv', stage / 'u30pro-map.tsv')
    runpy.run_path(str(TOP / 'tools/tf-payload-manifest.py'))['manifest'](stage)
    for path in stage.iterdir():
        if path.suffix == '.sh' or path.name == 'busybox':
            path.chmod(0o755)


def repair_root(root):
    for name in REPAIR_FILES:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(elf_arm64(name))


def model_release(work, profile, repair):
    """One model's release ZIP, assembled as the release build does."""
    stage = work / profile
    magisk_stage(stage, profile)
    previous = os.environ.get('OPENWRT_GUI_OPTIONAL')
    os.environ['OPENWRT_GUI_OPTIONAL'] = '1'  # the portable edition: no native installer attached
    try:
        # the packager before G6f: the Python reference runs from the host installer it ships (D57)
        runpy.run_path(str(Path(__file__).resolve().parent / 'r2_package.py'))['assemble'](
            stage, repair, KERNELS[profile], platform=None if profile == 'mu300' else 'u30pro')
    finally:
        if previous is None:
            os.environ.pop('OPENWRT_GUI_OPTIONAL')
        else:
            os.environ['OPENWRT_GUI_OPTIONAL'] = previous
    (stage / 'desktop/release.json').write_text(json.dumps(release(profile), indent=2) + '\n', newline='\n')
    manifest_path = stage / 'desktop/manifest.json'
    manifest = json.loads(manifest_path.read_text())
    if profile != 'mu300':
        manifest.update(product=profile, android_models=ANDROID_MODELS[profile])
    for path in stage.rglob('*'):
        name = path.relative_to(stage).as_posix()
        if path.is_file() and path != manifest_path and name not in manifest['magisk']:
            manifest['desktop'][name] = sha(path.read_bytes())
    manifest_path.write_text(json.dumps(manifest, indent=2) + '\n', newline='\n')
    added = str(TOP / 'installer') not in sys.path
    FROZEN['backend']()
    try:
        from backend.package import inspect_package
        inspect_package(stage)
    finally:
        if added:
            sys.path.remove(str(TOP / 'installer'))
    output = work / f'{profile}.zip'
    with zipfile.ZipFile(output, 'x', zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(stage.rglob('*')):
            if path.is_file():
                info = zipfile.ZipInfo(path.relative_to(stage).as_posix(), date_time=(2026, 12, 2, 0, 0, 0))
                info.create_system = 3
                info.external_attr = (0o100755 if path.stat().st_mode & 0o111 else 0o100644) << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(info, path.read_bytes())
    return output


def build(output):
    output = Path(output).absolute()
    output.mkdir(parents=True, exist_ok=True)
    archive = output / 'Fusion-conformance.zip'
    tree = output / 'bundle'
    if archive.exists() or tree.exists():
        raise ValueError(f'{output} already holds a conformance bundle')
    targets = tuple(runpy.run_path(str(TOP / 'tools/fusion-bundle.py'))['TARGETS'])
    with tempfile.TemporaryDirectory(prefix='fusion-conformance-') as temp:
        work = Path(temp)
        repair = work / 'repair-root'
        repair_root(repair)
        inputs = {profile: model_release(work, profile, repair) for profile in targets}
        reference_bundle(inputs, archive, VERSION)
    with zipfile.ZipFile(archive) as bundle:
        bundle.extractall(tree)
        for info in bundle.infolist():
            if info.external_attr >> 16 & 0o111:
                (tree / info.filename).chmod(0o755)
    return archive, tree


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('output', type=Path)
    archive, tree = build(parser.parse_args(argv).output)
    print(f'{archive}\n{tree}')


if __name__ == '__main__':
    main()
