#!/usr/bin/env python3
"""The product packager as it was before G6f (desktop/package.py at d9d732ab), for the conformance bundle.

Since G6f (D57) the release products no longer carry the host Python installer, but the Python reference
implementation the conformance harness compares against runs from it (OpenWrt-Installer.py and its
helpers). make_bundle.py therefore assembles its synthetic products with this frozen copy, so the bundle
stays the one the baselines were recorded with. It goes with reference.py when G5 freezes the baselines.
Keep original Magisk deployment code in payload/, with a thin entry wrapper."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import runpy

TOP = Path(__file__).resolve().parents[2]  # the repository (this file is installer/conformance/)
UMS9632 = TOP/'platforms/ums9632'  # its native boot adapter and init
# the host installer G5 retired, at its recorded bytes (frozen.py): src() of a repository path
src = runpy.run_path(str(Path(__file__).resolve().parent/'frozen.py'))['src']

def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1048576), b''): h.update(block)
    return h.hexdigest()

def original_files(stage):
    return {p.relative_to(stage).as_posix(): sha(p) for p in stage.rglob('*') if p.is_file()}

def assemble(stage, repair, kernel, exe=None, *, platform=None):
    # platform: None for UMS9620 (MU300 family), 'u30pro' for the UMS9632 products.
    if platform not in (None, 'u30pro'): raise ValueError('unknown desktop platform: '+str(platform))
    stage = Path(stage)
    if (stage/'desktop').exists(): raise ValueError('desktop already exists; use a clean Magisk staging tree')
    before = original_files(stage)
    generic = 'boot-components.bin' in before
    boot_name = 'boot-components.bin' if generic else 'boot-linux.img'
    for required in ('busybox', boot_name, 'mu300-openwrt.tar.gz', 'payload.sha256'):
        if required not in before: raise ValueError('missing original Magisk member: '+required)
    layout={}
    for name in before:
        if name=='module.prop' or name.startswith('META-INF/'):
            layout[name]=name
        else:
            target='payload/'+name
            (stage/target).parent.mkdir(parents=True,exist_ok=True)
            (stage/name).rename(stage/target)
            layout[name]=target
    # Magisk still enters at customize.sh. Its deployment script remains
    # unchanged, executing with MODPATH pointing at its relocated payload.
    (stage/'customize.sh').write_text('''#!/system/bin/sh
MU300_DEPLOY_ROOT=$MODPATH
MODPATH=$MU300_DEPLOY_ROOT/payload
. "$MODPATH/customize.sh"
MODPATH=$MU300_DEPLOY_ROOT
unset MU300_DEPLOY_ROOT
''',newline='\n')
    dest = stage/'desktop'; assets = dest/'files/boot'; assets.mkdir(parents=True)
    for n in ('installer.py', 'binary_io.py', 'boot_control.py', 'update_control.py', 'boot_image.py', 'android-image.sh', 'android-write-part.sh', 'android-write-free.sh', 'android-loop.sh', 'local-update.sh', 'configure.sh', 'PORT-SOURCES.json'):
        shared={'binary_io.py':'binary_io.py','boot_control.py':'boot_image.py','update_control.py':'mu300_update.py'}
        shutil.copyfile(src('installer/backend/'+shared[n]) if n in shared else src('desktop/'+n), dest/n)
    if platform == 'u30pro':
        shutil.copyfile(UMS9632/'desktop/native_u30pro.py',dest/'native_u30pro.py')
        shutil.copyfile(TOP/'installer/runtime/boot-codec/boot.py',dest/'boot-runtime.py')
    if generic:
        for name, target in [('boot_payload.py', 'boot-payload.py'), ('model_compat.py', 'model-compat.py'),
                             ('device_payload.py', 'device-payload.py')]:
            shutil.copyfile(src('installer/backend/'+name), dest/target)
        shutil.copyfile(TOP/'installer/runtime/boot-codec/boot.py', dest/'boot-runtime.py')
    # Desktop fixes must apply even when augmenting an older Magisk archive;
    # its original scripts stay byte-for-byte unchanged.
    shutil.copyfile(TOP/'tools/android-bootchain.sh', dest/'android-bootchain.sh')
    shutil.copyfile(src('installer/backend/windows_mtp.py'), dest/'windows_mtp.py')
    shutil.copyfile(src('installer/backend/storage.py'), dest/'storage.py')
    shutil.copyfile(src('installer/backend/gpt.py'), dest/'gpt.py')
    # read only when an extension package is imported (--extension): the format, and its signature's check
    shutil.copyfile(src('installer/backend/extension.py'), dest/'extension.py')
    shutil.copyfile(src('installer/backend/fusion_signature.py'), dest/'fusion_signature.py')
    shutil.copyfile(src('installer/backend/fusion-signers'), dest/'fusion-signers')
    shutil.copyfile(TOP/'rootfs/overlay/opt/mu300/lib/storage.sh', dest/'storage-lib.sh')
    shutil.copyfile(TOP/'rootfs/overlay/opt/mu300/lib/storage.sh', assets/'storage-lib.sh')
    shutil.copyfile(TOP/'tools/android-bootchain.sh', dest/'bootchain.sh')
    for p in (TOP/'desktop/boot').iterdir():
        if p.is_file(): shutil.copyfile(p, assets/p.name)
    shutil.copyfile(UMS9632/'devices/u30pro/init' if platform == 'u30pro' else TOP/'boot/init', assets/'original-init')
    if platform == 'u30pro':
        (assets/'native-u30pro').write_text('1\n')
    shutil.copyfile(TOP/'boot/internal-ext4.sh', assets/'internal-ext4.sh')
    shutil.copyfile(TOP/'boot/build-boot-image.py', assets/'build-boot-image.py')
    shutil.copyfile(TOP/'rootfs/overlay/opt/mu300/bin/mu300-update', dest/'mu300-update-library.sh')
    spec=importlib.util.spec_from_file_location('repair_prepare',TOP/'desktop/prepare-tools.py')
    mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    (assets/'repair').mkdir(); mod.prepare(Path(repair),assets/'repair')
    (stage/'docs').mkdir()
    shutil.copyfile(src('desktop/README.md'),stage/'docs/DESKTOP-INSTALL.md')
    shutil.copyfile(src('desktop/START-HERE.md'),stage/'START-HERE.md')
    shutil.copyfile(src('desktop/installer.py'),stage/'OpenWrt-Installer.py')
    extras=stage/'extras/android';extras.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(TOP/'android/ufi-tools/mu300-system-switch.js',extras/'openwrt-system-switch-plugin.js')
    # Python source runs from the archive root, so resolve its support files there.
    portable = os.environ.get('OPENWRT_GUI_OPTIONAL') == '1'
    if not portable and exe and not Path(exe).is_dir():
        fingerprint=json.loads(Path(str(exe)+'.json').read_text())
        current={n:sha(src('desktop/'+n)) for n in ('installer.py','boot_image.py')}
        if fingerprint['source'] != current: raise ValueError('desktop EXE is stale; rebuild it')
        (stage/'tools/legacy').mkdir(parents=True,exist_ok=True)
        shutil.copyfile(exe,stage/'tools/legacy/installer.exe')
    actions={'start-installer':'','install-to-tf-card':'--tf','install-to-internal-storage':'--part',
             'install-to-userdata-image':'--data','reinstall-internal-system':'--reinstall-part',
             'resume-internal-install':'--resume','switch-to-openwrt':'--boot-openwrt','update-openwrt':'--update'}
    launchers=stage/'launchers';launchers.mkdir()
    for name,flags in actions.items():
        cmd='@echo off\r\ncd /d "%~dp0.."\r\nif exist "tools\\backend\\openwrt-backend.exe" (\r\n  "tools\\backend\\openwrt-backend.exe" --cli --package-root "%cd%" '+flags+' --no-pause %*\r\n) else (\r\n  py -3 "OpenWrt-Installer.py" '+flags+' --no-pause %*\r\n)\r\npause\r\n'
        (launchers/(name+'.cmd')).write_bytes(cmd.encode())
        (launchers/(name+'.sh')).write_text('#!/bin/sh\ncd "$(dirname "$0")/.." || exit 1\n'
            'if [ "$(uname -s)" = Darwin ] && [ -x ./tools/macos/backend/openwrt-backend ]; then\n'
            '  exec ./tools/macos/backend/openwrt-backend --cli --package-root "$PWD" '+flags+' "$@"\n'
            'fi\nexec python3 OpenWrt-Installer.py '+flags+' "$@"\n',newline='\n')
        (launchers/(name+'.sh')).chmod(0o755)
    adb_dir=os.environ.get('MU300_DESKTOP_ADB_DIR')
    if not portable and adb_dir:
        (stage/'tools').mkdir(exist_ok=True)
        for n in ('adb.exe','AdbWinApi.dll','AdbWinUsbApi.dll'):
            shutil.copyfile(Path(adb_dir)/n,stage/'tools'/n)
    if not portable:
        runpy.run_path(str(TOP/'installer/package_gui.py'))['attach'](stage,exe if exe and Path(exe).is_dir() else None)
    # This guide is packaged per firmware; keep the shared GUI sources unchanged.
    guide = stage/'START-HERE.md'
    login = ('**MU300 / F50 / V50 / U30Air initial login:** username `root`, password `root`. '
             'Updates that preserve settings retain your existing password.\n\n'
             '**MU300 / F50 / V50 / U30Air 首次登录：**用户名 `root`，默认密码 `root`。'
             '保留配置更新继续使用原密码。\n\n')
    guide.write_text(login + guide.read_text(encoding='utf-8'), encoding='utf-8', newline='\n')
    after={n:sha(stage/layout[n]) for n in before}
    if after!=before: raise ValueError('original Magisk payload changed')
    relocated={layout[n]:h for n,h in before.items()}
    manifest={'format':2,'kernel':kernel,'magisk':relocated,'magisk_layout':layout,
              'desktop':{p.relative_to(stage).as_posix():sha(p) for p in stage.rglob('*') if p.is_file() and p.relative_to(stage).as_posix() not in relocated},
              'source':{n:sha(src('desktop/'+n)) for n in ('installer.py','boot_image.py')}}
    if platform == 'u30pro':
        manifest['platform']='u30pro'
    if generic:
        manifest.update(format=3, boot_payload={'format': 1, 'path': 'payload/boot-components.bin'})
    (dest/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    return manifest

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--stage',type=Path,required=True);p.add_argument('--tools',type=Path,required=True)
    p.add_argument('--kernel',choices=('6.18','7.2'),required=True);p.add_argument('--exe',type=Path)
    a=p.parse_args();assemble(a.stage,a.tools,a.kernel,a.exe)
