#!/usr/bin/env python3
"""Source-built U30 Pro release stages. No hardware access or device dumps.

Storage/install policy is the maintained MU300 container layout. Only hardware
and the native panel come from the U30 Pro reference. One owned root staging.
"""
import argparse
import hashlib
import importlib.util
import json
import os
import re
import runpy
import gzip
import struct
import time
import zipfile
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess
import sys
import tarfile

TOP = Path(__file__).resolve().parents[1]
REPO = TOP.parents[1]  # repository root: shared sources
NATIVE = TOP / 'devices/u30pro/native'
MODEL = runpy.run_path(str(TOP/'tools/ums9632-profile.py'))['selected']()
_, WORK, LAYOUT = runpy.run_path(str(TOP/'tools/build-settings.py'))['settings']()
ROOT = Path(LAYOUT['maintenance'])
STAGE = ROOT.parent
OWNER = 'u30pro-mu300-release-v1'
INPUTS = json.loads((TOP/'tools/public-inputs.lock.json').read_text())
# Files of the shared LuCI plugin that only UMS9620 images install.
UMS9620_PLUGIN_FILES = ('etc/hotplug.d/udc/90-unisoc-usb-gadget', 'etc/init.d/unisoc-battery-history',
                        'usr/libexec/unisoc-modem/battery-history', 'usr/libexec/unisoc-modem/usb-superspeed-capable',
                        'usr/share/ucode/mu300/battery-history.uc', 'usr/share/unisoc-battery-history/profile.json')
# The differential OTA plugin (withdrawn in phase F). The retained prepared root
# still holds what fusion-1.0.0 staged there, so remove it explicitly.
WITHDRAWN_OTA = ('etc/init.d/unisoc-ota', 'etc/rc.d/S06unisoc-ota', 'etc/unisoc-ota',
                 'usr/lib/lua/luci/i18n/unisoc-ota.tr.lmo', 'usr/lib/lua/luci/i18n/unisoc-ota.zh-cn.lmo',
                 'usr/lib/unisoc-ota', 'usr/libexec/rpcd/unisoc-ota', 'usr/share/luci/menu.d/unisoc-ota.json',
                 'usr/share/rpcd/acl.d/unisoc-ota.json', 'www/luci-static/resources/unisoc-ota',
                 'www/luci-static/resources/view/system/unisoc-ota.js')
# etc/uci-defaults/99-u30pro: the UMS9632 modem's wiring, set on the first boot of every image. The hostname, time
# zone, language and LuCI theme are first-setup defaults of 90-mu300 (the same values), which leaves a configuration
# that an update or a reinstall kept alone; this file used to set them again on the first boot after each update. A
# relay that a kept configuration set up before its IPv6 companion existed gets one (mu300.relay-share's migrate).
PLATFORM_DEFAULTS = ("#!/bin/sh\n"
                     "uci set unisoc_modem.main.at_port='/dev/stty_nr2'\n"
                     "uci set unisoc_modem.main.sim_slots='2'\n"
                     "uci set unisoc_modem.main.platform_defaults='u30pro'\n"
                     "uci commit unisoc_modem\n"
                     "/usr/libexec/u30pro-relay-share migrate\n"
                     "exit 0\n")
BASE = WORK / 'cache/u30pro-root' / INPUTS['assets']['rootfs']['url'].rsplit('/', 1)[1]
BASE_SHA = INPUTS['assets']['rootfs']['sha256']
RUNTIME = WORK / 'artifacts/u30pro-runtime'
KERNEL = Path(LAYOUT['kernel_objects'])
ROOT_IMAGE = LAYOUT['rootfs_image']
PACKAGE_UPGRADES = REPO / 'openwrt/package-upgrades.json'
PACKAGES = ('dnsmasq-full', 'wireguard-tools', 'luci-proto-wireguard', 'luci', 'luci-i18n-base-zh-cn', 'luci-i18n-firewall-zh-cn',
            'luci-i18n-package-manager-zh-cn', 'bash', 'ip-full', 'iw-full',
            'iwinfo', 'wireless-regdb', 'wifi-scripts', 'wpad-basic-mbedtls', 'openssl-util',
            'curl', 'ca-bundle', 'msmtp', 'flock', 'ttyd', 'luci-app-ttyd',
            'luci-i18n-ttyd-zh-cn', 'python3', 'python3-ctypes', 'python3-openssl',
            'rpcd-mod-ucode', 'ucode-mod-fs', 'ucode-mod-uci', 'ucode-mod-ubus',
            'ucode-mod-uloop', 'ucode-mod-socket', 'ucode-mod-rtnl',
            'ucode-mod-nl80211', 'e2fsprogs', 'resize2fs', 'f2fs-tools',
            'f2fsck', 'losetup', 'blkid', 'i2c-tools', 'gpiod-tools',
            'bluez-daemon', 'bluez-utils', 'bluez-utils-extra', 'dbus','python3-cryptography','python3-zeroconf',
            # The mu300 image has coreutils through coreutils-stty, so extension packages built against it rely on it.
            # Only the empty base package here: coreutils-stty would take /bin/stty (alternative 300) from BusyBox
            # on the AT setup path (mu300-at, mu300-atd), which no U30 Pro hardware has verified.
            'coreutils')
# The official base carries OpenWrt's online firmware upgrade: it flashes whole-disk armsr images, which would
# overwrite the eMMC. Removed before the package upgrades, as openwrt/build-rootfs.sh removes them from the MU300
# images (the Pro images kept them with only their web pages disabled until rc3; G5).
WHOLE_DISK_UPGRADES = ('luci-app-attendedsysupgrade', 'attendedsysupgrade-common', 'owut')
# The prepared root is retained: later builds only reapply the sources, so dependencies() records what it installed
# from, and every reuse compares that record with the current inputs. A root prepared before 44ba4868 added WireGuard
# to PACKAGES was reused by later builds, and the U30 Pro and F50 Pro images shipped without it.
DEPENDENCIES = 'dependencies.json'
# dependencies() runs once, start to finish, on the freshly extracted base: only then does the package upgrade receipt
# name every upgrade from the base. It marks the root before its first package change; only a finished run replaces
# the mark. fusion-1.3.2: `record` stopped after `apk upgrade` had upgraded the U30 Pro root, the next build ran
# dependencies() again on that root, its plan held only the upgrades still left, and the image shipped a receipt of
# those few. A marked root stops every later step until rebuild-root.
CHANGING = 'dependencies-started'


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for part in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(part)
    return h.hexdigest()


def normalize_zip_timestamp(path):
    """Clamp archive-inherited dates in owned package staging, not input caches."""
    saved = path.stat()
    if not 1980 <= time.localtime(saved.st_mtime).tm_year <= 2107:
        stamp = time.mktime((1980, 1, 1, 0, 0, 0, 0, 1, -1))
        os.utime(path, (saved.st_atime, stamp))


def verified_kernel():
    report = json.loads((KERNEL/'u30pro-build.json').read_text())
    overlay = NATIVE/'kernel/ums9632/overlay'
    current = {str(p.relative_to(overlay)): digest(p) for p in overlay.rglob('*') if p.is_file()}
    if (report.get('version') != INPUTS['kernel'] + '-u30pro-p1' or
            digest(KERNEL/'arch/arm64/boot/Image') != report['image_sha256'] or
            digest(KERNEL/'.config') != report['config_sha256'] or
            current != report.get('source_overlay')):
        raise ValueError('Kernel/Image/config/source receipt mismatch; rebuild current native drivers')
    kernel_config_check(KERNEL/'.config')
    return report


