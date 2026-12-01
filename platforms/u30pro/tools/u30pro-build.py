#!/usr/bin/env python3
"""U30 Pro source/input checks and the registered native kernel build.

No device operations, cache downloads or package publication. Invoke kernel
compilation through build-release.py run to obtain the shared workspace lock.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import runpy

TOP = Path(__file__).resolve().parents[1]
REPO = TOP.parents[1]  # repository root: shared sources
PROFILE = TOP / 'devices/u30pro'
NATIVE = PROFILE / 'native'
KERNEL = json.loads((TOP/'tools/public-inputs.lock.json').read_text())['kernel']
PIN = 'df3b44fce648105aa785204571f8ad6317a95959'
FRAGMENTS = ('native-wifi', 'native-display', 'native-thermal', 'native-router',
             'native-idle', 'native-cpufreq', 'native-router2', 'native-kmods',
             'native-containers', 'native-bluetooth')
REQUIRED = (
    'CONFIG_UNISOC_AIC8800=m', 'CONFIG_UNISOC_NV3002C_PANEL=y',
    'CONFIG_DRM_FBDEV_EMULATION=y', 'CONFIG_IP_NF_IPTABLES_LEGACY=m',
    'CONFIG_IP6_NF_IPTABLES_LEGACY=m', 'CONFIG_IP_NF_FILTER=m', 'CONFIG_IP6_NF_FILTER=m',
    'CONFIG_UNISOC_TLSC_TOUCH=y', 'CONFIG_U30PRO_SPRD_CPUFREQ_V2=m',
    'CONFIG_CPU_FREQ=y', 'CONFIG_U30PRO_SPRD_ASE=y',
    'CONFIG_U30PRO_SPRD_SCUFREQ=m', 'CONFIG_CPU_IDLE=y',
    'CONFIG_ARM_PSCI_CPUIDLE=y', 'CONFIG_TCP_CONG_BBR=y',
    'CONFIG_EXT4_FS=y', 'CONFIG_F2FS_FS=y', 'CONFIG_OVERLAY_FS=y', 'CONFIG_ZRAM=y',
    'CONFIG_USER_NS=y', 'CONFIG_MEMCG=y', 'CONFIG_CGROUP_PIDS=y',
    'CONFIG_CPUSETS=y', 'CONFIG_POSIX_MQUEUE=y',
    'CONFIG_USB=y', 'CONFIG_USB_GADGET=y', 'CONFIG_UNISOC_USB_MUSB_DUAL_ROLE=y',
    'CONFIG_U30PRO_SIM_MUX=y',
    'CONFIG_NEW_LEDS=y', 'CONFIG_LEDS_CLASS=y', 'CONFIG_LEDS_GPIO=m',
    'CONFIG_F50PRO_LED_HANDOFF=m',
    'CONFIG_F50PRO_NFC_GPIO=m',
    'CONFIG_BT=y', 'CONFIG_BT_HCIUART_H4=y', 'CONFIG_BT_RFCOMM_TTY=y',
    'CONFIG_BT_HCIBTUSB=m', 'CONFIG_U30PRO_AIC_BT=m',
)


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def sha(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def check_sources(profile=PROFILE):
    manifest = read_json(profile / 'reference.json')
    if manifest.get('format') != 1 or manifest.get('revision') != PIN:
        raise ValueError('Unreviewed U30 Pro reference revision')
    adaptations = read_json(profile / 'adaptations.json') if (profile / 'adaptations.json').exists() else {}
    native = (profile / 'native').resolve()
    for name, record in manifest['files'].items():
        path = native / name
        if path.is_symlink() or not path.resolve().is_relative_to(native) or not path.is_file():
            raise ValueError('Missing or non-regular imported source: ' + name)
        expected = record['sha256']
        if name in adaptations:
            local = adaptations[name]
            if local.get('source_sha256') != expected or not local.get('reason'):
                raise ValueError('Invalid local adaptation provenance: ' + name)
            expected = local['sha256']
        if sha(path) != expected:
            raise ValueError('Imported/adapted source differs from its reviewed manifest: ' + name)
    if set(adaptations) - set(manifest['files']):
        raise ValueError('Adaptation does not name an imported source')
    profile_data = read_json(profile / 'profile.json')
    if (profile_data['software_base']['branch'] != 'minikano-openwrt-feats' or
            profile_data['hardware_reference']['commit'] != PIN or
            profile_data['boot']['images'] != ['boot', 'vendor_boot', 'init_boot'] or
            profile_data['boot']['slot_policy'] != 'opposite-verified-android-slot' or
            profile_data['hardware']['wifi'] != 'aic8800-sdio'):
        raise ValueError('U30 Pro platform contract differs')
    return {'files': len(manifest['files']), 'reference': PIN,
            'local_adaptations': sorted(adaptations), 'hardware_verified': False}


def load_layout(config, workspace=None, product=None):
    import runpy
    _, workspace, data = runpy.run_path(str(TOP/'tools/build-settings.py'))['settings'](config, workspace, product)
    paths = {}
    for key in ('kernel_source', 'kernel_objects', 'busybox', 'at_transport',
                'maintenance', 'theme', 'installer_artifacts', 'lpac_apks','wifi_apks','bluetooth_decoder'):
        path = Path(data[key]).expanduser()
        if not path.is_absolute():
            raise ValueError('Registered path must be absolute: ' + key)
        paths[key] = path
    for key in ('kernel_source', 'kernel_objects'):
        if not paths[key].resolve().is_relative_to(workspace.resolve()) or paths[key].resolve() == workspace.resolve():
            raise ValueError('Kernel cache escaped workspace: ' + key)
    source, objects = (paths[k].resolve() for k in ('kernel_source', 'kernel_objects'))
    if source == objects or source.is_relative_to(objects) or objects.is_relative_to(source):
        raise ValueError('Kernel source and objects must be separate')
    return workspace, paths


def installer_paths(paths):
    """Use the same explicit native inputs as release assembly, without copies."""
    if os.environ.get('OPENWRT_GUI_OPTIONAL') == '1':
        return {}
    selected = {'windows': 'OPENWRT_GUI_ARTIFACT'}
    if not runpy.run_path(str(REPO/'installer/package_gui.py'))['windows_only']():
        selected.update({'macos-arm64': 'OPENWRT_GUI_MACOS_ARTIFACT',
                         'android': 'OPENWRT_GUI_ANDROID_ARTIFACT'})
    return {name: Path(os.environ.get(variable, str(Path(paths['installer_artifacts'])/name)))
            for name, variable in selected.items()}


def check_kernel_source(source):
    makefile = (source / 'Makefile').read_text(encoding='utf-8')
    version = [re.search(r'^' + key + r'\s*=\s*(\d+)\s*$', makefile, re.M) for key in ('VERSION', 'PATCHLEVEL', 'SUBLEVEL')]
    if not all(version) or '.'.join(m[1] for m in version) != KERNEL:
        raise ValueError(f'Registered source is not UMS9632 Linux {KERNEL}')


def check_inputs(paths):
    required = [path for key,path in paths.items() if key != 'installer_artifacts']
    required += list(installer_paths(paths).values())
    missing = [str(path) for path in required if not path.exists()]
    if missing:
        raise ValueError('Missing registered inputs (nothing downloaded/copied):\n' + '\n'.join(missing))
    runpy.run_path(str(REPO/'openwrt/lpac-state.py'))['inspect'](paths['lpac_apks'])
    runpy.run_path(str(TOP/'openwrt/wifi-sae-state.py'))['inspect'](paths['wifi_apks'])
    runpy.run_path(str(REPO/'tools/ble-decoder/build.py'))['check'](paths['bluetooth_decoder'])
    check_kernel_source(paths['kernel_source'])
    # Presence checks here are not an artifact-reuse receipt: changed kernel
    # sources still require Image plus complete matching modules to be rebuilt.
    # Availability is not a reuse receipt; package() still validates Image,
    # config, all selected modules, runtime and portable-installer identities.
    return {'registered_inputs_present': True, 'kernel_source_version': KERNEL,
            'kernel_artifacts_reusable': False, 'preview_assembler_available': True,
            'hardware_verified': False}


def kernel_command(paths, jobs, configure_only=False):
    if jobs < 1 or jobs > 256:
        raise ValueError('Kernel jobs must be between 1 and 256')
    command = [sys.executable, str(NATIVE / 'kernel/ums9632/build_linux.py'),
               '--profile', 'hardware-native-kexec-modem',
               '--out', paths['kernel_objects'].name, '--jobs', str(jobs)]
    for fragment in FRAGMENTS:
        command += ['--extra-config', fragment + '.config']
    command += ['--extra-config', str(PROFILE / 'port.config')]
    for setting in REQUIRED:
        command += ['--require', setting]
    if configure_only:
        command += ['--configure-only']
    return command


def dispatch_release(args, command, workspace, profiles, *, workspace_lock, task_type):
    if not profiles or any(p not in ('u30pro-6.18','f50pro-6.18') for p in profiles):
        raise ValueError('Select an explicitly supported UMS9632 product profile')
    if len(profiles)>1:
        if args.action=='run':
            raise ValueError('A custom command must select exactly one product profile')
        for profile in profiles:
            dispatch_release(args,command,workspace,[profile],workspace_lock=workspace_lock,task_type=task_type)
        return
    _, paths = load_layout(args.config, workspace, profiles[0].removesuffix('-6.18'))
    if args.action == 'status':
        status = REPO / 'out/build-state/latest.json'
        print(status.read_text(encoding='utf-8') if status.exists() else 'No U30 Pro build task has run')
        return
    sources = check_sources()
    if args.action == 'plan':
        print(json.dumps({'profile': profiles[0], 'sources': sources, 'inputs': paths,
                         'workspace': workspace, 'output': TOP / 'release',
                         'logs': REPO / 'out/build-logs', 'package_ready': False}, indent=2, default=str))
        return
    if args.action == 'check':
        print(json.dumps({**sources, **check_inputs(paths)}, indent=2))
        return
    if args.action in ('bootstrap', 'compile', 'build'):
        if not 1 <= args.jobs <= 256:
            raise ValueError('Build jobs must be between 1 and 256')
        command = [sys.executable, str(TOP/'tools/u30pro-build-all.py'),
                   '--jobs', str(args.jobs)]
        if args.action == 'bootstrap':
            command.append('--prepare-only')
        if args.action == 'compile':
            command.append('--compile-only')
    elif args.action == 'package':
        check_inputs(paths)
        command=[sys.executable,str(TOP/'tools/u30pro-package.py'),'package']
    elif args.action != 'run':
        raise ValueError('Unsupported U30 Pro build action')
    if not command:
        raise ValueError('Supply the real compiler/test command after --')
    with workspace_lock(workspace):
        task = task_type(workspace, args.label)
        try:
            _, _, layout = runpy.run_path(str(TOP/'tools/build-settings.py'))['settings'](args.config, workspace, profiles[0].removesuffix('-6.18'))
            task.run('command', command, {'U30PRO_BUILD_LOCKED': '1',
                'U30PRO_BUILD_CONFIG': str(args.config.resolve()), 'U30PRO_WORKSPACE': str(workspace),
                'UMS9632_MODEL': profiles[0].removesuffix('-6.18'),
                'U30PRO_ROOTFS_IMAGE': layout['rootfs_image']})
            task.save(state='complete', profile=profiles[0])
        except BaseException as error:
            task.save(state='failed', error=str(error))
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('plan', 'check', 'kernel'))
    parser.add_argument('--config', type=Path, default=Path(os.environ.get('U30PRO_BUILD_CONFIG', str(REPO/'tools/build-layout.json'))))
    parser.add_argument('--workspace', type=Path)
    parser.add_argument('--sources-only', action='store_true')
    parser.add_argument('--configure-only', action='store_true')
    parser.add_argument('--jobs', type=int, default=2)
    args = parser.parse_args()
    workspace, paths = load_layout(args.config, args.workspace)
    sources = check_sources()
    if args.action == 'plan':
        print(json.dumps({'profile': 'u30pro-6.18', 'sources': sources,
                         'workspace': workspace, 'inputs': paths,
                         'output': TOP / 'release',
                         'kernel_command': kernel_command(paths, args.jobs, args.configure_only),
                         'device_actions': [], 'package_ready': False}, indent=2, default=str))
        return
    if args.sources_only:
        if args.action != 'check':
            parser.error('--sources-only applies to check')
        print(json.dumps(sources, indent=2))
        return
    if args.action == 'check':
        print(json.dumps({**sources, **check_inputs(paths)}, indent=2))
        return
    if not os.environ.get('U30PRO_BUILD_LOCKED'):
        raise ValueError('Run compilation through tools/build-release.py run for locking and logs')
    check_kernel_source(paths['kernel_source'])
    env = dict(os.environ, U30PRO_WORKSPACE=str(workspace),
               U30PRO_KERNEL_SOURCE=str(paths['kernel_source']),
               U30PRO_KERNEL_OBJECTS=str(paths['kernel_objects']))
    subprocess.run(kernel_command(paths, args.jobs, args.configure_only), env=env, check=True)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        sys.exit('U30 Pro build stopped: ' + str(error))