def kernel_config_check(config, command=None):
    """CONFIG, the kernel's .config, against what u30pro-build.py's kernel COMMAND (kernel_command) configures it with,
    read by build_linux.py itself: the fragments of its profile and of --extra-config (FRAGMENTS, then port.config), in
    the order merge_config.sh merges them (a later setting wins), and the settings the build then requires (the
    profile's and --require) or excludes. The receipt ties the Image only to the .config it was built with, so a kernel
    built before a fragment changed was packaged as it was (1.3.4 review, as for MU300: check-container-support.py).
    Fragments are compared as build.sh compares MU300's (upstream/audit-bundle.py); kernel-config-ignored.txt names the
    options this kernel does not take as written. The required and excluded settings are compared line by line, as the
    build compares them."""
    audit = runpy.run_path(str(REPO/'upstream/audit-bundle.py'))
    script = NATIVE/'kernel/ums9632/build_linux.py'
    linux = runpy.run_path(str(script))
    if command is None:
        command = runpy.run_path(str(TOP/'tools/u30pro-build.py'))['kernel_command']({'kernel_objects': KERNEL}, 1)
    if Path(command[1]) != script:
        raise ValueError('The kernel command does not run ' + str(script))
    build = linux['arguments'](command[2:])
    fragments = linux['config_fragments'](build.profile, build.extra_config, build.reset_stage)
    resolved = (TOP/'devices/u30pro/kernel-config-ignored.txt').read_text(encoding='utf-8')
    wanted = audit['fragment_settings'](*(p.read_text(encoding='utf-8') for p in fragments), '\n'.join(build.require),
                                        resolved)
    text = Path(config).read_text(encoding='utf-8')
    bad = (audit['fragment_mismatches'](text, wanted, audit['ignored_options'](resolved))
           + linux['config_problems'](build.profile, text.splitlines(), build.require, build.reset_stage))
    if bad:
        raise ValueError('Kernel .config differs from what the build configures (built before its fragments or settings '
                         'changed?): ' + ', '.join(bad) + '; rebuild the kernel')


def owned():
    if STAGE.is_symlink() or not STAGE.resolve().is_relative_to(WORK.resolve()):
        raise ValueError('Invalid U30 Pro staging location')
    if not (STAGE / '.owner').is_file() or (STAGE / '.owner').read_text().strip() != OWNER:
        raise ValueError('Unowned U30 Pro staging')


def enable_service(root, name):
    """Enable the tracked service once; retire only links owned by that service."""
    service = root / 'etc/init.d' / name
    if not service.is_file():
        raise ValueError('Required service is missing: ' + name)
    service.chmod(0o755)
    text = service.read_text()
    rc = root / 'etc/rc.d'
    rc.mkdir(exist_ok=True)
    wanted = []
    for tag, key in (('S', 'START'), ('K', 'STOP')):
        match = re.search(r'^' + key + r'=[\'"]?([0-9]+)', text, re.M)
        if match:
            wanted.append(tag + f'{int(match[1]):02}' + name)
    target = '../init.d/' + name
    # A refreshed prepared root must not keep both S95 and S14 for the panel.
    for old in rc.glob('[SK][0-9][0-9]' + name):
        if old.name not in wanted and old.is_symlink() and os.readlink(old) == target:
            old.unlink()
    for item in wanted:
        link = rc / item
        if link.is_symlink() and os.readlink(link) == target:
            continue
        if link.exists() or link.is_symlink():
            raise ValueError('Conflicting service entry: ' + str(link))
        link.symlink_to(target)


def bootstrap():
    if STAGE.exists():
        raise ValueError('U30 Pro staging exists; inspect it, do not extract over a prepared root')
    if not BASE.is_file() or digest(BASE) != BASE_SHA:
        raise ValueError('Missing/invalid registered official OpenWrt base; nothing extracted')
    STAGE.mkdir(parents=True)
    (STAGE / '.owner').write_text(OWNER + '\n')
    ROOT.mkdir()
    with tarfile.open(BASE) as archive:
        members = archive.getmembers()
        # Regular content before links; never traverse a previously extracted link.
        for links in (False, True):
            for member in members:
                name = PurePosixPath(member.name.removeprefix('./'))
                if str(name) in ('', '.'):
                    continue
                if name.is_absolute() or '..' in name.parts or '\\' in str(name):
                    raise ValueError('Unsafe official base path')
                if member.issym() != links:
                    continue
                target = ROOT / str(name)
                if not target.parent.resolve().is_relative_to(ROOT.resolve()):
                    raise ValueError('Base path escaped staging')
                target.parent.mkdir(parents=True, exist_ok=True)
                if member.isdir():
                    target.mkdir(exist_ok=True)
                elif member.issym():
                    target.symlink_to(member.linkname)
                elif member.isfile() or member.islnk():
                    target.write_bytes(archive.extractfile(member).read())
                    target.chmod(member.mode)
    (STAGE / 'state.json').write_text(json.dumps({'base': BASE_SHA, 'step': 'base-extracted'}))
    print('Official OpenWrt root prepared: ' + str(ROOT))


def unfinished_dependencies(state):
    """Stop on a root that a dependencies() run began to change and did not finish (CHANGING)."""
    if state.get('step') == CHANGING:
        raise ValueError('The last dependencies run on the prepared root failed or was interrupted after it began to '
                         'change its packages; another run there would record only the upgrades still left. If it '
                         'stopped on the reviewed package list, refresh the list from ' + str(STAGE) +
                         '/package-upgrades.* first. Then rebuild the root in the runner with tools/u30pro-package.py '
                         'rebuild-root and build again')


def base_database():
    """lib/apk/db/installed of the registered official base, as bootstrap() extracts it."""
    with tarfile.open(BASE) as archive:
        for member in archive:
            if member.isfile() and member.name.removeprefix('./') == 'lib/apk/db/installed':
                return archive.extractfile(member).read()
    raise ValueError('The registered official OpenWrt base has no package database')


def apk_retry(arguments):
    """Run an apk command that downloads, at most three times, as openwrt/build-rootfs.sh does. A package whose download
    breaks off is not recorded as installed (or stays at its old version), so the same command again takes only what is
    missing. More than a hundred packages come over one slow connection here, and one of them stopped the whole build."""
    for attempt in (2, 3):
        try:
            return subprocess.run(arguments, check=True)
        except subprocess.CalledProcessError:
            print(f'Retrying apk download (attempt {attempt}/3)', file=sys.stderr, flush=True)
    return subprocess.run(arguments, check=True)


def dependencies():
    owned()
    state = json.loads((STAGE / 'state.json').read_text())
    unfinished_dependencies(state)
    if state.get('base') != BASE_SHA or state.get('step') != 'base-extracted':
        raise ValueError('Dependencies are installed once, on the freshly extracted base, not on a root at step '
                         + str(state.get('step')) + '; rebuild it with tools/u30pro-package.py rebuild-root')
    if not BASE.is_file() or digest(BASE) != BASE_SHA:
        raise ValueError('Missing/invalid registered official OpenWrt base; dependencies not installed')
    if (ROOT/'lib/apk/db/installed').read_bytes() != base_database():
        # Changed although its state says freshly extracted (a run before CHANGING existed, or an edited state):
        # mark it, so that rebuild-root takes it.
        (STAGE / 'state.json').write_text(json.dumps({'base': BASE_SHA, 'step': CHANGING}))
        raise ValueError('The prepared root\'s package database differs from the official base\'s, so a dependencies '
                         'run already changed it; rebuild it with tools/u30pro-package.py rebuild-root')
    command = ['docker', 'run', '--rm', '--platform', 'linux/arm64',
               '-v', str(ROOT) + ':/target', '--entrypoint', '/usr/bin/apk',
               ROOT_IMAGE, '--root', '/target', '--timeout', '60',
               '--repositories-file', '/etc/apk/repositories.d/distfeeds.list']
    # Build base dependencies from this image's distribution feeds. A retained
    # app feed can publish same-named kmods for another native ABI; it must not
    # replace dependencies selected here. Preserve all runtime feed settings.
    apk_retry(command + ['update'])
    # `apk update` only fetched the indexes. From here on the installed packages change: a failure leaves the mark.
    (STAGE / 'state.json').write_text(json.dumps({'base': BASE_SHA, 'step': CHANGING}))
    apk_retry(command + ['add', '--scripts=no', '--commit-hooks=no', *PACKAGES])
    packages = (ROOT/'lib/apk/db/installed').read_text()
    if not re.search(r'^P:dnsmasq-full$', packages, re.M) or re.search(r'^P:dnsmasq$', packages, re.M):
        raise ValueError('Expected dnsmasq-full without a second reduced provider')
    # Materialize only package user declarations; never start target services.
    runpy.run_path(str(REPO/'openwrt/stage-lpac.py'))['install'](ROOT, LAYOUT['lpac_apks'], ROOT_IMAGE)
    runpy.run_path(str(TOP/'openwrt/stage-wifi.py'))['install'](ROOT, LAYOUT['wifi_apks'], ROOT_IMAGE)
    remove_whole_disk_upgrades(command)
    target_packages(command)
    upgrade_packages(command)
    subprocess.run(['docker', 'run', '--rm', '--platform', 'linux/arm64',
                    '-v', str(ROOT) + ':/target', '--entrypoint', '/bin/sh',
                    ROOT_IMAGE, '-ec',
                    'export IPKG_INSTROOT=/target; root=/target; . /target/lib/functions.sh; '
                    'for f in /target/lib/apk/packages/*.rusers; do [ ! -f "$f" ] || add_group_and_user "$f"; done'], check=True)
    (STAGE / DEPENDENCIES).write_text(json.dumps(dependency_inputs(), indent=1) + '\n')
    (STAGE / 'state.json').write_text(json.dumps({'base': BASE_SHA, 'step': 'dependencies-installed'}))


def remove_whole_disk_upgrades(command):
    """Remove the online firmware upgrade the official base carries (WHOLE_DISK_UPGRADES) and check it is gone."""
    packages = (ROOT/'lib/apk/db/installed').read_text()
    present = [p for p in WHOLE_DISK_UPGRADES if re.search(r'^P:' + re.escape(p) + r'$', packages, re.M)]
    if present:
        subprocess.run(command + ['del', '--scripts=no', '--commit-hooks=no', *present], check=True)
    packages = (ROOT/'lib/apk/db/installed').read_text()
    left = [p for p in WHOLE_DISK_UPGRADES if re.search(r'^P:' + re.escape(p) + r'$', packages, re.M)]
    if left:
        raise ValueError('The online firmware upgrade is still installed: ' + ' '.join(left))


def target_packages(command):
    """The packages of a later point release's target feed (libc), as openwrt/build-rootfs.sh installs them: pinned in
    openwrt/package-upgrades.json, downloaded once into the workspace's cache, then taken from there."""
    upgrades = runpy.run_path(str(REPO/'tools/package-upgrades.py'))
    directory = WORK/'cache/target-packages'
    try:
        lock = upgrades['load_lock'](PACKAGE_UPGRADES)
        if not upgrades['fetch_target'](lock, directory):
            return
        at = command.index('--entrypoint')
        upgrades['install_target'](ROOT, lock, directory,
                                   command[:at] + ['-v', str(directory) + ':/target-packages:ro'] + command[at:],
                                   '/target-packages')
    except upgrades['Stop'] as e:
        raise ValueError(str(e))


def upgrade_packages(command):
    """Bring the official base up to the reviewed versions of its feeds, as openwrt/build-rootfs.sh does for the
    MU300 images (tools/package-upgrades.py, openwrt/package-upgrades.json). Kernel records, the pinned local builds
    (lpac, wpad) and the held packages stay; a plan or result the list does not name stops here, with the plan and
    the database kept in the staging directory for `package-upgrades.py refresh`."""
    upgrades = runpy.run_path(str(REPO/'tools/package-upgrades.py'))
    lock = upgrades['load_lock'](PACKAGE_UPGRADES)
    keep = upgrades['ignore_names'](ROOT, lock)
    before = (ROOT/'lib/apk/db/installed').read_text()
    simulated = subprocess.run(command + ['upgrade', '--simulate', '--ignore', *keep], capture_output=True, text=True)
    plan = simulated.stdout + simulated.stderr
    try:
        upgrades['check_plan'](ROOT, lock, plan)
        apk_retry(command + ['upgrade', '--scripts=no', '--commit-hooks=no', '--ignore', *keep])
        receipt = upgrades['record'](ROOT, lock, plan, before, upgrades['lock_digest'](PACKAGE_UPGRADES))
    except upgrades['Stop'] as e:
        (STAGE/'package-upgrades.plan').write_text(plan)
        shutil.copyfile(ROOT/'lib/apk/db/installed', STAGE/'package-upgrades.apk-installed')
        raise ValueError(str(e) + ' (plan and database: ' + str(STAGE) + '/package-upgrades.*)')
    target = ROOT/upgrades['RECEIPT']
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(receipt, indent=1, ensure_ascii=False) + '\n')


def dependency_inputs():
    """What dependencies() installs from: the official base, the image that runs apk, the package list and the
    reviewed package upgrades."""
    return {'base': BASE_SHA, 'root_image': ROOT_IMAGE, 'packages': list(PACKAGES),
            'removed': list(WHOLE_DISK_UPGRADES),
            'package_upgrades': hashlib.sha256(PACKAGE_UPGRADES.read_bytes()).hexdigest()}


def check_dependencies():
    """Stop when the prepared root was installed from other dependency inputs, or when its dependencies run did not
    finish. Rebuilding it stays explicit."""
    owned()
    unfinished_dependencies(json.loads((STAGE / 'state.json').read_text()))
    try:
        recorded = json.loads((STAGE / DEPENDENCIES).read_text())
    except (FileNotFoundError, ValueError):
        recorded = None
    current = dependency_inputs()
    if recorded == current:
        return
    if not isinstance(recorded, dict):
        why = 'it has no readable record of them'
    else:
        before = recorded.get('packages') if isinstance(recorded.get('packages'), list) else []
        added = [p for p in current['packages'] if p not in before]
        removed = [p for p in before if p not in current['packages']]
        why = '; '.join(part for part in (
            'packages added: ' + ' '.join(added) if added else '',
            'packages removed: ' + ' '.join(removed) if removed else '',
            'root image ' + str(recorded.get('root_image')) + ' -> ' + current['root_image']
            if recorded.get('root_image') != current['root_image'] else '',
            'different OpenWrt base' if recorded.get('base') != current['base'] else '',
            'reviewed package upgrades changed' if recorded.get('package_upgrades') != current['package_upgrades']
            else '',
            'removed packages changed: ' + ' '.join(current['removed'])
            if recorded.get('removed') != current['removed'] else '',
        ) if part) or 'package order changed'
    raise ValueError('Prepared root was installed from other dependency inputs (' + why + '). Rebuild it in the '
                     'runner with tools/u30pro-package.py rebuild-root, then build again')


def missing_packages(root):
    """PACKAGES entries that ROOT lacks: (not installed, not in its world)."""
    installed = set(re.findall(r'^P:(.+)$', (Path(root) / 'lib/apk/db/installed').read_text(), re.M))
    world = {re.split(r'[<>=~]', item, maxsplit=1)[0] for item in (Path(root) / 'etc/apk/world').read_text().split()}
    return [p for p in PACKAGES if p not in installed], [p for p in PACKAGES if p not in world]


def copy_tree(source, target):
    if not source.is_dir():
        raise ValueError('Missing source overlay: ' + str(source))
    for path in sorted(source.rglob('*')):
        relative = path.relative_to(source)
        destination = target / relative
        if not destination.parent.resolve().is_relative_to(target.resolve()):
            raise ValueError('Source overlay escaped staging: ' + str(relative))
        if path.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
        elif path.is_symlink():
            destination.unlink(missing_ok=True)
            destination.symlink_to(os.readlink(path))
        else:
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.is_symlink():
                destination.unlink()
            data = path.read_bytes()
            # Windows-edited scripts must have a Linux interpreter line.
            # Compiling ucode alone does not detect an executable '#!...\r'.
            if data.startswith(b'#!'):data=data.replace(b'\r\n',b'\n')
            destination.write_bytes(data)
            executable = data.startswith(b'#!') or relative.parts[0] in ('bin', 'sbin')
            destination.chmod(0o755 if executable else 0o644)


def remove_withdrawn(root):
    """Delete withdrawn plugin files that an earlier package left in the retained root."""
    for name in WITHDRAWN_OTA:
        path = root / name
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)


def sources(refresh=False):
    owned()
    state = json.loads((STAGE / 'state.json').read_text())
    unfinished_dependencies(state)
    allowed=('packaged',) if refresh else ('dependencies-installed', 'sources-installed', 'root-ready', 'packaged')
    if state['step'] not in allowed:
        raise ValueError('Finish target dependency installation before applying sources')
    if state.get('base') != BASE_SHA:
        raise ValueError('Retained root has a different OpenWrt base')
    if ROOT.is_symlink() or ROOT.resolve().parent != STAGE.resolve() or not ROOT.is_dir():
        raise ValueError('Retained root escaped its owned staging')
    if state['step'] in ('root-ready', 'packaged'):
        if (ROOT/'etc/mu300/platform').read_text().strip()!='u30pro':
            raise ValueError('Retained root is not the registered U30 Pro profile')
    check_dependencies()
    runpy.run_path(str(REPO/'openwrt/stage-lpac.py'))['install'](ROOT, LAYOUT['lpac_apks'], ROOT_IMAGE)
    runpy.run_path(str(TOP/'openwrt/stage-wifi.py'))['install'](ROOT, LAYOUT['wifi_apks'], ROOT_IMAGE)
    # The prepared root belongs to this workspace, not to the previous ZIP's
    # checkout location. Archives may be moved/deleted after publication.
    # Reapply current sources, then verify kernel/runtime and the resulting root
    # before a new package; never treat the old archive as a build input.
    # Reuse software, configuration and netifd protocol implementation, not any
    # MU300 board blobs or its 6.18/7.2 kernel.
    # Shared sources come from the repository root; this platform's own
    # rootfs additions (platforms/ums9632/rootfs) are copied over them.
    for part in ('opt/mu300', 'usr/share/ucode/mu300'):
        copy_tree(REPO / 'rootfs/overlay' / part, ROOT / part)
        if (TOP / 'rootfs/overlay' / part).is_dir():
            copy_tree(TOP / 'rootfs/overlay' / part, ROOT / part)
    # U30 Pro uses its native CP loader, not the inherited SC2355/UMS9620
    # binary patch adapter (which used to carry firmware-build hash profiles).
    (ROOT / 'opt/mu300/bin/mu300-modem-coldboot').unlink(missing_ok=True)
    remove_withdrawn(ROOT)
    copy_tree(REPO / 'openwrt/overlay', ROOT)
    plugin = REPO / 'openwrt/luci-app-mu300'
    copy_tree(plugin / 'root', ROOT)
    # UMS9620 owners in the shared plugin: the SC27xx battery-history daemon
    # (U30 Pro's u30pro-battlog owns history) and the UMS9620 USB gadget/superspeed
    # helpers (UMS9632 has its own USB role owner).
    for name in UMS9620_PLUGIN_FILES:
        (ROOT / name).unlink()
        # Directories only these files created (udc hotplug, battery-history profile) go too.
        parent = (ROOT / name).parent
        while parent != ROOT and not any(parent.iterdir()):
            parent.rmdir()
            parent = parent.parent
    copy_tree(plugin / 'htdocs', ROOT / 'www')
    translations = ROOT / 'usr/lib/lua/luci/i18n'
    translations.mkdir(parents=True, exist_ok=True)
    for p in (plugin / 'lmo').glob('*.lmo'):
        shutil.copyfile(p, translations / p.name)
    copy_tree(TOP / 'devices/u30pro/overlay', ROOT)
    copy_tree(TOP / 'devices/f50pro/overlay', ROOT)
    # Both Pro products now use the same pre-CP entry, with separate mux maps.
    (ROOT/'usr/sbin/f50pro-sim-preinit').unlink(missing_ok=True)
    # Superseded by the LED owner's kernel link subscription, not a second
    # early hotplug refresh which races AP startup.
    (ROOT/'etc/hotplug.d/net/96-f50pro-leds').unlink(missing_ok=True)
    (ROOT/'etc/mu300/model').write_text(MODEL['id']+'\n')
    if not MODEL['screen']:
        (ROOT/'usr/share/luci/menu.d/u30pro-wallpaper.json').unlink(missing_ok=True)
    if MODEL['id']!='f50pro':
        (ROOT/'etc/modules.d/61-f50pro-leds').unlink(missing_ok=True)
    # Native screen extensions keep their public RPC/module names. Only their
    # persistent directory and hardware actions are adapted, not the protocol.
    native_files = {
        'ui/native-control/overlay/usr/share/u30pro/battery-log.uc':'usr/share/u30pro/battery-log.uc',
        'ui/native-control/overlay/usr/sbin/u30pro-battlog':'usr/sbin/u30pro-battlog',
        'ui/native-control/overlay/etc/init.d/u30pro-battlog':'etc/init.d/u30pro-battlog',

        'ui/native-control/overlay/usr/share/u30pro/wallpaper.uc':'usr/share/u30pro/wallpaper.uc',
        'ui/native-control/overlay/usr/libexec/rpcd/u30pro-wallpaper':'usr/libexec/rpcd/u30pro-wallpaper',
        'ui/native-control/overlay/usr/share/rpcd/acl.d/u30pro-wallpaper.json':'usr/share/rpcd/acl.d/u30pro-wallpaper.json',
        'ui/native-control/overlay/www/luci-static/resources/view/system/u30pro-wallpaper.js':'www/luci-static/resources/view/system/u30pro-wallpaper.js',
        'ui/native-control/overlay/www/luci-static/resources/u30pro/kit.js':'www/luci-static/resources/u30pro/kit.js',
        'ui/native-control/overlay/www/luci-static/resources/u30pro/kit.css':'www/luci-static/resources/u30pro/kit.css',
        'feed/packages/u30pro-feed-immortalwrt/files/etc/apk/keys/immortalwrt-25.12.pem':'etc/apk/keys/immortalwrt-25.12.pem',
        'feed/packages/u30pro-feed-immortalwrt/files/etc/apk/repositories.d/immortalwrt.list':'etc/apk/repositories.d/immortalwrt.list',
    }
    for source,destination in native_files.items():
        path=ROOT/destination;path.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(NATIVE/source,path)
        path.chmod(0o755 if path.read_bytes().startswith(b'#!') else 0o644)
    (ROOT/'etc/apk/keys/u30pro-feed.pem').unlink(missing_ok=True)
    (ROOT/'etc/apk/repositories.d/u30pro.list').unlink(missing_ok=True)
    # Shared modem service has one C transport and one ucode policy owner.
    transport = Path(LAYOUT['at_transport'])
    checker = importlib.util.spec_from_file_location('io_artifact', REPO / 'tools/atd-io/artifact.py')
    module = importlib.util.module_from_spec(checker)
    checker.loader.exec_module(module)
    module.check(transport)
    shutil.copyfile(transport, ROOT / 'opt/mu300/bin/mu300-atd-io')
    (ROOT / 'opt/mu300/bin/mu300-atd-io').chmod(0o755)
    runtime = json.loads((RUNTIME / 'runtime.json').read_text())
    runtime_builder = runpy.run_path(str(TOP/'tools/u30pro-runtime.py'))
    if set(runtime.get('files', {})) != set(runtime_builder['SOURCES']):
        raise ValueError('Hardware runtime helpers incomplete; run tools/u30pro-runtime.py')
    report = verified_kernel()
    for name, row in runtime['files'].items():
        path = RUNTIME / name
        if name in runtime_builder['KERNEL_LINKED_HELPERS'] and row['inputs'].get('kernel_release') != report['version']:
            raise ValueError('Boot helper kernel release mismatch; rebuild: ' + name)
        if digest(path) != row['sha256']:
            raise ValueError('Hardware runtime changed: ' + name)
        destination = ROOT / ('opt/u30pro/bin' if name == 'u30pro-panel' else 'opt/mu300/bin' if name == 'sml-voltage-check' else 'usr/sbin') / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, destination)
        destination.chmod(0o755)
    usb = NATIVE / 'ui/native-control/overlay/usr/sbin/u30pro-usb'
    shutil.copyfile(usb, ROOT / 'usr/sbin/u30pro-usb')
    (ROOT / 'usr/sbin/u30pro-usb').chmod(0o755)
    # Install exactly the modules selected by this kernel's modules.order.
    # Generic external-module ABI metadata only; no DSP/audio startup in firmware.
    abi = runpy.run_path(str(TOP/'tools/kernel-abi.py'))['receipt'](Path(LAYOUT['kernel_source']), KERNEL)
    (ROOT/'usr/share/mu300').mkdir(parents=True,exist_ok=True)
    (ROOT/'usr/share/mu300/kernel-abi.json').write_text(json.dumps(abi,sort_keys=True)+'\n')
    module_root = ROOT / 'lib/modules' / report['version']
    module_root.mkdir(parents=True, exist_ok=True)
    old_order=set((module_root/'modules.order').read_text().splitlines()) if (module_root/'modules.order').is_file() else set()
    seen = set()
    for name in (KERNEL / 'modules.order').read_text().splitlines():
        name = name.strip()
        # Linux 6.12 records composite .o names in modules.order; the loadable
        # artifact is .ko. Never ship intermediate relocation objects as modules.
        if name.endswith('.o'):
            (module_root / Path(name).name).unlink(missing_ok=True)
            name = name[:-2] + '.ko'
        if '..' in PurePosixPath(name).parts or name.startswith('/'):
            raise ValueError('Unsafe module output name')
        if Path(name).name in seen:
            raise ValueError('Flattened kernel module collision: '+name)
        seen.add(Path(name).name)
        metadata = subprocess.check_output(['modinfo','-F','vermagic',str(KERNEL/name)],text=True)
        if metadata.split()[0] != report['version']:
            raise ValueError('Kernel module vermagic mismatch: '+name)
        shutil.copyfile(KERNEL / name, module_root / Path(name).name)
    for name in ('modules.builtin', 'modules.builtin.modinfo'):
        shutil.copyfile(KERNEL / name, module_root / name)
    (module_root/'modules.order').write_text(''.join(name+'\n' for name in sorted(seen)))
    for name in old_order-seen:
        if Path(name).name!=name or not name.endswith('.ko'):
            raise ValueError('Invalid previously owned module name')
        (module_root/name).unlink(missing_ok=True)
    retire_module_roots(ROOT/'lib/modules', module_root, INPUTS['distribution_kernel'])
    # Firmware follows MU300's protected per-device vendor namespace. Keep the
    # hardware driver's original firmware path through a relative link only.
    link=ROOT/'odm/firmware/aic8800'
    link.parent.mkdir(parents=True, exist_ok=True)
    if link.is_symlink() and os.readlink(link) != '../../opt/mu300/vendor/u30pro/firmware/aic8800':
        raise ValueError('Prepared Pro root has unexpected AIC8800 link')
    if link.is_dir() and not link.is_symlink():
        raise ValueError('Prepared root contains an old device firmware stage; rebuild the owned root')
    if (ROOT/'opt/mu300/vendor/u30pro').exists():
        raise ValueError('Prepared root contains an old vendor stage; rebuild the owned root')
    if not link.is_symlink():link.symlink_to('../../opt/mu300/vendor/u30pro/firmware/aic8800')
    old=ROOT/'etc/u30pro/modem'
    if old.is_dir() and not old.is_symlink():shutil.rmtree(old)
    config = ROOT / 'etc/config/u30pro_native_control'
    config.write_text("config control 'settings'\n\toption home_short_action 'page-next'\n\toption home_long_action 'none'\n\toption wifi_admin '1'\n")
    (STAGE / 'state.json').write_text(json.dumps({'base': BASE_SHA, 'step': 'sources-installed'}))
    print('Shared UMS9632 sources installed for '+MODEL['label']+': ' + str(ROOT))


def refresh_sources():
    """Incrementally refresh the owned retained root after verified assembly."""
    sources(refresh=True)


def target(command):
    return subprocess.check_output(['docker', 'run', '--rm', '--platform', 'linux/arm64',
        '-v', str(ROOT) + ':/target', '--entrypoint', '/bin/sh',
        ROOT_IMAGE, '-ec', command], text=True)


def apply_alternatives(root):
    """Apply package-declared command priorities without running service scripts."""
    chosen={}
    for manifest in sorted((root/'lib/apk/packages').glob('*.alternatives')):
        for row in manifest.read_text().split():
            priority,link,destination=row.split(':',2)
            if not priority.isdigit() or any(not n.startswith('/') or '..' in PurePosixPath(n).parts for n in (link,destination)):
                raise ValueError('Invalid package alternative: '+str(manifest))
            previous=chosen.get(link)
            candidate=(int(priority),destination)
            if previous is None or candidate[0]>previous[0]:chosen[link]=candidate
            elif candidate[0]==previous[0] and candidate[1]!=previous[1]:
                raise ValueError('Conflicting package alternative: '+link)
    for link,(_,destination) in chosen.items():
        path=root/link.lstrip('/'); target=root/destination.lstrip('/')
        if not target.is_file():raise ValueError('Missing alternative target: '+destination)
        path.parent.mkdir(parents=True,exist_ok=True)
        if not path.parent.resolve().is_relative_to(root.resolve()):raise ValueError('Alternative escaped root: '+link)
        if path==target:raise ValueError('Self-referencing package alternative: '+link)
        path.unlink(missing_ok=True)
        path.symlink_to(os.path.relpath(target,path.parent))


def busybox_aliases(root, applets):
    bindir = root/'opt/mu300/busybox-bin'
    bindir.mkdir(parents=True, exist_ok=True)
    (root/'bin').mkdir(exist_ok=True)
    for applet in applets:
        if not re.fullmatch(r'[A-Za-z0-9_\[.\]-]+', applet) or applet in ('.','..'):
            raise ValueError('Invalid busybox applet')
        link = bindir/applet
        # This is the generated alias namespace, not package-owned /bin.
        # Retire a prior regular shim when the selected BusyBox now supplies it.
        if link.is_dir() and not link.is_symlink():
            raise ValueError('Unexpected directory in BusyBox aliases: '+applet)
        if link.exists() or link.is_symlink():
            link.unlink()
        link.symlink_to('../bin/busybox')
        if not any((root/folder/applet).exists() or (root/folder/applet).is_symlink()
                   for folder in ('bin','sbin','usr/bin','usr/sbin')):
            (root/'bin'/applet).symlink_to('/opt/mu300/bin/busybox')


def finish():
    owned()
    if json.loads((STAGE/'state.json').read_text())['step'] != 'sources-installed':
        raise ValueError('Apply current sources before root finalization')
    runpy.run_path(str(REPO/'tools/stage-ra-renew.py'))['stage'](ROOT)
    bb = ROOT / 'opt/mu300/bin/busybox'
    shutil.copyfile(LAYOUT['busybox'], bb); bb.chmod(0o755)
    applets = target('/target/opt/mu300/bin/busybox --list').splitlines()
    # mu300-ext (extension packages, docs/EXTENSIONS.zh-CN.md) unpacks with the unzip applet of this busybox
    if 'unzip' not in applets:raise ValueError('mu300-ext needs the unzip applet of /opt/mu300/bin/busybox')
    busybox_aliases(ROOT, applets)
    runpy.run_path(str(REPO/'tools/stage-ntp.py'))['stage'](ROOT)
    runpy.run_path(str(REPO/'tools/stage-fusion-update.py'))['stage'](ROOT, REPO/'installer/backend')
    runpy.run_path(str(REPO/'tools/stage-bluetooth.py'))['stage'](ROOT, 'u30pro-aic-uart',decoder_artifacts=LAYOUT['bluetooth_decoder'])
    etc = ROOT / 'etc/mu300'; etc.mkdir(exist_ok=True)
    if (etc/'model').read_text().strip()!=MODEL['id']:
        raise ValueError('Prepared root product differs; run sources for the selected profile first')
    # The hostname is the model's name, which lib/model-name.sh derives from /etc/mu300/model on the device; the package
    # must agree with it. No hotspot name or password is shipped: the installer imports Android's or supplies a generated
    # pair, and without either the first boot (openwrt-wifi-config) uses <ModelName>-<MAC4> and a random password.
    if MODEL['hostname'] != {'u30pro':'U30Pro','f50pro':'F50Pro'}[MODEL['id']]:
        raise ValueError('Product hostname differs from the model name used for the hotspot')
    (etc/'hotspot.conf').write_text('BAND=5\nCHANNEL=36\nCOUNTRY=CN\n')
    (etc/'default-boot').write_text('android\n')
    (ROOT/'etc/inittab').write_text('::sysinit:/etc/init.d/rcS S boot\n::shutdown:/etc/init.d/rcS K shutdown\nttyGS0::askfirst:/usr/libexec/login.sh\n')
    password = subprocess.check_output(['openssl','passwd','-6','-salt','u30pro','root'], text=True).strip()
    shadow = ROOT/'etc/shadow'
    shadow.write_text(re.sub(r'^root:[^:]*:', 'root:' + password + ':', shadow.read_text(), flags=re.M))
    shadow.chmod(0o600)
    defaults = ROOT/'etc/uci-defaults/99-u30pro'
    defaults.write_text(PLATFORM_DEFAULTS)
    defaults.chmod(0o755)
    target("zone=$(uci -c /target/etc/config show firewall | sed -n \"s/^firewall\\.\\([^.=]*\\)\\.name='wan'$/\\1/p\"); "
           "[ -n \"$zone\" ]; for n in wwan wwan6; do uci -c /target/etc/config -q del_list firewall.$zone.network=$n || true; "
           "uci -c /target/etc/config add_list firewall.$zone.network=$n; done; uci -c /target/etc/config commit firewall")
    # Explicit service ownership. Never enable old MU300 Android chroots,
    # SC2355 LED/key/audio/DWC3 handlers, nor the reference celld/atd.
    selected = ('boot','sysfixtime','system','sysctl','log','urandom_seed','urngd',
        'network','dnsmasq','odhcpd','firewall','dropbear','rpcd','uhttpd','wpad',
        'cron','sysntpd','done','umount','u30pro-watchdog','u30pro-factory','mu300-cpu-driver','mu300-vendor','mu300-hw',
        'mu300-atd','mu300-smsd','mu300-network-recovery','mu300-accounts','mu300-user-packages','mu300-extensions','ttyd',
        'mu300-ndp','mu300-charge','unisoc-battery','u30pro-charge-mode','u30pro-battlog','u30pro-panel','mu300-post','unisoc-modem-ui',
        'unisoc-cpu','unisoc-cpu-cores','unisoc-network-performance','unisoc-sms-forward',
        'unisoc-traffic','unisoc-wifi-sleep','unisoc-ttl','u30pro-nfc','unisoc-ra-renew',
        'dbus','bluetoothd','unisoc-bluetooth')
    rc = ROOT/'etc/rc.d'; rc.mkdir(exist_ok=True)
    # Both overlays are in every Pro root; a product enables its own services. The M3 Pro installs the U30 Pro
    # product, and its key service starts by the device's model label.
    own={'f50pro':('f50pro-leds','f50pro-led-ready','f50pro-buttons'),'u30pro':('m3pro-buttons',)}
    selected+=own.pop(MODEL['id'])
    for names in own.values():
        for name in names:
            for link in rc.glob('[SK][0-9][0-9]'+name):
                if link.is_symlink() and os.readlink(link)=='../init.d/'+name:link.unlink()
    if not MODEL['screen'] or not MODEL['battery']:
        disabled=set()
        if not MODEL['screen']: disabled.add('u30pro-panel')
        if not MODEL['battery']: disabled.update(('u30pro-battlog','mu300-charge','unisoc-battery','unisoc-wifi-sleep','u30pro-charge-mode'))
        selected=tuple(name for name in selected if name not in disabled)
        for service in disabled:
            for link in rc.glob('[SK][0-9][0-9]'+service):
                if link.is_symlink() and os.readlink(link)=='../init.d/'+service:
                    link.unlink()
    for name in ('S09mu300-vendor', 'S15mu300-wifi-client'):
        old=rc/name
        if old.is_symlink() and os.readlink(old)=='../init.d/'+name[3:]:old.unlink()
    for name in selected:
        enable_service(ROOT, name)
    apply_alternatives(ROOT)
    report = verified_kernel()
    subprocess.run(['depmod','-b',str(ROOT),'-F',str(KERNEL/'System.map'),report['version']],check=True)
    sys.path.insert(0,str(REPO/'installer'))
    theme=Path(LAYOUT['theme'])
    subprocess.run(['docker','run','--rm','--platform','linux/arm64','-v',str(ROOT)+':/target',
        '-v',str(theme)+':/theme.apk:ro','--entrypoint','/usr/bin/apk',
        ROOT_IMAGE,'--root','/target','--no-network','add','--allow-untrusted',
        '--scripts=no','--commit-hooks=no','/theme.apk'],check=True)
    target('ucode /target/usr/libexec/unisoc-modem/limit-wifi-widths /target')
    patched=STAGE/'shared-patches.json'
    applied=json.loads(patched.read_text()) if patched.is_file() else {}
    # Migrate the previous fixed-SIPA patch through the reviewed source transform.
    runpy.run_path(str(REPO/'tools/stage-flow-offload.py'))['stage'](ROOT)
    if applied.pop('fw4-sipa-offload.patch', None) is not None:
        patched.write_text(json.dumps(applied,indent=2)+'\n')
    runpy.run_path(str(TOP/'tools/stage-wifi-patches.py'))['stage'](ROOT,TOP/'openwrt/patches',patched)
    baseline=target('MU300_LIB=1; export MU300_LIB; . /target/opt/mu300/bin/mu300-update; upk_manual /target openwrt')
    if not baseline.strip():raise ValueError('Image package baseline is empty')
    (etc/'image-packages').write_text(baseline)
    (ROOT/'etc/.mu300-accounts-from-image').touch()
    # This native board does not use the SC2355 firmware-SAE bridge.
    bad = [p for p in ROOT.rglob('*') if p.is_file() and p.name in ('xray','sing-box','singbox','openvpn')]
    if bad: raise ValueError('Unexpected bundled VPN engine')
    (STAGE/'state.json').write_text(json.dumps({'base':BASE_SHA,'step':'root-ready'}))
    print(MODEL['label']+' root ready; shared modem/USB, screen='+str(MODEL['screen'])+', battery='+str(MODEL['battery']))


def canonical_boot():
    owned()
    check = runpy.run_path(str(TOP/'tools/u30pro-build.py'))
    check['check_sources']()
    _, paths = check['load_layout'](None, WORK)
    check['check_inputs'](paths)
    report = verified_kernel()
    image = KERNEL/'arch/arm64/boot/Image'
    wrapped = STAGE/'Image.wrapped'
    if wrapped.is_file():
        proof = json.loads(wrapped.with_suffix('.manifest.json').read_text())
        if proof['input_sha256'] != digest(image) or proof['output_sha256'] != digest(wrapped):
            raise ValueError('Wrapped Image is stale; inspect owned staging')
    else:
        subprocess.run([sys.executable,str(NATIVE/'kernel/ums9632/wrap_image.py'),
                        '--image',str(image),'--out',str(wrapped)],check=True)
    codec = runpy.run_path(str(REPO/'installer/runtime/boot-codec/boot.py'))
    builder = runpy.run_path(str(REPO/'boot/build-boot-image.py'))
    files = {}
    for name, path in {
        'init':TOP/'devices/u30pro/init', 'bin/busybox':Path(LAYOUT['busybox']),
        'etc/u30pro-boot-wait.sh':TOP/'devices/u30pro/boot-wait.sh',
        'etc/mu300-storage.sh':REPO/'rootfs/overlay/opt/mu300/lib/storage.sh',
        'usr/sbin/u30pro-nodes':RUNTIME/'u30pro-nodes',
        'usr/sbin/u30pro-usb':NATIVE/'ui/native-control/overlay/usr/sbin/u30pro-usb'}.items():
        files[name] = (path.read_bytes().replace(b'\r\n',b'\n') if name != 'bin/busybox' and path.read_bytes().startswith(b'#!') else path.read_bytes(), stat.S_IFREG|0o755)
    files['etc/mu300-model'] = ((MODEL['id']+'\n').encode(),stat.S_IFREG|0o644)
    ram = builder['lz4_legacy'](builder['cpio_archive']({'dev','proc','sys','run','tmp','disk','newroot'},files))
    (STAGE/'boot-components.bin').write_bytes(codec['generic_payload'](wrapped.read_bytes(), ram))
    print('Generic Pro boot components ready; the installer supplies target containers')


def root_archive_member(member):
    # A retained build root may have been used for isolated chroot tests.
    # Runtime state belongs to the next boot, never to a distributable image.
    parts = PurePosixPath(member.name).parts
    if len(parts) > 1 and parts[0] in ('tmp', 'run'):
        return None
    return member


def publish_archive(candidate, output):
    # the release check every model release passes: its description, no host program (G4)
    runpy.run_path(str(REPO/'tools/build-release.py'))['verify_archive'](candidate)
    sha = digest(candidate)
    os.link(candidate, output)
    checksum = Path(str(output)+'.sha256')
    created = False
    try:
        with checksum.open('x', encoding='ascii') as stream:
            created = True
            stream.write(sha+'  '+output.name+'\n')
    except OSError:
        if created:
            checksum.unlink(missing_ok=True)
        output.unlink()
        raise
    candidate.unlink()
    return sha


def package():
    owned()
    state = json.loads((STAGE/'state.json').read_text())
    if state.get('base') != BASE_SHA or state['step'] not in ('root-ready', 'packaged'):
        raise ValueError('Root is not finalized')
    check_dependencies()
    report = verified_kernel()
    release = runpy.run_path(str(REPO/'tools/release-identity.py'))['identify'](REPO,MODEL['id'],report['version'],openwrt=INPUTS['openwrt'])
    if state['step'] == 'packaged' and state.get('source_fingerprint') != release['source_fingerprint']:
        raise ValueError('Prepared root belongs to different sources; compile this profile first')
    package_root = STAGE/'package'
    if package_root.exists():
        raise ValueError('Package staging already exists; inspect it before clean-staging')
    # backend.package and archive_tools below
    sys.path.insert(0,str(REPO/'installer'))
    # No host program: the Fusion bundles carry the installers and ADB (G4, tools/fusion-host-set.py).
    canonical_boot()
    if (ROOT/'etc/mu300/model').read_text().strip()!=MODEL['id']:
        raise ValueError('Prepared root product differs from requested release')
    release['android_models']=MODEL['android_models']
    release['distribution'] = 'portable-installer'
    release['storage_layout'] = 'mu300root-container'
    release['hardware_reference'] = json.loads((TOP/'devices/u30pro/profile.json').read_text())['hardware_reference']['commit']
    (ROOT/'etc/mu300/release.json').write_text(json.dumps(release,indent=2)+'\n')
    (ROOT/'etc/mu300/image-version').write_text(release['image_version']+'\n')
    package_root.mkdir()
    # Only one root archive and one canonical boot in the distribution.
    with tarfile.open(package_root/'mu300-openwrt.tar.gz','w:gz',compresslevel=3,dereference=False) as archive:
        for path in sorted(ROOT.iterdir()): archive.add(path,arcname=path.name,filter=root_archive_member)
    # One canonical tar form for every image (names, member times, order), before any hash of it.
    canonical=runpy.run_path(str(REPO/'tools/rootfs-archive.py'))
    canonical['canonicalize'](package_root/'mu300-openwrt.tar.gz',canonical['source_epoch'](REPO))
    shutil.copyfile(STAGE/'boot-components.bin',package_root/'boot-components.bin')
    shutil.copyfile(LAYOUT['busybox'],package_root/'busybox')
    # module.prop and customize.sh are written below; switch.sh is the root command tools/android-linux-switch.sh
    files = {
        'switch.sh':REPO/'tools/android-linux-switch.sh',
        'bootchain.sh':REPO/'tools/android-bootchain.sh'}
    for name in ('android-install.sh','android-bootchain.sh','mu300-vendor-from-device.sh',
                 'tf-storage.sh','tf-stage.sh','tf-install-worker.sh'):
        files[name]=REPO/'tools'/name
    for name,path in files.items(): shutil.copyfile(path,package_root/name)
    shutil.copyfile(TOP/'devices/u30pro/modem-map.tsv',package_root/'u30pro-map.tsv')
    (package_root/'module.prop').write_text('id='+MODEL['id']+'_openwrt\nname='+MODEL['label']+' OpenWrt (desktop installer)\nversion='+release['image_version']+'\nversionCode='+str(release['build_epoch'])+'\nauthor=minikano\ndescription=Extract and use OpenWrt Installer; native boot containers generated per device\n')
    # A Magisk shell cannot construct U30 Pro's three boot containers. Do not
    # let the legacy MU300 single-boot worker flash an incomplete chain.
    (package_root/'customize.sh').write_text("#!/system/bin/sh\nabort '"+MODEL['label']+": extract ZIP and use OpenWrt Installer; direct Magisk flashing is not supported.'\n")
    runpy.run_path(str(REPO/'tools/tf-payload-manifest.py'))['manifest'](package_root)
    runpy.run_path(str(REPO/'desktop/package.py'))['assemble'](package_root,Path(LAYOUT['maintenance']),report['version'],platform='u30pro')
    (package_root/'desktop/release.json').write_text(json.dumps(release,indent=2)+'\n')
    (package_root/'START-HERE.md').write_text((TOP/'devices'/MODEL['id']/'START-HERE.md').read_text(),encoding='utf-8')
    shutil.copyfile(TOP/'docs/U30PRO-INSTALLER-20261102.zh-CN.md',
                    package_root/'docs/U30PRO-INSTALLER-20261102.zh-CN.md')
    shutil.copyfile(TOP/'docs/U30PRO-NFC-20261103.zh-CN.md',
                    package_root/'docs/U30PRO-NFC-20261103.zh-CN.md')
    # The U30 Pro data-roaming document keeps the shipped name.
    shutil.copyfile(TOP/'docs/U30PRO-DATA-ROAMING-20261103.zh-CN.md',
                    package_root/'docs/DATA-ROAMING-20261103.zh-CN.md')
    # EUICC, PRODUCT-FORM and INCOMING-CALL-ALERTS are shared; the screen document is this platform's.
    for doc in (REPO/'docs/EUICC.zh-CN.md', REPO/'docs/PRODUCT-FORM.zh-CN.md',
                REPO/'docs/INCOMING-CALL-ALERTS.zh-CN.md', TOP/'docs/U30PRO-SCREEN-DATA-SIM.zh-CN.md'):
        shutil.copyfile(doc, package_root/'docs'/doc.name)
    if MODEL['id'] == 'u30pro':
        shutil.copyfile(TOP/'docs/U30PRO-PD9-20261111.zh-CN.md',
                        package_root/'docs/U30PRO-PD9-20261111.zh-CN.md')
    shutil.copyfile(STAGE/'Image.manifest.json',package_root/'docs/KERNEL-WRAPPER.json')
    shutil.copyfile(KERNEL/'u30pro-build.json',package_root/'docs/KERNEL-BUILD.json')
    shutil.copyfile(RUNTIME/'runtime.json',package_root/'docs/HARDWARE-RUNTIME.json')
    manifest_path=package_root/'desktop/manifest.json'
    manifest=json.loads(manifest_path.read_text())
    manifest['product']=MODEL['id']
    manifest['android_models']=MODEL['android_models']
    for path in package_root.rglob('*'):
        if path.is_file() and path!=manifest_path:
            name=path.relative_to(package_root).as_posix()
            if name not in manifest['magisk']: manifest['desktop'][name]=digest(path)
    manifest_path.write_text(json.dumps(manifest,indent=2)+'\n')
    # The shared package checker must accept the assembled MU300-family layout.
    from backend.package import inspect_package
    inspect_package(package_root)
    output_dir=TOP/'release'; output_dir.mkdir(exist_ok=True)
    output=output_dir/(release['package_name']+'.zip')
    if output.exists(): raise ValueError('Existing release will not be overwritten')
    from archive_tools import write_member
    candidate=output.with_suffix('.zip.pending')
    with zipfile.ZipFile(candidate,'x',zipfile.ZIP_DEFLATED,compresslevel=3) as archive:
        for path in sorted(package_root.rglob('*')):
            if path.is_file():
                normalize_zip_timestamp(path)
                write_member(archive,path,path.relative_to(package_root).as_posix())
    sha = publish_archive(candidate, output)
    (STAGE/'state.json').write_text(json.dumps({'base':BASE_SHA, 'step':'packaged', 'release':str(output),
        'sha256':sha, 'source_fingerprint':release['source_fingerprint']}))
    if package_root.is_symlink() or package_root.resolve().parent != STAGE.resolve():
        raise ValueError('Package staging cleanup escaped its owner')
    shutil.rmtree(package_root)
    print(json.dumps({'release':str(output),'sha256':sha,'bytes':output.stat().st_size,'hardware_tested':False}))


def clean_staging():
    owned()
    path=STAGE/'package'
    if path.is_symlink() or path.resolve().parent!=STAGE.resolve():
        raise ValueError('Refusing unowned package staging')
    if path.exists():shutil.rmtree(path)
    for name in ('Image.wrapped','Image.manifest.json','boot-components.bin'):
        (STAGE/name).unlink(missing_ok=True)
    print('Removed owned package assembly staging only; prepared root, inputs and releases retained')


# What an earlier run of sources() leaves in a module root of our kernel: the modules its modules.order names, that
# list, the builtin lists, and what depmod writes next to them.
MODULE_ROOT_RECORDS = {'modules.order', 'modules.builtin', 'modules.builtin.modinfo', 'modules.alias',
                       'modules.alias.bin', 'modules.builtin.alias.bin', 'modules.builtin.bin', 'modules.dep',
                       'modules.dep.bin', 'modules.devname', 'modules.softdep', 'modules.symbols', 'modules.symbols.bin'}


def retire_module_roots(modules, current, distribution):
    """Leave only CURRENT under MODULES. The distribution's armsr modules are for another kernel build: keep the
    package metadata, never ship those .ko's. A module root of our own earlier kernel (a version change, e.g.
    6.18.54-u30pro-p1 after the move to 6.18.67) goes only if it holds nothing but what sources() wrote there;
    anything else stops the build."""
    for directory in modules.iterdir():
        if directory == current:
            continue
        if (directory.is_symlink() or not directory.is_dir()
                or directory.resolve().parent != modules.resolve()):
            raise ValueError('Unexpected module root')
        if directory.name == distribution:
            shutil.rmtree(directory)
            continue
        order = directory/'modules.order'
        if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+-u30pro-p1', directory.name) or not order.is_file():
            raise ValueError('Unregistered distribution module directory: '+directory.name)
        listed = {Path(name.strip()).name for name in order.read_text().splitlines() if name.strip()}
        stray = sorted(entry.name for entry in directory.iterdir()
                       if entry.is_symlink() or not entry.is_file()
                       or entry.name not in listed | MODULE_ROOT_RECORDS)
        if stray:
            raise ValueError('Earlier kernel module root holds files this tool did not write: '
                             + directory.name + ': ' + ' '.join(stray[:5]))
        shutil.rmtree(directory)


def rebuild_root():
    """Explicitly re-create this tool's disposable prepared root, not caches. Also the way on from a dependencies run
    that did not finish (CHANGING)."""
    owned()
    if not BASE.is_file() or digest(BASE) != BASE_SHA:
        raise ValueError('Verify the registered base before rebuilding the prepared root')
    state = json.loads((STAGE/'state.json').read_text())
    if state.get('base') != BASE_SHA or state.get('step') not in ('root-ready', 'packaged', CHANGING):
        raise ValueError('Inspect unfinished staging before rebuilding its root')
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        mount = Path(re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), line.split()[4]))
        if mount == STAGE or mount.is_relative_to(STAGE):
            raise ValueError('Unmount owned staging before rebuilding its root')
    shutil.rmtree(STAGE)
    bootstrap()


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('stage', choices=('bootstrap', 'dependencies', 'sources', 'refresh-sources', 'finish', 'canonical_boot', 'package','clean-staging','rebuild-root'))
    args = p.parse_args()
    if os.environ.get('U30PRO_BUILD_LOCKED') != '1':
        raise SystemExit('Use tools/build-release.py run')
    globals()[args.stage.replace('-','_')]()
