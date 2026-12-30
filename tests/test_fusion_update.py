"""fusion-update (the device's full-release updater) against a fixture device, with real signatures.

The fixture is a MU300 that a desktop installer set up: a stock Android boot in slot a, and in slot b a
Linux boot whose ramdisk is the generic segment, the device's Android runtime segment and the desktop
segment (built with the real codec and desktop/boot_image.py). Its OpenWrt holds the user state the
removed differential-OTA delivery tests protected (Wi-Fi, traffic ledgers, Bluetooth pairing, NFC and
button settings, accounts, user packages). Releases are signed with a test key by ssh-keygen.
"""
import base64
import functools
import hashlib
import http.server
import io
import json
import os
import re
from pathlib import Path
import runpy
import shutil
import socket
import stat
import struct
import subprocess
import tarfile
import threading
import time
import unittest
import zlib
from zipfile import ZipFile

from helpers import BIN, requires, ShellTest, TOP

CODEC = runpy.run_path(str(TOP / 'installer/runtime/boot-codec/boot.py'))
COMPONENTS = runpy.run_path(str(TOP / 'installer/backend/fusion_components.py'))
INDEX = runpy.run_path(str(TOP / 'installer/backend/fusion_index.py'))
STAGE = runpy.run_path(str(TOP / 'tools/stage-fusion-update.py'))['stage']
BUILDER = runpy.run_path(str(TOP / 'boot/build-boot-image.py'))
LIB_SOURCE = TOP / 'rootfs/overlay/opt/mu300/lib/fusion-update'
OLD, NEW = 'fusion-1.0.0', 'fusion-1.1.0'
BUILD = '-r20261210.120000-gabcdef12-s12345678'


def private(version):
    return version + BUILD


def release_record(version):
    return {'format': 1, 'profile': 'mu300', 'private_version': private(version),
            'image_version': 'mu300-' + private(version), 'kernel_release': '6.18.54'}


def stock_template():
    image = bytearray(64 << 20)
    image[:8] = b'ANDROID!'
    struct.pack_into('<II', image, 8, 4096, 4096)
    struct.pack_into('<I', image, 40, 4)
    image[64 << 19:(64 << 19) + 16] = b'ANDROID-AVB-DATA'
    image[-64:-60] = b'AVBf'
    struct.pack_into('>QQQ', image, len(image) - 52, 64 << 19, 64 << 19, 4096)
    return bytes(image)


def live(android_slot):
    block = bytearray(32)
    block[:4] = ('_' + android_slot).encode() + bytes(2)
    block[4:8] = b'BCAB'
    block[8:10] = b'\x01\x02'
    block[12], block[14] = (0x9f, 0x1e) if android_slot == 'a' else (0x1e, 0x9f)
    struct.pack_into('<I', block, 28, zlib.crc32(block[:28]))
    return bytes(block)


def tar_gz(files):
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode='w:gz') as archive:
        parents = sorted({str(p) for name in files for p in Path(name).parents if str(p) != '.'},
                         key=lambda n: (n.count('/'), n))
        for name in parents:
            item = tarfile.TarInfo(name); item.type = tarfile.DIRTYPE; item.mode = 0o755
            archive.addfile(item)
        for name, data in files.items():
            item = tarfile.TarInfo(name); item.size = len(data)
            item.mode = 0o755 if data.startswith(b'#!') else 0o644
            archive.addfile(item, io.BytesIO(data))
    return output.getvalue()


def image_files(version):
    """The new system image: program code the release changes, and its own defaults."""
    return {'sbin/init': b'#!/bin/sh\n# ' + version.encode() + b'\n',
            'etc/mu300/image-version': ('mu300-' + private(version) + '\n').encode(),
            'etc/mu300/release.json': json.dumps(release_record(version)).encode(),
            'etc/mu300/image-packages': b'base-files\nluci\n',
            'etc/config/network': b'image network defaults\n',
            'etc/config/wireless': b'image wireless defaults\n',
            'etc/config/sqm': b'a config file only the new image has\n',
            'etc/passwd': b'root:x:0:0:root:/root:/bin/ash\n',
            'etc/shadow': b'root:::0:99999:7:::\n',
            'etc/group': b'root:x:0:\n',
            'etc/init.d/unisoc-traffic': b'#!/bin/sh\n# traffic service ' + version.encode() + b'\n',
            'usr/libexec/unisoc-modem/traffic-policy': b'#!/bin/sh\n# policy code ' + version.encode() + b'\n',
            'opt/mu300/android/system/bin/cltest': b'image placeholder\n'}


def release_dir(path, version, kernel):
    """One model's release directory, as fusion_components.compose writes it."""
    desktop, assets = path / 'desktop', path / 'desktop/files/boot'
    (assets / 'repair/usr/sbin').mkdir(parents=True)
    (path / 'payload').mkdir()
    shutil.copyfile(TOP / 'installer/runtime/boot-codec/boot.py', desktop / 'boot-runtime.py')
    shutil.copyfile(TOP / 'desktop/boot_image.py', desktop / 'boot_image.py')
    shutil.copyfile(TOP / 'installer/backend/boot_payload.py', desktop / 'boot-payload.py')
    shutil.copyfile(TOP / 'boot/build-boot-image.py', assets / 'build-boot-image.py')
    (assets / 'original-init').write_text((TOP / 'boot/init').read_text(encoding='utf-8') + '\n# init of ' + version + '\n',
                                          encoding='utf-8')
    for name in ('storage.sh', 'storage-lib.sh', 'internal-ext4.sh', 'part-prepare.sh', 'part-progress.sh',
                 'install-part.sh', 'ext4-geometry.sh', 'mu300-gpt'):
        (assets / name).write_text(f'# {name} of {version}\n')
    tool = b'\x7fELF repair tool of ' + version.encode()
    (assets / 'repair/usr/sbin/e2fsck').write_bytes(tool)
    (assets / 'repair/manifest.json').write_text(json.dumps({'sha256': {'usr/sbin/e2fsck': hashlib.sha256(tool).hexdigest()}}))
    ram = CODEC['overlay']({'init': (b'#!/bin/sh\n# generic init ' + version.encode(), 0o100755),
                            'linux-modules/fixture.ko': (b'module of ' + version.encode(), 0o100644)})
    components = CODEC['generic_payload'](kernel, ram)
    (path / 'payload/boot-components.bin').write_bytes(components)
    (path / 'payload/mu300-openwrt.tar.gz').write_bytes(tar_gz(image_files(version)))
    (desktop / 'release.json').write_text(json.dumps(release_record(version)))
    (desktop / 'manifest.json').write_text(json.dumps({
        'format': 3, 'kernel': '6.18', 'boot_payload': {'format': 1, 'path': 'payload/boot-components.bin'},
        'magisk_layout': {'boot-components.bin': 'payload/boot-components.bin',
                          'mu300-openwrt.tar.gz': 'payload/mu300-openwrt.tar.gz'},
        'magisk': {'payload/boot-components.bin': hashlib.sha256(components).hexdigest()}, 'desktop': {}}))
    return path


def keygen(path):
    subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', 'test', '-f', str(path)],
                   check=True, stdin=subprocess.DEVNULL)
    return ' '.join(path.with_suffix('.pub').read_text().split()[:2])


def ssh_sign(key, namespace, target):
    subprocess.run(['ssh-keygen', '-q', '-Y', 'sign', '-f', str(key), '-n', namespace, str(target)],
                   check=True, stdin=subprocess.DEVNULL, capture_output=True)
    return target.with_name(target.name + '.sig').read_text()


class RangeHandler(http.server.SimpleHTTPRequestHandler):
    """A static server that answers "Range: bytes=N-" like GitHub's, so downloads can resume."""

    def log_message(self, *args):
        pass

    def do_GET(self):
        wanted = self.headers.get('Range', '')
        path = Path(self.translate_path(self.path))
        if not wanted.startswith('bytes=') or not path.is_file():
            return super().do_GET()
        start = int(wanted[6:].split('-')[0])
        data = path.read_bytes()
        if start >= len(data):
            self.send_response(416)
            self.send_header('Content-Range', f'bytes */{len(data)}')
            self.end_headers()
            return
        self.send_response(206)
        self.send_header('Content-Range', f'bytes {start}-{len(data) - 1}/{len(data)}')
        self.send_header('Content-Length', str(len(data) - start))
        self.end_headers()
        self.wfile.write(data[start:])


class GitHubHandler(RangeHandler):
    """Release downloads the way GitHub answers them: releases/latest/download/F redirects to
    releases/download/LATEST/F, which redirects to a signed release-assets address whose path does not name F; that
    address serves the site's TAG/F, ranges too, and answers 404 for anything else. (GitHub percent-encodes its
    query; this one also holds a '/', as a query may.) MOVED: other paths and the address each redirects to.
    /proxy/?url=PATH serves PATH, like a proxy that picks the file by its query. SEEN: the paths asked for."""
    latest = 'fusion-test'
    moved = {}
    seen = None

    def do_GET(self):
        self.seen.append(self.path)
        path = self.path.split('?', 1)[0]
        head, _, name = path.rpartition('/')
        if path in self.moved:
            return self.redirect(self.moved[path])
        if path == '/proxy/' and '?url=' in self.path:
            self.path = self.path.split('?url=', 1)[1]
            return super().do_GET()
        if head == '/releases/latest/download':
            return self.redirect(f'/releases/download/{self.latest}/{name}')
        if head.startswith('/releases/download/'):
            asset = (head.rsplit('/', 1)[1] + '/' + name).encode().hex()
            return self.redirect(f'/github-production-release-asset/1476333992/{asset}'
                                 f'?sp=r&rscd=attachment%3B+filename%3D{name}&sig=a/b%2Bc')
        if head == '/github-production-release-asset/1476333992':
            try:
                self.path = '/' + bytes.fromhex(name).decode()
            except ValueError:
                return self.send_error(404)
        return super().do_GET()

    def redirect(self, location):
        self.send_response(302)
        self.send_header('Location', location)
        self.send_header('Content-Length', '0')
        self.end_headers()


def start(test, handler):
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    test.addCleanup(server.server_close)
    test.addCleanup(server.shutdown)
    return f'http://127.0.0.1:{server.server_address[1]}'


def serve(test, directory):
    return start(test, functools.partial(RangeHandler, directory=str(directory))) + '/fusion-index.json'


def serve_github(test, site, latest='fusion-test', moved=None):
    """A GitHub-like release server for SITE (one directory per release tag): its address and the paths asked for."""
    seen = []
    handler = type('Releases', (GitHubHandler,), {'latest': latest, 'moved': moved or {}, 'seen': seen})
    return start(test, functools.partial(handler, directory=str(site))), seen


def bundle(path, release, version, key, sign=True):
    """A signed format 2 universal bundle whose three products use RELEASE's files."""
    components, files = {}, []
    for item in sorted(release.rglob('*')):
        if not item.is_file() or item.name == 'mu300-openwrt.tar.gz':
            continue
        data = item.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        components[digest] = data
        files.append({'path': item.relative_to(release).as_posix(), 'sha256': digest,
                      'mode': 0o755 if os.access(item, os.X_OK) and item.suffix == '.sh' else 0o644})
    rootfs = (release / 'payload/mu300-openwrt.tar.gz').read_bytes()
    root_digest = hashlib.sha256(rootfs).hexdigest()
    components[root_digest] = rootfs
    payloads = {profile: {'kernel_release': '6.18.54', 'image_version': profile + '-' + private(version),
                          'files': files, 'rootfs': {'sha256': root_digest, 'bytes': len(rootfs), 'parts': [root_digest]}}
                for profile in COMPONENTS['PROFILES']}
    catalog = {'format': 2, 'version': version, 'source_commit': 'a' * 40, 'installer_set': 'portable', 'adb': {},
               'components': {k: {'bytes': len(v)} for k, v in components.items()}, 'payloads': payloads}
    data = json.dumps(catalog, sort_keys=True).encode()
    catalog_file = path.with_suffix('.catalog.json')
    catalog_file.write_bytes(data)
    with ZipFile(path, 'x') as archive:
        archive.writestr(COMPONENTS['CATALOG'], data)
        for digest, content in components.items():
            archive.writestr(COMPONENTS['component'](digest), content)
        if sign:
            archive.writestr('fusion-bundle.json.sig', ssh_sign(key, 'mu300-fusion-bundle', catalog_file))
    return path, catalog


class Device(ShellTest):
    """A fixture device: root (block devices, /run, /etc/mu300), the Linux partition and the staged updater."""

    @classmethod
    def setUpClass(cls):
        if not shutil.which('ssh-keygen') or not shutil.which('python3'):
            raise unittest.SkipTest('needs OpenSSH ssh-keygen and python3')

    def setUp(self):
        super().setUp()
        self.key = self.tmp / 'release-key'
        public = keygen(self.key)
        self.signers = 'fusion-test namespaces="mu300-fusion-bundle,mu300-fusion-index" ' + public + '\n'
        self.root, self.disk = self.tmp / 'root', self.tmp / 'disk'
        self.lib = self.stage_updater()
        self.old_release = release_dir(self.tmp / 'old-release', OLD, b'OLD KERNEL ' * 100)
        self.new_release = release_dir(self.tmp / 'new-release', NEW, b'NEW KERNEL ' * 120)
        self.template = stock_template()
        self.installed_boot = self.install_boot()
        self.user = self.install_system()

    def stage_updater(self):
        image = self.tmp / 'image'
        shutil.copytree(LIB_SOURCE, image / 'opt/mu300/lib/fusion-update')
        (image / 'opt/mu300/bin').mkdir(parents=True)
        shutil.copyfile(BIN / 'fusion-update', image / 'opt/mu300/bin/fusion-update')
        STAGE(image, TOP / 'installer/backend')
        self.assertEqual(os.readlink(image / 'usr/bin/fusion-update'), '/opt/mu300/bin/fusion-update')
        lib = image / 'opt/mu300/lib/fusion-update'
        self.assertEqual((lib / 'fusion-signers').read_bytes(), (TOP / 'installer/backend/fusion-signers').read_bytes())
        (lib / 'fusion-signers').write_text(self.signers)
        return lib

    def install_boot(self):
        """What the desktop installer writes for an internal partition: generic + Android + desktop segments."""
        assets = self.old_release / 'desktop/files/boot'
        boot_image = runpy.run_path(str(TOP / 'desktop/boot_image.py'))
        builder = boot_image['builder_module'](assets)
        android = builder.lz4_literal(builder.cpio_archive(
            {'android/vendor/bin', 'android/dev/__properties__'},
            {'android/vendor/bin/modem_control': (b'device modem control', 0o100755),
             'android/dev/__properties__/property_info': (b'device properties', 0o100644)}))
        base = CODEC['generic_image'](self.template, (self.old_release / 'payload/boot-components.bin').read_bytes(), android)
        dirs, files = boot_image['desktop_files'](assets, 'part', 'a', identity='mmcblk0p71:fixture-identity')
        files.update(boot_image['control_files'](builder, live('a')))
        image = boot_image['append_segment'](base, builder.lz4_literal(builder.cpio_archive(dirs, files)))
        self.android_segment = android
        by_name = self.root / 'dev/block/by-name'
        by_name.mkdir(parents=True)
        (by_name / 'boot_a').write_bytes(self.template)
        (by_name / 'boot_b').write_bytes(image)
        (by_name / 'misc').write_bytes(bytes(4096))
        run = self.root / 'run/mu300'
        run.mkdir(parents=True)
        (run / 'linux-slot').write_text('b\n')
        (run / 'misc-bc-slot-b-trial.bin').write_bytes(files['etc/misc-bc-slot-b-trial.bin'][0])
        (self.root / 'etc/mu300').mkdir(parents=True)
        (self.root / 'etc/mu300/release.json').write_text(json.dumps(release_record(OLD)))
        return image

    def install_system(self):
        """The running OpenWrt with the user state an update must keep."""
        old = self.disk / 'openwrt'
        user = {
            'etc/config/wireless': b"config wifi-device 'radio0'\n option disabled '1'\n",
            'etc/config/network': b'user LAN and WAN\n',
            'etc/config/unisoc_modem': b'user radio permissions\n',
            'etc/config/u30pro_native_control': b'user wallpaper and button actions\n',
            'etc/config/mu300_nfc': b'user NFC settings\n',
            'etc/unisoc-modem/traffic/state.json': b'user accounting and billing cycle',
            'etc/unisoc-modem/traffic/policy.json': b'user quota and schedule',
            'etc/unisoc-modem/traffic/sim1/state.json': b'SIM 2 user records',
            'etc/bluetooth/AA:BB/CC:DD/info': b'paired device keys',
            'etc/unisoc-bluetooth/bridge.json': b'user bridge settings',
            'etc/dropbear/dropbear_ed25519_host_key': b'host key',
            'etc/crontabs/root': b'*/5 * * * * /root/check-link\n',
            'root/wallpaper.png': b'user wallpaper',
        }
        files = dict(user)
        files.update({
            'sbin/init': b'#!/bin/sh\n# ' + OLD.encode() + b'\n',
            'etc/mu300/image-version': ('mu300-' + private(OLD) + '\n').encode(),
            'etc/mu300/release.json': json.dumps(release_record(OLD)).encode(),
            'etc/mu300/image-packages': b'base-files\nluci\n',
            'etc/apk/world': b'base-files\nluci\nluci-app-extra\n',
            'etc/passwd': b'root:x:0:0:root:/root:/bin/ash\nkano:x:1000:1000::/home/kano:/bin/ash\n',
            'etc/shadow': b'root:$6$userhash:20000:0:99999:7:::\nkano:$6$kanohash:20000:0:99999:7:::\n',
            'etc/group': b'root:x:0:\nkano:x:1000:\n',
            'etc/unisoc-ota/journal.json': b'{"status":"complete"}',
            'usr/libexec/unisoc-modem/traffic-policy': b'#!/bin/sh\n# policy code ' + OLD.encode() + b'\n',
            'opt/mu300/android/system/bin/cltest': b'device runtime\n',
            'opt/mu300/android/vendor/bin/modem_control': b'device modem control',
            'lib/firmware/wcnmodem.bin': b'device firmware',
            'etc/init.d/unisoc-traffic': b'#!/bin/sh\n# traffic service old\n',
        })
        for name, data in files.items():
            path = old / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        (old / 'etc/rc.d').mkdir()
        (old / 'etc/rc.d/S95unisoc-traffic').symlink_to('../init.d/unisoc-traffic')
        (old / 'etc/rc.d/S06unisoc-ota').symlink_to('../init.d/unisoc-ota')
        return user

    def signed_bundle(self, version=NEW, release=None, sign=True, name=None):
        name = name or f'MU300-{version}-universal-portable.zip'
        path, catalog = bundle(self.tmp / name, release or self.new_release, version, self.key, sign=sign)
        return path, catalog

    def run_updater(self, code, shell=None, timeout=300, before='', **env):
        """CODE with fusion-update's functions loaded, as root would run them (no lock, no reboot); BEFORE runs
        first, in the caller's shell (the web backend's umask)."""
        shell = shell or next((s for s in self.shells if s[0] == 'busybox'), self.shells[0])
        prelude = (f'{before}FUSION_UPDATE_SOURCED=1 . "{BIN}/fusion-update"; '
                   'next_boot_trial() { echo armed >> "$STUBLOG/trial"; }; sync() { :; }; reboot() { echo reboot >> "$STUBLOG/reboot"; }; ')
        environment = self.env(MU300_DISK=self.disk, FUSION_ROOT=self.root, FUSION_UPDATE_LIB=self.lib, MU300_BIN=BIN,
                               MU300_SYSROOT=self.root,
                               # a check also looks at the other source: never at the real one from here
                               **{'FUSION_UPDATE_SOURCE': 'http://127.0.0.1:9/fusion-index.json',
                                  'FUSION_EXTENSIONS_SOURCE': 'http://127.0.0.1:9/fusion-extensions.json', **env})
        return subprocess.run(shell + ['-c', prelude + code], capture_output=True, text=True, env=environment,
                              timeout=timeout)

    def helper(self, *args):
        return subprocess.run(['python3', str(self.lib / 'fusion_update.py'), '--root', str(self.root), *args],
                              capture_output=True, text=True, timeout=300)

    def status(self):
        return json.loads((self.disk / '.fusion-update/status.json').read_text())

    def boot(self):
        return (self.root / 'dev/block/by-name/boot_b').read_bytes()


class BootBuild(Device):
    def test_new_boot_keeps_android_runtime_and_installation_and_takes_the_release(self):
        state = self.tmp / 'state'
        result = self.helper('boot-prepare', '--release', str(self.new_release), '--state', str(state))
        self.assertEqual(result.returncode, 0, result.stderr)
        plan = json.loads(result.stdout)
        self.assertEqual((plan['linux_slot'], plan['mode'], plan['android_entries']), ('b', 'part', 7))  # 2 files, 5 directories
        image = (state / 'boot/boot.new.img').read_bytes()
        self.assertEqual((state / 'boot/boot.previous.img').read_bytes(), self.installed_boot)
        self.assertEqual((plan['kind'], [row['device'] for row in plan['images']]), ('generic', ['boot_b']))
        self.assertEqual(plan['android_segment_sha256'], hashlib.sha256(self.android_segment).hexdigest())
        self.assertIn(self.android_segment, image)
        # The release's kernel and generic segment, the template's header and AVB data, the Linux sentinel.
        kernel = CODEC['generic_parts']((self.new_release / 'payload/boot-components.bin').read_bytes())[0]
        self.assertEqual(image[4096:4096 + len(kernel)], kernel)
        self.assertEqual(image[44:55], b'loglevel=5\0')
        self.assertIn(b'ANDROID-AVB-DATA', image)
        CODEC['layout'](image, 'mu300')
        wanted = lambda n: n in ('init', 'etc/mu300-desktop-root-mode', 'etc/mu300-desktop-identity',
                                 'etc/misc-bc-slot-a.bin', 'etc/misc-bc-slot-b-trial.bin', 'repair/usr/sbin/e2fsck',
                                 'android/vendor/bin/modem_control', 'linux-modules/fixture.ko')
        old, new = CODEC['metadata'](self.installed_boot, 'mu300', wanted), CODEC['metadata'](image, 'mu300', wanted)
        for name in ('etc/mu300-desktop-root-mode', 'etc/mu300-desktop-identity', 'etc/misc-bc-slot-a.bin',
                     'etc/misc-bc-slot-b-trial.bin', 'android/vendor/bin/modem_control'):
            self.assertEqual(new[name], old[name], name)
        self.assertIn(b'# init of ' + NEW.encode(), new['init'][0])
        self.assertIn(b'. /etc/mu300-desktop-storage.sh', new['init'][0])
        self.assertIn(b'repair tool of ' + NEW.encode(), new['repair/usr/sbin/e2fsck'][0])
        self.assertEqual(new['linux-modules/fixture.ko'][0], b'module of ' + NEW.encode())
        # The image ends well before the persistent diagnostics at 48 MiB.
        self.assertLess(plan['image_end'], 48 << 20)

    def test_unclear_android_segment_or_unfinished_installation_writes_nothing(self):
        boot_image = runpy.run_path(str(TOP / 'desktop/boot_image.py'))
        builder = boot_image['builder_module'](self.old_release / 'desktop/files/boot')
        second = builder.lz4_literal(builder.cpio_archive(set(), {'android/other': (b'x', 0o100644)}))
        mixed = builder.lz4_literal(builder.cpio_archive(set(), {'etc/x': (b'x', 0o100644)}))
        cases = {'two android segments': boot_image['append_segment'](self.installed_boot, second),
                 'stock boot in the Linux slot': self.template}
        dirs, files = boot_image['desktop_files'](self.old_release / 'desktop/files/boot', 'install-part', 'a')
        files.update(boot_image['control_files'](builder, live('a')))
        cases['installation not finished'] = boot_image['append_segment'](
            CODEC['generic_image'](self.template, (self.old_release / 'payload/boot-components.bin').read_bytes(),
                                   self.android_segment), builder.lz4_literal(builder.cpio_archive(dirs, files)))
        cases['no android segment'] = boot_image['append_segment'](
            CODEC['generic_image'](self.template, (self.old_release / 'payload/boot-components.bin').read_bytes(), mixed),
            builder.lz4_literal(builder.cpio_archive(*boot_image['desktop_files'](
                self.old_release / 'desktop/files/boot', 'part', 'a'))))
        messages = {'two android segments': 'Android runtime segment', 'stock boot in the Linux slot': 'installed Linux boot',
                    'installation not finished': 'install-part', 'no android segment': 'Android runtime segment'}
        for case, image in cases.items():
            with self.subTest(case=case):
                (self.root / 'dev/block/by-name/boot_b').write_bytes(image)
                state = self.tmp / ('state-' + case.replace(' ', '-'))
                result = self.helper('boot-prepare', '--release', str(self.new_release), '--state', str(state))
                self.assertEqual(result.returncode, 1)
                self.assertIn(messages[case], result.stderr)
                self.assertFalse((state / 'boot').exists())
        (self.root / 'dev/block/by-name/boot_b').write_bytes(self.installed_boot)
        (self.root / 'dev/block/by-name/boot_a').write_bytes(self.installed_boot)
        result = self.helper('boot-prepare', '--release', str(self.new_release), '--state', str(self.tmp / 'template'))
        self.assertEqual(result.returncode, 1)
        self.assertIn('not the stock Android boot', result.stderr)

    def test_boot_write_reads_back_and_refuses_a_changed_partition(self):
        state = self.tmp / 'state'
        self.assertEqual(self.helper('boot-prepare', '--release', str(self.new_release), '--state', str(state)).returncode, 0)
        result = self.helper('boot-write', '--state', str(state))
        self.assertEqual(result.returncode, 0, result.stderr)
        written = self.boot()
        new = (state / 'boot/boot.new.img').read_bytes()
        self.assertEqual(written[:48 << 20], new[:48 << 20])
        self.assertEqual(written[-64:], new[-64:])
        result = self.helper('boot-write', '--state', str(state), '--image', 'previous')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.boot(), self.installed_boot)
        device = self.root / 'dev/block/by-name/boot_b'
        device.write_bytes(self.installed_boot[:-1] + b'\x01')
        result = self.helper('boot-write', '--state', str(state))
        self.assertEqual(result.returncode, 1)
        self.assertIn('changed since the boot was prepared', result.stderr)


class Releases(Device):
    def test_signed_newer_bundle_only(self):
        path, _ = self.signed_bundle()
        result = self.helper('verify-bundle', str(path))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['version'], NEW)
        unsigned, _ = self.signed_bundle(sign=False, name='unsigned.zip')
        same, _ = self.signed_bundle(OLD, name='same.zip')
        older, _ = self.signed_bundle('fusion-0.9.0', name='older.zip')
        for case, bad, message in (('unsigned', unsigned, 'not signed'), ('same', same, 'not newer'),
                                   ('older', older, 'not newer')):
            with self.subTest(case=case):
                result = self.helper('verify-bundle', str(bad))
                self.assertEqual(result.returncode, 1)
                self.assertIn(message, result.stderr)
        (self.lib / 'fusion-signers').write_text(self.signers.replace('fusion-test', 'other').replace('AAAA', 'BBBB', 1))
        result = self.helper('verify-bundle', str(path))
        self.assertEqual(result.returncode, 1)

    def test_index_must_be_signed_for_the_index_namespace(self):
        path, catalog = self.signed_bundle()
        data = INDEX['build'](catalog, path.name, path.stat().st_size, hashlib.sha256(path.read_bytes()).hexdigest(),
                              {'zh': '测试说明', 'en': 'test notes'}, '2026-12-10')
        index = self.tmp / 'fusion-index.json'
        index.write_bytes(data)
        ssh_sign(self.key, 'mu300-fusion-bundle', index)
        result = self.helper('verify-index', str(index), str(index) + '.sig')
        self.assertEqual(result.returncode, 1)
        self.assertIn('another purpose', result.stderr)
        Path(str(index) + '.sig').unlink()
        ssh_sign(self.key, 'mu300-fusion-index', index)
        result = self.helper('verify-index', str(index), str(index) + '.sig')
        self.assertEqual(result.returncode, 0, result.stderr)
        checked = json.loads(result.stdout)
        self.assertEqual((checked['version'], checked['installed'], checked['newer']), (NEW, OLD, True))
        self.assertEqual(checked['notes']['zh'], '测试说明')


class Update(Device):
    def assert_updated(self):
        new, kept = self.disk / 'openwrt', self.disk / 'openwrt.old'
        for name, data in image_files(NEW).items():
            if name.startswith('etc/config/') or name in ('etc/passwd', 'etc/shadow', 'etc/group'):
                continue
            self.assertEqual((new / name).read_bytes(), data, name)
        for name, data in self.user.items():
            self.assertEqual((new / name).read_bytes(), data, name)
        # a config file only the new image has is added; device vendor files the image lacks come over
        # (mu300-update's rule: an image file of the same name stays)
        self.assertEqual((new / 'etc/config/sqm').read_bytes(), image_files(NEW)['etc/config/sqm'])
        self.assertEqual((new / 'opt/mu300/android/vendor/bin/modem_control').read_bytes(), b'device modem control')
        self.assertEqual((new / 'lib/firmware/wcnmodem.bin').read_bytes(), b'device firmware')
        # accounts and the user's package come back; the removed OTA plugin's state and service do not
        self.assertIn(b'kano:$6$kanohash', (new / 'etc/shadow').read_bytes())
        self.assertIn(b'root:$6$userhash', (new / 'etc/shadow').read_bytes())
        self.assertEqual((new / 'etc/mu300/user-packages/wanted').read_text().split(), ['luci-app-extra'])
        self.assertFalse((new / 'etc/unisoc-ota').exists())
        self.assertTrue((new / 'etc/rc.d/S95unisoc-traffic').is_symlink())
        self.assertFalse((new / 'etc/rc.d/S06unisoc-ota').is_symlink())
        self.assertEqual((new / 'etc/mu300/release.json').read_bytes(), image_files(NEW)['etc/mu300/release.json'])
        self.assertTrue((kept / 'etc/unisoc-ota/journal.json').is_file())
        state = self.disk / '.fusion-update'
        self.assertEqual(self.boot()[:48 << 20], (state / 'rollback/boot.new.img').read_bytes()[:48 << 20])
        self.assertEqual((state / 'rollback/boot.previous.img').read_bytes(), self.installed_boot)
        status = self.status()
        self.assertEqual((status['operation'], status['stage'], status['result'], status['version']),
                         ('apply', 'installed', 'done', NEW))
        self.assertEqual((self.tmp / 'trial').read_text(), 'armed\n')

    def test_apply_bundle_then_rollback(self):
        path, _ = self.signed_bundle()
        result = self.run_updater(f'OPERATION=apply; apply --bundle "{path}"')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_updated()
        self.assertFalse((self.tmp / 'reboot').exists())
        # applying it again: the installed version is not older
        (self.root / 'etc/mu300/release.json').write_text(json.dumps(release_record(NEW)))
        again = self.run_updater(f'OPERATION=apply; apply --bundle "{path}"')
        self.assertNotEqual(again.returncode, 0)
        self.assertIn('not newer', again.stderr)
        device = self.root / 'dev/block/by-name/boot_b'
        with device.open('r+b') as stream:
            stream.seek(50 << 20); stream.write(b'persistent init log of the new boot')
        result = self.run_updater('OPERATION=rollback; rollback --reboot')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.boot()[:48 << 20], self.installed_boot[:48 << 20])
        self.assertEqual((self.disk / 'openwrt/sbin/init').read_bytes(), b'#!/bin/sh\n# ' + OLD.encode() + b'\n')
        self.assertFalse((self.disk / 'openwrt.old').exists())
        self.assertFalse((self.disk / 'openwrt.broken').exists())
        self.assertFalse((self.disk / '.fusion-update/rollback').exists())
        self.assertEqual(self.status()['stage'], 'rolled-back')
        self.assertEqual((self.tmp / 'reboot').read_text(), 'reboot\n')
        result = self.run_updater('OPERATION=rollback; rollback')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('no previous version', result.stderr)

    # the running system is the installed one, on the kernel of the release before
    ON_OLD_KERNEL = 'is_root() { [ "$1" = "$DISK/openwrt" ]; }; uname() { echo 6.18.67; }; '

    def bundle_with_a_new_kernel(self):
        """The installed system still has the modules of an earlier kernel; the release brings those of its own."""
        for name, data in (('6.18.54/wifi.ko', b'earlier'), ('6.18.67/wifi.ko', b'running'), ('6.18.67/own.ko', b'own')):
            path = self.disk / 'openwrt/lib/modules' / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        (self.new_release / 'payload/mu300-openwrt.tar.gz').write_bytes(
            tar_gz({**image_files(NEW), 'lib/modules/6.18.71/wifi.ko': b'image'}))
        return self.signed_bundle()[0]

    def modules(self, system):
        top = self.disk / system / 'lib/modules'
        return {str(p.relative_to(top)): p.read_bytes() for p in top.rglob('*') if p.is_file()}

    def test_modules_of_earlier_kernels_stay_behind_and_a_rollback_has_them(self):
        path = self.bundle_with_a_new_kernel()
        had = self.modules('openwrt')
        result = self.run_updater(self.ON_OLD_KERNEL + f'OPERATION=apply; apply --bundle "{path}"')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_updated()
        self.assertEqual(self.modules('openwrt'),
                         {'6.18.71/wifi.ko': b'image', '6.18.67/wifi.ko': b'running', '6.18.67/own.ko': b'own'})
        self.assertEqual(self.modules('openwrt.old'), had)
        result = self.run_updater('OPERATION=rollback; rollback')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.modules('openwrt'), had)
        self.assertEqual(self.boot()[:48 << 20], self.installed_boot[:48 << 20])

    def test_a_system_cut_off_from_its_own_boot_has_the_modules_of_the_kernel_that_starts(self):
        # power lost between the switch and the boot, in an update and in a rollback: the old kernel starts the new
        # system. Without its modules there is no Wi-Fi and no modem.
        path = self.bundle_with_a_new_kernel()
        result = self.run_updater(self.ON_OLD_KERNEL + 'py() { case $1 in boot-write) exit 99 ;; esac; '
                                  'python3 "$LIB/fusion_update.py" --root "$ROOT" "$@"; }; '
                                  f'OPERATION=apply; apply --bundle "{path}"')
        self.assertEqual(result.returncode, 99, result.stdout + result.stderr)
        self.assertEqual(self.boot(), self.installed_boot)
        self.assertEqual((self.disk / 'openwrt/sbin/init').read_bytes(), image_files(NEW)['sbin/init'])
        self.assertEqual(self.modules('openwrt').get('6.18.67/wifi.ko'), b'running')

        shutil.rmtree(self.disk / 'openwrt')
        (self.disk / 'openwrt.old').rename(self.disk / 'openwrt')
        result = self.run_updater(self.ON_OLD_KERNEL + f'OPERATION=apply; apply --bundle "{path}"')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        result = self.run_updater('mv() { case "$*" in *openwrt.broken*) exit 99 ;; esac; command mv "$@"; }; '
                                  'OPERATION=rollback; rollback')
        self.assertEqual(result.returncode, 99, result.stdout + result.stderr)
        self.assertEqual(self.boot()[:48 << 20], self.installed_boot[:48 << 20])
        self.assertEqual((self.disk / 'openwrt/sbin/init').read_bytes(), image_files(NEW)['sbin/init'])
        self.assertEqual(self.modules('openwrt').get('6.18.67/wifi.ko'), b'running')

    def test_an_uploaded_release_is_checked_then_installed_and_deleted(self):
        # the System update page uploads a release to one file; inspect-file checks it, apply-file installs it
        state = self.disk / '.fusion-update'
        state.mkdir(parents=True, exist_ok=True)
        path, _ = self.signed_bundle()
        upload = state / 'upload-system.zip'
        shutil.copyfile(path, upload)
        result = self.run_updater(f'OPERATION=inspect-file; inspect_release_file "{upload}"')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        info = json.loads((state / 'upload.json').read_text(encoding='utf-8'))
        self.assertEqual((info['version'], info['installed'], info['file']['bytes'], info['file']['name']),
                         (NEW, OLD, upload.stat().st_size, 'upload-system.zip'))
        self.assertEqual(info['file']['mtime'], int(upload.stat().st_mtime))
        status = self.status()
        self.assertEqual((status['stage'], status['result']), ('inspected', 'done'))
        self.assertEqual(status['message_zh'], f'upload-system.zip 已通过校验：可以安装 {NEW}')
        result = self.run_updater(f'OPERATION=apply-file; trap finish EXIT; apply_release_file "{upload}"')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        status = self.status()
        self.assertEqual((status['operation'], status['stage'], status['result'], status['version']),
                         ('apply-file', 'installed', 'done', NEW))
        self.assertEqual((self.disk / 'openwrt/etc/mu300/release.json').read_bytes(),
                         image_files(NEW)['etc/mu300/release.json'])
        self.assertFalse(upload.exists())
        self.assertFalse((state / 'upload.json').exists())

    def test_an_uploaded_file_that_is_not_a_newer_signed_release_is_deleted(self):
        state = self.disk / '.fusion-update'
        state.mkdir(parents=True, exist_ok=True)
        upload = state / 'upload-system.zip'
        for case, sign, version, zh in (('unsigned', False, NEW, '没有签名'),
                                        ('same', True, OLD, '版本不比已安装的新（旧版本只能通过回退安装）')):
            with self.subTest(case=case):
                path, _ = self.signed_bundle(version, sign=sign, name=case + '.zip')
                shutil.copyfile(path, upload)
                result = self.run_updater(f'OPERATION=inspect-file; inspect_release_file "{upload}"')
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(upload.exists())
                self.assertFalse((state / 'upload.json').exists())
                status = self.status()
                self.assertEqual(status['result'], 'failed')
                self.assertIn('is not a signed, newer Fusion release for this device; it was deleted', status['message'])
                self.assertEqual(status['message_zh'],
                                 f'upload-system.zip 不是适合本机的、更新的签名 Fusion 发行包，已删除：{zh}')
        # installing a file that fails its check deletes it as well
        path, _ = self.signed_bundle(sign=False, name='unsigned-again.zip')
        shutil.copyfile(path, upload)
        result = self.run_updater(f'OPERATION=apply-file; trap finish EXIT; apply_release_file "{upload}"')
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(upload.exists())
        self.assertEqual((self.disk / 'openwrt/etc/mu300/release.json').read_text(), json.dumps(release_record(OLD)))

    def test_apply_started_with_umask_077_makes_the_new_system_like_the_image(self):
        # the web pages' backend (rpcd) starts fusion-update with umask 077; the new root came out 0700 and the
        # U30 Air's first boot of the new system stopped before any service (ubusd runs as user ubus)
        path, _ = self.signed_bundle()
        result = self.run_updater(f'OPERATION=apply; apply --bundle "{path}"', before='umask 077; ')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_updated()
        new = self.disk / 'openwrt'
        self.assertEqual(new.stat().st_mode & 0o777, 0o755)
        private = [str(p.relative_to(new)) for p in [new, *new.rglob('*')]
                   if p.is_dir() and not p.is_symlink() and (p.stat().st_mode & 0o077) == 0]
        self.assertEqual(private, [])
        self.assertEqual((self.disk / '.fusion-update/status.json').stat().st_mode & 0o777, 0o644)

    def test_failed_boot_write_restores_the_previous_system_and_boot(self):
        path, _ = self.signed_bundle()
        fail_write = ('py() { case "$*" in *"boot-write"*"--image new"*) '
                      'python3 "$LIB/fusion_update.py" --root "$ROOT" boot-write --state "$STATE" --image new >/dev/null; '
                      'printf "half" | dd of="$FUSION_ROOT/dev/block/by-name/boot_b" bs=1 seek=4096 conv=notrunc 2>/dev/null; return 1 ;; '
                      'esac; python3 "$LIB/fusion_update.py" --root "$ROOT" "$@"; }; ')
        result = self.run_updater(fail_write + f'OPERATION=apply; apply --bundle "{path}"')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('previous system and boot were restored', result.stderr)
        self.assertEqual(self.boot()[:48 << 20], self.installed_boot[:48 << 20])
        self.assertEqual((self.disk / 'openwrt/sbin/init').read_bytes(), b'#!/bin/sh\n# ' + OLD.encode() + b'\n')
        self.assertFalse((self.disk / 'openwrt.old').exists())
        self.assertEqual(self.status()['result'], 'failed')
        self.assertFalse((self.tmp / 'trial').exists())

    def test_check_and_download_over_http_then_apply(self):
        if not shutil.which('curl'):
            self.skipTest('needs curl')
        site = self.tmp / 'site'
        site.mkdir()
        path, catalog = self.signed_bundle()
        shutil.move(str(path), site / path.name)
        data = INDEX['build'](catalog, path.name, (site / path.name).stat().st_size,
                              hashlib.sha256((site / path.name).read_bytes()).hexdigest(),
                              {'zh': '说明', 'en': 'notes'}, '2026-12-10')
        (site / 'fusion-index.json').write_bytes(data)
        ssh_sign(self.key, 'mu300-fusion-index', site / 'fusion-index.json')
        source = serve(self, site)
        result = self.run_updater(f'OPERATION=check; check "{source}"')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f'available {NEW}', result.stdout)
        self.assertEqual(self.status()['stage'], 'checked')
        # a partial earlier download is continued, and a bad copy is deleted rather than installed
        partial = self.disk / '.fusion-update/download'
        partial.mkdir()
        (partial / (path.name + '.part')).write_bytes((site / path.name).read_bytes()[:1000])
        result = self.run_updater('OPERATION=download; download')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((partial / path.name).read_bytes(), (site / path.name).read_bytes())
        result = self.run_updater('OPERATION=apply; apply')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_updated()
        self.assertFalse((self.disk / '.fusion-update/download').exists())

    def test_check_and_download_through_githubs_redirects(self):
        # GitHub answers latest/download with the release's address and that with a signed release-assets address in
        # a directory of its own; the device kept that directory, and every bundle download failed there (U30 Air,
        # fusion-1.3.1, the System update page). The bundle and the signature come from the release instead.
        if not shutil.which('curl'):
            self.skipTest('needs curl')
        site = self.tmp / 'site'
        (site / 'fusion-test').mkdir(parents=True)
        path, catalog = self.signed_bundle()
        data = path.read_bytes()
        shutil.move(str(path), site / 'fusion-test' / path.name)
        (site / 'fusion-test/fusion-index.json').write_bytes(INDEX['build'](
            catalog, path.name, len(data), hashlib.sha256(data).hexdigest(), {'zh': '说明', 'en': 'notes'}, '2026-12-10'))
        ssh_sign(self.key, 'mu300-fusion-index', site / 'fusion-test/fusion-index.json')
        address, seen = serve_github(self, site)
        result = self.run_updater(f'OPERATION=check; check "{address}/releases/latest/download/fusion-index.json"')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f'available {NEW}', result.stdout)
        index = self.disk / '.fusion-update/index'
        self.assertEqual((index / 'published').read_text(), f'{address}/releases/download/fusion-test\n')
        # the signature of the release the index came from, not of whatever latest is a moment later
        self.assertIn('/releases/download/fusion-test/fusion-index.json.sig', seen)
        self.assertNotIn('/releases/latest/download/fusion-index.json.sig', seen)
        # an index checked by fusion-1.3.1 or earlier kept only their `base`: it is checked again, not trusted
        published = (index / 'published').read_text()
        (index / 'published').unlink()
        (index / 'base').write_text(f'{address}/github-production-release-asset/1476333992\n')
        asked = len(seen)
        result = self.run_updater('OPERATION=download; download')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('run fusion-update check first', result.stderr)
        self.assertEqual(len(seen), asked)
        (index / 'published').write_text(published)
        # a partial download continues through the redirect
        partial = self.disk / '.fusion-update/download'
        partial.mkdir()
        (partial / (path.name + '.part')).write_bytes(data[:1000])
        result = self.run_updater('OPERATION=download; download')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((partial / path.name).read_bytes(), data)
        self.assertIn(f'/releases/download/fusion-test/{path.name}', seen)

    def test_tampered_download_is_deleted(self):
        if not shutil.which('curl'):
            self.skipTest('needs curl')
        site = self.tmp / 'site'
        site.mkdir()
        path, catalog = self.signed_bundle()
        good = path.read_bytes()
        data = INDEX['build'](catalog, path.name, len(good), hashlib.sha256(good).hexdigest(),
                              {'zh': '说明', 'en': 'notes'}, '2026-12-10')
        (site / 'fusion-index.json').write_bytes(data)
        ssh_sign(self.key, 'mu300-fusion-index', site / 'fusion-index.json')
        (site / path.name).write_bytes(good[:-1] + bytes([good[-1] ^ 1]))
        source = serve(self, site)
        self.assertEqual(self.run_updater(f'OPERATION=check; check "{source}"').returncode, 0)
        result = self.run_updater('OPERATION=download; download')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('failed verification', result.stderr)
        self.assertFalse((self.disk / '.fusion-update/download' / path.name).exists())
        self.assertEqual(self.status()['result'], 'failed')


def framed(payload, size):
    payload += bytes(-len(payload) % 4096)
    metadata = b'AVB0' + bytes(252)
    footer = struct.pack('>4sIIQQQ28s', b'AVBf', 1, 0, len(payload), len(payload), len(metadata), bytes(28))
    return payload + metadata + bytes(size - len(payload) - len(metadata) - 64) + footer


def android_boot(kernel, ram, size):
    header = bytearray(4096)
    header[:8] = b'ANDROID!'
    struct.pack_into('<II', header, 8, len(kernel), len(ram))
    struct.pack_into('<I', header, 20, 1584)
    struct.pack_into('<I', header, 40, 4)
    return framed(bytes(header) + kernel + bytes(-len(kernel) % 4096) + ram, size)


def vendor_boot(ram=b'ANDROID VENDOR RAMDISK', dtb=b'THIS-UNIT-DTB', config=b'stock bootconfig', size=8 << 20):
    header = bytearray(4096)
    header[:8] = b'VNDRBOOT'
    struct.pack_into('<II', header, 8, 4, 4096)
    struct.pack_into('<I', header, 24, len(ram))
    struct.pack_into('<I', header, 2100, len(dtb))
    struct.pack_into('<4I', header, 2112, 108, 1, 108, len(config))
    table = struct.pack('<III', len(ram), 0, 1) + bytes(96)
    return framed(bytes(header) + ram + bytes(-len(ram) % 4096) + dtb + bytes(-len(dtb) % 4096)
                  + table + bytes(-len(table) % 4096) + config, size)


def native_release(path, version, kernel):
    release = release_dir(path, version, kernel)
    assets = release / 'desktop/files/boot'
    shutil.copyfile(TOP / 'platforms/ums9632/devices/u30pro/init', assets / 'original-init')
    (assets / 'native-u30pro').touch()
    manifest = json.loads((release / 'desktop/manifest.json').read_text())
    manifest.update(product='u30pro', platform='u30pro')
    (release / 'desktop/manifest.json').write_text(json.dumps(manifest))
    return release


class NativeBoot(Device):
    """U30 Pro / F50 Pro: three containers per slot, built from the Android slot's own."""

    def install_boot(self):
        self.old_release = native_release(self.tmp / 'old-native', OLD, b'OLD PRO KERNEL ' * 90)
        self.new_release = native_release(self.tmp / 'new-native', NEW, b'NEW PRO KERNEL ' * 110)
        self.templates = {'boot': android_boot(b'ANDROID KERNEL', b'ANDROID RAMDISK', 64 << 20),
                          'vendor_boot': vendor_boot(),
                          'init_boot': android_boot(b'', b'ANDROID INIT', 8 << 20),
                          'dtbo': b'DTBO of this unit' + bytes((1 << 20) - 17)}
        assets = self.old_release / 'desktop/files/boot'
        boot_image = runpy.run_path(str(TOP / 'desktop/boot_image.py'))
        builder = boot_image['builder_module'](assets)
        dirs, files = boot_image['desktop_files'](assets, 'part', 'a', identity='mmcblk0p71:pro-identity')
        files.update(boot_image['control_files'](builder, live('a')))
        canonical = boot_image['append_segment'](
            CODEC['generic_image'](self.templates['boot'], (self.old_release / 'payload/boot-components.bin').read_bytes()),
            builder.lz4_literal(builder.cpio_archive(dirs, files)))
        self.installed = CODEC['native_images'](canonical, {n: self.templates[n] for n in CODEC['NATIVE_IMAGES']})
        self.installed['dtbo'] = self.templates['dtbo']
        by_name = self.root / 'dev/block/by-name'
        by_name.mkdir(parents=True)
        for name in ('boot', 'vendor_boot', 'init_boot', 'dtbo'):
            (by_name / (name + '_a')).write_bytes(self.templates[name])
            (by_name / (name + '_b')).write_bytes(self.installed[name])
        run = self.root / 'run/mu300'
        run.mkdir(parents=True)
        (run / 'linux-slot').write_text('b\n')
        (run / 'android-slot').write_text('a\n')
        (run / 'misc-bc-linux-trial.bin').write_bytes(files['etc/misc-bc-slot-b-trial.bin'][0])
        (self.root / 'etc/mu300').mkdir(parents=True)
        record = release_record(OLD)
        record['profile'] = 'u30pro'
        (self.root / 'etc/mu300/release.json').write_text(json.dumps(record))
        self.files = files
        return self.installed['boot']

    def slot_b(self):
        return {name: (self.root / 'dev/block/by-name' / (name + '_b')).read_bytes()
                for name in ('boot', 'vendor_boot', 'init_boot', 'dtbo')}

    @requires('linux', why='posix_fadvise, with which the boot is read back')
    def test_three_containers_from_the_android_slot_carry_the_installation(self):
        state = self.tmp / 'state'
        result = self.helper('boot-prepare', '--release', str(self.new_release), '--state', str(state))
        self.assertEqual(result.returncode, 0, result.stderr)
        plan = json.loads(result.stdout)
        self.assertEqual((plan['kind'], plan['mode'], [row['device'] for row in plan['images']]),
                         ('native', 'part', ['boot_b', 'vendor_boot_b', 'init_boot_b', 'dtbo_b']))
        new = {name: (state / 'boot' / f'{name}.new.img').read_bytes() for name in ('boot', 'vendor_boot', 'init_boot', 'dtbo')}
        kernel, ram = CODEC['native_boot_parts'](new['boot'])
        self.assertEqual(kernel, CODEC['generic_parts']((self.new_release / 'payload/boot-components.bin').read_bytes())[0])
        vendor_ram, dtb, config, _ = CODEC['native_vendor_parts'](new['vendor_boot'])
        self.assertEqual((vendor_ram, dtb, config), (ram, b'THIS-UNIT-DTB', b'stock bootconfig'))
        self.assertEqual(new['dtbo'], self.templates['dtbo'])
        found = {}
        for archive in CODEC['archives'](ram):
            for name, data, mode in CODEC['entries'](archive):
                found[name] = (data, mode)
        for name in ('etc/mu300-android-slot', 'etc/mu300-desktop-root-mode', 'etc/mu300-desktop-identity',
                     'etc/misc-bc-slot-a.bin', 'etc/misc-bc-slot-b-trial.bin'):
            self.assertEqual(found[name], self.files[name], name)
        self.assertIn(b'U30PRO-MU300 storage bootstrap', found['init'][0])
        self.assertIn(b'repair tool of ' + NEW.encode(), found['repair/usr/sbin/e2fsck'][0])
        result = self.helper('boot-write', '--state', str(state))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.slot_b(), new)
        # init_boot (an empty ramdisk) and dtbo do not change: only boot and vendor_boot are written
        self.assertEqual(sorted(json.loads(result.stdout)['devices']), ['boot_b', 'vendor_boot_b'])
        result = self.helper('boot-write', '--state', str(state), '--image', 'previous')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.slot_b(), self.installed)
        # the Android slot is never written
        for name, data in self.templates.items():
            self.assertEqual((self.root / 'dev/block/by-name' / (name + '_a')).read_bytes(), data)

    @requires('linux', why='posix_fadvise, with which the boot is read back')
    def test_the_boot_log_is_no_change_of_the_boot(self):
        # early-recorder writes the kernel's log at 48 MiB of the Linux slot's boot in the first minutes of every boot,
        # on these models too: the new system could not go back ("boot_b changed since the boot was prepared"), nor
        # could an update started in those minutes be written.
        state, device = self.tmp / 'state', self.root / 'dev/block/by-name/boot_b'

        def write(at, data):
            with device.open('r+b') as stream:
                stream.seek(at)
                stream.write(data)

        def owned():
            data = device.read_bytes()
            return data[:48 << 20] + data[-64:]
        boots = {}
        write(48 << 20, b'log of an earlier boot')
        result = self.helper('boot-prepare', '--release', str(self.new_release), '--state', str(state))
        self.assertEqual(result.returncode, 0, result.stderr)
        for which in ('new', 'previous'):
            data = (state / 'boot' / f'boot.{which}.img').read_bytes()
            boots[which] = data[:48 << 20] + data[-64:]
        self.assertNotEqual(boots['new'], boots['previous'])
        write(48 << 20, b'the next round of the log, before the write')
        for which in ('new', 'previous', 'new'):
            result = self.helper('boot-write', '--state', str(state), '--image', which)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('boot_b', json.loads(result.stdout)['devices'])
            self.assertEqual(owned(), boots[which])
            write(48 << 20, f'the log of the boot after {which}'.encode())
            write((64 << 20) - 65, b'!')
            result = self.helper('boot-write', '--state', str(state), '--image', which)   # there already: not written
            self.assertEqual((result.returncode, json.loads(result.stdout)['devices']), (0, []), result.stderr)
        # any byte outside the log still counts: the last one before it, and the footer
        for at in ((48 << 20) - 1, (64 << 20) - 64):
            byte = device.read_bytes()[at:at + 1]
            write(at, bytes([byte[0] ^ 1]))
            before = self.slot_b()
            result = self.helper('boot-write', '--state', str(state), '--image', 'previous')
            self.assertEqual(result.returncode, 1)
            self.assertIn('boot_b changed since the boot was prepared', result.stderr)
            self.assertEqual(self.slot_b(), before)
            write(at, byte)
        # and so does a kept image that is not the one the plan recorded, whichever of the two it is
        for which in ('new', 'previous'):
            kept = state / 'boot' / f'boot.{which}.img'
            data = kept.read_bytes()
            kept.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
            result = self.helper('boot-write', '--state', str(state), '--image', 'previous')
            self.assertEqual(result.returncode, 1)
            self.assertIn(f'The staged {which} boot changed', result.stderr)
            if which == 'new':   # a failed write is undone from the backup alone
                write(4096, b'half a boot')
                result = self.helper('boot-write', '--state', str(state), '--image', 'previous', '--after-failure')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(owned(), boots['previous'])
            kept.write_bytes(data)

    @requires('linux', why='posix_fadvise, with which the boot is read back')
    def test_a_log_round_during_the_write_is_no_failed_readback(self):
        update = runpy.run_path(str(LIB_SOURCE / 'fusion_update.py'))
        write_full, device = update['write_full'], self.tmp / 'device'
        data = bytes(range(256)) * (64 << 12)
        read = write_full.__globals__['read_partition']
        for logged, at, accepted in ((True, 48 << 20, True), (True, (64 << 20) - 65, True), (True, (48 << 20) - 1, False),
                                     (True, (64 << 20) - 64, False), (False, 48 << 20, False)):
            def after_the_write(path, size=None):
                with open(path, 'r+b') as stream:
                    stream.seek(at)
                    stream.write(bytes([data[at] ^ 1]))
                return read(path, size)
            device.write_bytes(bytes(len(data)))
            write_full.__globals__['read_partition'] = after_the_write
            with self.subTest(logged=logged, at=at):
                if accepted:
                    write_full(device, data, logged)
                else:
                    with self.assertRaisesRegex(ValueError, 'readback differs'):
                        write_full(device, data, logged)
        write_full.__globals__['read_partition'] = read
        write_full(device, data)
        self.assertEqual(device.read_bytes(), data)

    def test_only_the_boot_has_a_log(self):
        # a real vendor_boot is about 100 MiB: its ramdisk copy, device tree and bootconfig lie above 48 MiB
        (self.root / 'dev/block/by-name/vendor_boot_a').write_bytes(vendor_boot(ram=b'R' * (50 << 20), size=64 << 20))
        self.installed['vendor_boot'] = vendor_boot(ram=b'L' * (50 << 20), size=64 << 20)
        device = self.root / 'dev/block/by-name/vendor_boot_b'
        device.write_bytes(self.installed['vendor_boot'])
        state = self.tmp / 'state'
        result = self.helper('boot-prepare', '--release', str(self.new_release), '--state', str(state))
        self.assertEqual(result.returncode, 0, result.stderr)
        with device.open('r+b') as stream:
            stream.seek(49 << 20)
            stream.write(b'!')
        result = self.helper('boot-write', '--state', str(state))
        self.assertEqual(result.returncode, 1)
        self.assertIn('vendor_boot_b changed since the boot was prepared', result.stderr)
        self.assertEqual((self.root / 'dev/block/by-name/boot_b').read_bytes(), self.installed['boot'])

    def test_another_android_slot_or_a_changed_container_writes_nothing(self):
        (self.root / 'run/mu300/android-slot').write_text('b\n')
        state = self.tmp / 'state'
        result = self.helper('boot-prepare', '--release', str(self.new_release), '--state', str(state))
        self.assertEqual(result.returncode, 1)
        (self.root / 'run/mu300/android-slot').write_text('a\n')
        self.assertEqual(self.helper('boot-prepare', '--release', str(self.new_release), '--state', str(state)).returncode, 0)
        (self.root / 'dev/block/by-name/init_boot_b').write_bytes(self.templates['init_boot'])
        result = self.helper('boot-write', '--state', str(state))
        self.assertEqual(result.returncode, 1)
        self.assertIn('init_boot_b changed since the boot was prepared', result.stderr)
        self.assertEqual((self.root / 'dev/block/by-name/boot_b').read_bytes(), self.installed['boot'])


TARGET = {'etc/openwrt_release': b"DISTRIB_ID='OpenWrt'\nDISTRIB_RELEASE='25.12.6'\n", 'etc/apk/arch': b'aarch64_generic\n'}
EXT_LIB = runpy.run_path(str(TOP / 'installer/backend/fusion_extensions.py'))


def apk_digest(data, v3=True):
    """The Z: value apk 3.0.5 records for a file's content or a link's target (str): 20 bytes of its SHA-256 for a
    package in the v3 format, the SHA-1 for an older one, both written as Q1."""
    data = data.encode() if isinstance(data, str) else data
    digest = hashlib.sha256(data).digest()[:20] if v3 else hashlib.sha1(data).digest()
    return 'Q1' + base64.b64encode(digest).decode()


def apk_record(name, version, files, v3=True):
    """A package in apk's installed database as apk 3.0.5 writes it; FILES: {path: content or link target}, programs
    with mode 755, /etc/config files with 600."""
    lines = ['C:' + apk_digest(name + version), 'P:' + name, 'V:' + version, 'A:aarch64_generic', 'S:53279', 'I:279696',
             'T:' + name + ' of the test', 'U:https://example.invalid/' + name, 'L:GPL-3.0-or-later', 'o:feeds/base/' + name,
             'm:Test <test@example.invalid>', 'D:ca-bundle curl libc', 'p:' + name + '-any']
    lines += ['f:S'] if v3 else []
    folders = {}
    for path in files:
        for parent in Path(path).parents:
            if str(parent) != '.':
                folders.setdefault(parent.as_posix(), [])
        folders[Path(path).parent.as_posix()].append(path)
    for folder in sorted(folders):
        lines.append('F:' + folder)
        for path in sorted(folders[folder]):
            mode = apk_mode(path, files[path])
            lines.append('R:' + Path(path).name)
            lines += [f'a:0:0:{mode:o}'] if mode != 0o644 else []
            lines.append('Z:' + apk_digest(files[path], v3))
    return '\n'.join(lines) + '\n\n'


def apk_mode(path, data):
    return 0o777 if isinstance(data, str) else 0o600 if path.startswith('etc/config/') else 0o755 if data[:2] == b'#!' else 0o644


def put(root, path, data):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.unlink(missing_ok=True)
    if isinstance(data, str):
        target.symlink_to(data)
    else:
        target.write_bytes(data)
        target.chmod(apk_mode(path, data))


def apk_add(root, files):
    """What apk does with the files of a package that is not in the database: one that is there already with other
    content stays, and mu300-ext deletes the package's, which apk sets aside as *.apk-new."""
    for path, data in files.items():
        target = root / path
        if not (target.exists() or target.is_symlink()):
            put(root, path, data)


def tree(root, *paths):
    """{path: (type, mode, content)} of everything below PATHS in ROOT."""
    found = {}
    for top in paths:
        for path in [root / top, *sorted((root / top).rglob('*'))]:
            name = path.relative_to(root).as_posix()
            if path.is_symlink():
                found[name] = ('link', os.readlink(path))
            elif path.is_dir():
                found[name] = ('dir', path.stat().st_mode & 0o777)
            elif path.is_file():
                found[name] = ('file', path.stat().st_mode & 0o777, path.read_bytes())
    return found


class Extensions(Device):
    """Installed extensions across a full update, and the extension catalog commands. The installed system has the
    extension alpha (packages alpha and alpha-lib, their settings, their own /etc/alpha with a file the user added)
    next to the user package luci-app-extra."""

    def setUp(self):
        super().setUp()
        from test_mu300_ext import build
        self.build = build
        (self.lib / 'fusion-signers').write_text(self.signers.replace(
            'mu300-fusion-index"', 'mu300-fusion-index,mu300-fusion-extension,mu300-fusion-extensions"'))
        # the new image says which OpenWrt it is (the real images do)
        rootfs = self.new_release / 'payload/mu300-openwrt.tar.gz'
        rootfs.write_bytes(tar_gz({**image_files(NEW), **TARGET}))
        for name, data in TARGET.items():
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_bytes(data)
        self.packages = self.tmp / 'packages'
        self.packages.mkdir()
        self.kept = self.package('1.0-1')
        self.install_extension(self.disk / 'openwrt', self.kept)

    def package(self, version, key=True, **over):
        folder = self.packages / version
        folder.mkdir(exist_ok=True)
        return self.build(folder, 'alpha', packages=[('alpha', '1.0-r1'), ('alpha-lib', '2.0-r1')], version=version,
                          key=self.key if key else None, filename=EXT_LIB['file_name']('alpha', version), **over)

    def install_extension(self, system, kept=None):
        ext = system / 'etc/mu300/extensions'
        (ext / 'packages').mkdir(parents=True, exist_ok=True)
        (ext / 'alpha.json').write_text(json.dumps({
            'format': 1, 'id': 'alpha', 'name': 'Alpha', 'version': '1.0-1', 'group': 'proxy', 'manifest_sha256': '0' * 64,
            'packages': ['alpha', 'alpha-lib'], 'world': ['alpha']}))
        if kept:
            shutil.copyfile(kept, ext / 'packages/alpha.fusion-ext.zip')
        files = {'etc/config/alpha': b"config alpha 'main'\n option server 'user'\n",
                 'etc/alpha/rules.list': b'user rules\n', 'etc/alpha/subscription.yaml': b'user subscription\n',
                 'etc/init.d/alpha': b'#!/bin/sh\n'}
        for name, data in files.items():
            (system / name).parent.mkdir(parents=True, exist_ok=True)
            (system / name).write_bytes(data)
        (system / 'lib/apk/db').mkdir(parents=True, exist_ok=True)
        (system / 'lib/apk/db/installed').write_text(
            'P:base-files\nV:1-r1\nF:etc/init.d\nR:boot\n\nP:luci-app-extra\nV:1-r1\nF:etc/config\nR:extra\n\n'
            'P:alpha\nV:1.0-r1\nF:etc/config\nR:alpha\nF:etc/alpha\nR:rules.list\nF:etc/init.d\nR:alpha\n\n'
            'P:alpha-lib\nV:2.0-r1\nF:etc/alpha\nR:lib.conf\n\n')
        (system / 'etc/apk/world').write_text('base-files\nluci\nluci-app-extra\nalpha><Q1x\nalpha-lib><Q1y\n')
        for name, data in TARGET.items():
            (system / name).write_bytes(data)

    def apply(self, *extra, **env):
        if not hasattr(self, 'bundle_path'):
            self.bundle_path, _ = self.signed_bundle()
        return self.run_updater(f'OPERATION=apply; apply --bundle "{self.bundle_path}" ' + ' '.join(extra), **env)

    def assert_handed_over(self, package):
        new = self.disk / 'openwrt'
        ext = new / 'etc/mu300/extensions'
        self.assertEqual(sorted(p.name for p in (ext / 'pending').iterdir()), [package.name])
        self.assertEqual((ext / 'pending' / package.name).read_bytes(), package.read_bytes())
        self.assertFalse((ext / 'alpha.json').exists())
        self.assertFalse((ext / 'packages/alpha.fusion-ext.zip').exists())
        # not a user package for the feeds; its settings back in place, its own /etc directory carried over
        self.assertEqual((new / 'etc/mu300/user-packages/wanted').read_text().split(), ['luci-app-extra'])
        self.assertNotIn('alpha', (new / 'etc/mu300/user-packages/files').read_text())
        self.assertEqual((new / 'etc/config/alpha').read_bytes(), b"config alpha 'main'\n option server 'user'\n")
        self.assertFalse((new / 'etc/mu300/orphaned-config/etc/config/alpha').exists())
        self.assertEqual((new / 'etc/alpha/subscription.yaml').read_bytes(), b'user subscription\n')
        self.assertEqual((new / 'etc/alpha/rules.list').read_bytes(), b'user rules\n')
        self.assertFalse((new / 'etc/init.d/alpha').exists())   # shared directory: the package brings it back
        # the previous system keeps its extension as it was (a rollback goes back to it)
        old = self.disk / 'openwrt.old/etc/mu300/extensions'
        self.assertTrue((old / 'alpha.json').is_file())
        self.assertEqual(self.status()['result'], 'done')

    def serve_catalog(self, *packages, extra=(), github=False):
        """The catalog's address; GITHUB: published as GitHub's release `extensions` (serve_github), with the paths
        asked for."""
        root = self.tmp / 'site'
        site = root / 'extensions' if github else root
        site.mkdir(parents=True, exist_ok=True)
        extension = runpy.run_path(str(TOP / 'installer/backend/extension.py'))
        entries = list(extra)
        for path in packages:
            shutil.copyfile(path, site / path.name)
            ext = extension['load_extension'](path)
            entries.append({'id': ext.id, 'name': ext.name, 'group': ext.group, 'version': ext.version,
                            'openwrt': ext.openwrt, 'arch': ext.arch, 'platforms': list(ext.platforms),
                            'file': path.name, 'bytes': path.stat().st_size,
                            'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                            'manifest_sha256': ext.manifest_sha256, 'payload_bytes': ext.payload_bytes,
                            'description': {'zh': '测试扩展', 'en': 'test extension'},
                            'sources': [{'name': s['name'], 'url': s['url'], 'license': s['license']} for s in ext.sources],
                            **({'min_system': ext.min_system} if ext.min_system else {})})
        (site / 'fusion-extensions.json').write_bytes(EXT_LIB['build'](entries, '2026-12-10'))
        Path(str(site / 'fusion-extensions.json') + '.sig').unlink(missing_ok=True)
        ssh_sign(self.key, 'mu300-fusion-extensions', site / 'fusion-extensions.json')
        if github:
            address, seen = serve_github(self, root)
            return address + '/releases/download/extensions/fusion-extensions.json', seen
        return serve(self, site).replace('fusion-index.json', 'fusion-extensions.json')

    def test_update_hands_the_kept_package_to_the_new_system(self):
        # what a switch that could not be undone left for repair stays with the old system
        old = self.disk / 'openwrt/etc/mu300/extensions'
        (old / '.switch/saved/etc/config').mkdir(parents=True)
        (old / '.switch/saved/etc/config/beta').write_text('saved\n')
        (old / '.switch-failed.json').write_text('{}\n')
        # started the way the System update page starts it (rpcd's umask 077)
        result = self.apply(before='umask 077; ')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_handed_over(self.kept)
        new = self.disk / 'openwrt'
        for directory in (new, new / 'etc/mu300/extensions/pending', new / 'etc/alpha'):
            self.assertEqual(directory.stat().st_mode & 0o777, 0o755, directory)
        for stale in ('.switch', '.switch-failed.json'):
            self.assertFalse((new / 'etc/mu300/extensions' / stale).exists(), stale)
            self.assertTrue((self.disk / 'openwrt.old/etc/mu300/extensions' / stale).exists(), stale)
        result = self.run_updater('OPERATION=rollback; rollback')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        ext = self.disk / 'openwrt/etc/mu300/extensions'
        self.assertTrue((ext / 'alpha.json').is_file())
        self.assertEqual((ext / 'packages/alpha.fusion-ext.zip').read_bytes(), self.kept.read_bytes())
        self.assertFalse((ext / 'pending').exists())

    # What Alpha's packages ship, as Nikki's and OpenClash's do: settings, programs and a core under /etc/alpha
    SCRIPTS = {'etc/config/alpha': b"config alpha 'main'\n\toption server ''\n",
               'etc/init.d/alpha': b'#!/bin/sh /etc/rc.common\n',
               'etc/alpha/mixin.yaml': b'# mixin\n', 'etc/alpha/rules.list': b'default rules\n',
               'etc/alpha/scripts/include.sh': b'#!/bin/sh\nHOME_DIR=/etc/alpha\n',
               'etc/alpha/ucode/include.uc': b"export function uci_bool(v) { return v == '1'; };\n",
               'etc/alpha/ucode/retired.uc': b"import { uci_bool } from './include.uc';\n",
               'etc/alpha/core/current': 'alpha_core'}
    CORE = {'etc/config/alpha-lib': b"config alpha-lib 'main'\n\toption level '1'\n",
            'etc/alpha/core/alpha_core': b'\x7fELF core 1.19.34' * 100000}
    NEWER = {**SCRIPTS, **CORE, 'etc/alpha/mixin.yaml': b'# mixin of the new version\n',
             'etc/alpha/ucode/include.uc': b"export function uci_bool(v) { return v == '1'; };\n"
                                           b"export function shellquote(s) { return s; };\n",
             'etc/alpha/ucode/backend.uc': b"import { shellquote } from '/etc/alpha/ucode/include.uc';\n",
             'etc/config/alpha-lib': b"config alpha-lib 'main'\n\toption level '2'\n",
             'etc/alpha/core/alpha_core': b'\x7fELF core 1.19.35' * 100000}
    del NEWER['etc/alpha/ucode/retired.uc']

    def install_packages(self, v3=True):
        """Alpha's packages in the installed system with their files as shipped, then the user's changes: its
        configuration, a file edited, one replaced by a link, and files of the user's and the extension's own."""
        old = self.disk / 'openwrt'
        shutil.rmtree(old / 'etc/alpha')
        for path, data in {**self.SCRIPTS, **self.CORE}.items():
            put(old, path, data)
        (old / 'lib/apk/db/installed').write_text(
            apk_record('base-files', '1-r1', {'etc/init.d/boot': b'#!/bin/sh\n', 'etc/config/system': b'system\n'}) +
            apk_record('luci-app-extra', '1-r1', {'etc/config/extra': b'extra\n'}) +
            apk_record('alpha', '1.0-r1', self.SCRIPTS, v3) + apk_record('alpha-lib', '2.0-r1', self.CORE, v3))
        put(old, 'etc/config/alpha', b"config alpha 'main'\n option server 'user'\n")
        put(old, 'etc/alpha/mixin.yaml', b'# mixin\nuser: setting\n')
        put(old, 'etc/alpha/rules.list', '/nonexistent/rules.list')   # not /root: only root may look there
        put(old, 'etc/alpha/subscription.yaml', b'user subscription\n')
        put(old, 'etc/alpha/run/cache.db', b'cache of the core')
        put(old, 'etc/alpha/ucode/user.uc', b"print('user');\n")
        (old / 'etc/alpha/profiles').mkdir(mode=0o750)
        return old

    def test_a_newer_version_is_not_mixed_with_the_old_ones_files(self):
        self.update_to_a_newer_version()

    def test_a_directory_sysupgrade_conf_names_in_part_comes_whole(self):
        # the keep list of mu300-update comes first: the directory was there already and the rest of it was lost
        self.update_to_a_newer_version(b'/etc/alpha/subscription.yaml\n')

    def test_package_files_sysupgrade_conf_names_are_left_to_the_package(self):
        self.update_to_a_newer_version(b'/etc/alpha/rules.list\n/etc/alpha/ucode/\n')

    def test_a_directory_sysupgrade_conf_names_is_not_mixed_either(self):
        self.update_to_a_newer_version(b'/etc/alpha/\n')

    def test_a_directory_the_new_image_has_itself_is_left_alone(self):
        self.install_packages()
        image = {'etc/alpha/core/alpha_core': self.CORE['etc/alpha/core/alpha_core'], 'etc/alpha/mixin.yaml': b'# image\n'}
        base = image_files(NEW)
        database = base.get('lib/apk/db/installed', b'')
        database = database.encode() if isinstance(database, str) else database
        (self.new_release / 'payload/mu300-openwrt.tar.gz').write_bytes(tar_gz({
            **base, **TARGET, **image, 'lib/apk/db/installed': database + apk_record('alpha-lib', '3.0-r1', image).encode()}))
        result = self.apply('--extension', str(self.package('2.0-1')))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for name, body in image.items():
            self.assertEqual((self.disk / 'openwrt' / name).read_bytes(), body, name)

    def update_to_a_newer_version(self, keep=None):
        old = self.install_packages()
        if keep is not None:
            put(old, 'etc/sysupgrade.conf', keep)
        mine = tree(old, 'etc/alpha', 'etc/config/alpha')
        result = self.apply('--extension', str(self.package('2.0-1')))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        new = self.disk / 'openwrt'
        # carried: what the user or the extension made or changed, and the directories; left: what was as shipped
        carried = tree(new, 'etc/alpha')
        self.assertEqual({n for n, row in carried.items() if row[0] != 'dir'},
                         {'etc/alpha/mixin.yaml', 'etc/alpha/rules.list', 'etc/alpha/subscription.yaml',
                          'etc/alpha/run/cache.db', 'etc/alpha/ucode/user.uc'})
        self.assertEqual(carried, {n: mine[n] for n in carried})
        self.assertEqual({n for n, row in carried.items() if row[0] == 'dir'},
                         {n for n, row in mine.items() if row[0] == 'dir'})
        self.assertEqual(tree(new, 'etc/config/alpha'), tree(self.disk / 'openwrt.old', 'etc/config/alpha'))
        for name in ('etc/config/alpha-lib', 'etc/mu300/orphaned-config/etc/config/alpha-lib'):
            self.assertFalse((new / name).exists(), name)
        # the first boot: every file nobody changed is the new version's, the user's stay
        apk_add(new, self.NEWER)
        unchanged = set(self.NEWER) - {'etc/config/alpha', 'etc/alpha/mixin.yaml', 'etc/alpha/rules.list'}
        for name in sorted(unchanged - {'etc/alpha/core/current'}):
            self.assertEqual((new / name).read_bytes(), self.NEWER[name], name)
        self.assertEqual(os.readlink(new / 'etc/alpha/core/current'), 'alpha_core')
        self.assertFalse((new / 'etc/alpha/ucode/retired.uc').exists())
        self.assertEqual((new / 'etc/alpha/mixin.yaml').read_bytes(), b'# mixin\nuser: setting\n')
        # the previous system is complete (a rollback goes back to it)
        self.assertEqual(tree(self.disk / 'openwrt.old', 'etc/alpha', 'etc/config/alpha'), mine)

    def test_the_same_version_ends_with_the_same_files(self):
        for v3 in (True, False):   # the checksums of both package formats
            with self.subTest(v3=v3):
                shutil.rmtree(self.disk / 'openwrt.old', ignore_errors=True)
                shutil.rmtree(self.disk / 'openwrt/etc/alpha')   # its rules.list links nowhere after the first round
                self.install_extension(self.disk / 'openwrt', self.kept)
                old = self.install_packages(v3)
                places = 'etc/alpha', 'etc/config/alpha', 'etc/config/alpha-lib'
                before = tree(old, *places)
                new = self.tmp / f'new-{v3}'
                (new / 'etc/mu300/user-packages').mkdir(parents=True)
                (new / 'etc/mu300/user-packages/wanted').write_text('alpha\nalpha-lib\nluci-app-extra\n')
                (new / 'etc/mu300/user-packages/files').write_text(
                    'alpha etc/config/alpha\nalpha-lib etc/config/alpha-lib\nluci-app-extra etc/config/extra\n')
                for name in ('alpha', 'alpha-lib', 'extra'):
                    aside = new / 'etc/mu300/orphaned-config/etc/config' / name
                    aside.parent.mkdir(parents=True, exist_ok=True)
                    aside.write_bytes((old / 'etc/config' / name).read_bytes() if name != 'extra' else b'extra\n')
                    aside.chmod(0o600)
                (new / 'etc/config').mkdir()
                staged = self.tmp / f'staged-{v3}'
                staged.mkdir()
                shutil.copyfile(self.kept, staged / 'alpha.fusion-ext.zip')
                result = self.helper('extensions-carry', '--old', str(old), '--new', str(new), '--staged', str(staged))
                self.assertEqual(result.returncode, 0, result.stderr)
                carry = json.loads(result.stdout)
                self.assertEqual((carry['restored'], carry['carried']), (['/etc/config/alpha'], ['/etc/alpha']))
                self.assertEqual(sorted(carry['left']), [
                    '/etc/alpha/core/alpha_core', '/etc/alpha/core/current', '/etc/alpha/scripts/include.sh',
                    '/etc/alpha/ucode/include.uc', '/etc/alpha/ucode/retired.uc', '/etc/config/alpha-lib'])
                apk_add(new, {**self.SCRIPTS, **self.CORE})
                self.assertEqual(tree(new, *places), before)

    def test_files_without_a_usable_checksum_are_carried(self):
        old = self.install_packages()
        database = old / 'lib/apk/db/installed'
        lines = database.read_text().splitlines()
        for name, broken in (('include.sh', None), ('include.uc', 'Z:Q1not-base64!'), ('retired.uc', 'Z:Q1AAAA'),
                             ('alpha_core', 'Z:Q9' + apk_digest(b'')[2:])):
            at = next(i for i, line in enumerate(lines) if line == 'R:' + name)
            at += next(i for i, line in enumerate(lines[at:]) if line.startswith('Z:'))
            lines[at:at + 1] = [broken] if broken else []
        database.write_text('\n'.join(lines) + '\n')
        result = self.apply()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for name in ('scripts/include.sh', 'ucode/include.uc', 'ucode/retired.uc', 'core/alpha_core'):
            self.assertEqual((self.disk / 'openwrt/etc/alpha' / name).read_bytes(),
                             {**self.SCRIPTS, **self.CORE}['etc/alpha/' + name], name)
        self.assertFalse((self.disk / 'openwrt/etc/alpha/core/current').is_symlink())

    def test_without_a_kept_copy_the_catalog_has_the_package(self):
        if not shutil.which('curl'):
            self.skipTest('needs curl')
        (self.disk / 'openwrt/etc/mu300/extensions/packages/alpha.fusion-ext.zip').unlink()   # as fusion-1.0.0 left it
        offered = self.package('1.0-2')
        source = self.serve_catalog(offered)
        result = self.apply(FUSION_EXTENSIONS_SOURCE=source)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_handed_over(offered)

    def test_a_given_package_comes_first(self):
        given = self.package('1.0-3', key=False)   # the user's own build: their choice
        result = self.apply('--extension', str(given))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_handed_over(given)

    def test_a_bad_given_package_stops_before_any_change(self):
        foreign = self.tmp / 'other-key'
        keygen(foreign)
        bad = self.package('1.0-4', key=False)
        bad.unlink()
        bad = self.build(bad.parent, 'alpha', version='1.0-4', key=foreign, filename=bad.name)
        result = self.apply('--extension', str(bad))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('given packages could not be checked; nothing was changed', result.stderr)
        self.assertIn('The extension signature is not valid', result.stdout + result.stderr)
        self.assert_untouched()

    def assert_untouched(self):
        self.assertEqual((self.disk / 'openwrt/sbin/init').read_bytes(), b'#!/bin/sh\n# ' + OLD.encode() + b'\n')
        self.assertFalse((self.disk / 'openwrt.old').exists())
        self.assertFalse((self.disk / 'openwrt.new').exists())
        self.assertEqual(self.boot(), self.installed_boot)
        self.assertEqual(self.status()['result'], 'failed')

    def test_an_interrupted_extension_switch_stops_the_update_before_any_change(self):
        # until mu300-ext finishes or undoes it, the records do not say which extensions are installed
        for name in ('.switch.json', '.transaction.json'):
            with self.subTest(name):
                marker = self.disk / 'openwrt/etc/mu300/extensions' / name
                marker.write_text('{}\n')
                result = self.apply()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('An extension installation or switch was interrupted', result.stdout + result.stderr)
                self.assertIn('run mu300-ext install-pending first', result.stdout + result.stderr)
                self.assert_untouched()
                marker.unlink()

    def test_no_package_for_the_new_system_stops_before_any_change(self):
        if not shutil.which('curl'):
            self.skipTest('needs curl')
        # the kept copy is for another OpenWrt release, and the catalog has none for this one
        kept = self.disk / 'openwrt/etc/mu300/extensions/packages/alpha.fusion-ext.zip'
        shutil.copyfile(self.package('0.9-1', openwrt='24.10.4'), kept)
        other = self.package('2.0-1', openwrt='26.06.0')
        source = self.serve_catalog(other)
        result = self.apply(FUSION_EXTENSIONS_SOURCE=source)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('no package of these installed extensions fits the new system: alpha', result.stderr)
        self.assert_untouched()
        # and without the network the catalog cannot be read: the same, nothing changes
        result = self.apply(FUSION_EXTENSIONS_SOURCE='http://127.0.0.1:9/fusion-extensions.json')
        self.assertIn('cannot download the extension catalog', result.stderr)
        self.assert_untouched()

    def test_an_extension_that_needs_a_newer_system_waits_for_it(self):
        if not shutil.which('curl'):
            self.skipTest('needs curl')
        self.install_extension(self.root)
        source = self.serve_catalog(self.package('2.0-1', min_system=NEW), self.build(
            self.packages, 'beta', group=None, key=self.key, min_system=OLD, filename='beta-1.0-1.fusion-ext.zip'))
        stub = self.tmp / 'stub-bin'
        stub.mkdir()
        (stub / 'mu300-ext').write_text('#!/bin/sh\necho "$@" >> "$STUBLOG/mu300-ext"\n')
        (stub / 'mu300-ext').chmod(0o755)
        run = lambda code, **env: self.run_updater(f'STATUS=extensions-status.json; BIN="{stub}"; ' + code, **env)
        result = run(f'OPERATION=extensions; extensions_check "{source}"')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        listing = self.disk / '.fusion-update/extensions/list.json'
        rows = json.loads(listing.read_text())['extensions']
        self.assertEqual((rows['alpha']['update'], rows['alpha']['needs_system'], rows['beta']['needs_system']), (True, NEW, None))
        result = run('OPERATION=extension-install; extension_install alpha')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f'alpha 2.0-1 needs system {NEW} or newer: update the system first', result.stderr)
        status = json.loads((self.disk / '.fusion-update/extensions-status.json').read_text(encoding='utf-8'))
        self.assertEqual(status['message_zh'], f'alpha 2.0-1 需要系统 {NEW} 或更新的版本：请先升级系统')
        self.assertFalse((self.disk / '.fusion-update/extensions/download').exists())   # nothing was downloaded for it
        self.assertFalse((self.tmp / 'mu300-ext').exists())
        # the list of the old system is still there after a system update: the new system decides anew
        record = self.root / 'etc/mu300/release.json'
        record.write_text(json.dumps(release_record(NEW)))
        result = run('OPERATION=extension-install; extension_install alpha')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.tmp / 'mu300-ext').read_text().split()[0], 'install')
        self.assertEqual(json.loads(listing.read_text())['extensions']['alpha']['needs_system'], None)
        # a list made by fusion-1.3.3 or earlier does not have the field, and after a rollback the list is from the newer
        # system: nothing is downloaded for either
        (self.tmp / 'mu300-ext').unlink()
        record.write_text(json.dumps(release_record(OLD)))
        rows = json.loads(listing.read_text())
        for row in rows['extensions'].values():
            del row['needs_system']
        listing.write_text(json.dumps(rows))
        result = run('OPERATION=extension-install; extension_install alpha')
        self.assertIn(f'alpha 2.0-1 needs system {NEW} or newer', result.stderr)
        self.assertFalse((self.disk / '.fusion-update/extensions/download').exists())
        self.assertFalse((self.tmp / 'mu300-ext').exists())
        # a system that does not say which it is gets no package that asks
        record.write_text('{}')
        catalog = self.disk / '.fusion-update/extensions/fusion-extensions.json'
        listed = self.helper('extensions-catalog', str(catalog), str(catalog) + '.sig')
        self.assertEqual({i: r['needs_system'] for i, r in json.loads(listed.stdout)['extensions'].items()}, {'alpha': NEW, 'beta': OLD})

    def test_a_system_update_takes_only_packages_its_new_system_can_run(self):
        if not shutil.which('curl'):
            self.skipTest('needs curl')
        # no kept copy: the catalog's package must run on the system being installed, not on the running one
        (self.disk / 'openwrt/etc/mu300/extensions/packages/alpha.fusion-ext.zip').unlink()
        source = self.serve_catalog(self.package('3.0-1', min_system='fusion-1.2.0'))
        result = self.apply(FUSION_EXTENSIONS_SOURCE=source)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('no package of these installed extensions fits the new system: alpha', result.stderr)
        self.assert_untouched()
        refused = self.apply('--extension', str(self.package('3.0-2', min_system='fusion-1.2.0')))
        self.assertIn(f'needs system fusion-1.2.0 or newer, but the system being installed is {NEW}', refused.stdout + refused.stderr)
        self.assert_untouched()
        offered = self.package('2.0-1', min_system=NEW)
        source = self.serve_catalog(offered)
        result = self.apply(FUSION_EXTENSIONS_SOURCE=source)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_handed_over(offered)

    def test_a_check_refreshes_the_other_pages_data(self):
        if not shutil.which('curl'):
            self.skipTest('needs curl')
        state = self.disk / '.fusion-update'
        releases = self.tmp / 'releases'
        releases.mkdir()
        path, contents = self.signed_bundle()
        data = path.read_bytes()
        shutil.move(str(path), releases / path.name)
        (releases / 'fusion-index.json').write_bytes(INDEX['build'](
            contents, path.name, len(data), hashlib.sha256(data).hexdigest(), {'zh': '说明', 'en': 'notes'}, '2026-12-10'))
        ssh_sign(self.key, 'mu300-fusion-index', releases / 'fusion-index.json')
        index = serve(self, releases)
        catalog = self.serve_catalog(self.package('1.0-2'))
        both = dict(FUSION_UPDATE_SOURCE=index, FUSION_EXTENSIONS_SOURCE=catalog)
        # the Extensions page's check finds the newer system too
        result = self.run_updater('OPERATION=extensions; STATUS=extensions-status.json; extensions_check', **both)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        json.loads(result.stdout[result.stdout.index('{'):])   # its output is still the list alone
        found = json.loads((state / 'index/check.json').read_text())
        self.assertEqual((found['version'], found['installed'], found['newer']), (NEW, OLD, True))
        self.assertEqual((state / 'index/published').read_text(), index.rsplit('/', 1)[0] + '\n')
        self.assertFalse((state / 'status.json').exists())   # no operation of the System update page
        # a download goes on from there, as after a check of its own
        result = self.run_updater('OPERATION=download; download', **both)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        # the System update page's check looks for updates of the installed extensions, when there are any
        shutil.rmtree(state / 'extensions')
        if (self.root / 'etc/mu300/extensions').exists():
            shutil.rmtree(self.root / 'etc/mu300/extensions')
        result = self.run_updater('OPERATION=check; check', **both)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse((state / 'extensions').exists())
        self.install_extension(self.root)
        result = self.run_updater('OPERATION=check; check', **both)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(json.loads((state / 'extensions/list.json').read_text())['extensions']['alpha']['update'])
        self.assertEqual((state / 'extensions/published').read_text(), catalog.rsplit('/', 1)[0] + '\n')
        # what cannot be fetched or is not signed changes neither the check nor what was kept
        kept = (state / 'index/check.json').read_bytes(), (state / 'extensions/list.json').read_bytes()
        unsigned = self.tmp / 'unsigned'
        shutil.copytree(self.tmp / 'site', unsigned)
        (unsigned / 'fusion-extensions.json.sig').write_text('no signature')
        bad = serve(self, unsigned).replace('fusion-index.json', 'fusion-extensions.json')
        for other in ('http://127.0.0.1:9/fusion-extensions.json', 'ftp://example.invalid/x', bad):
            with self.subTest(other):
                result = self.run_updater('OPERATION=check; check', FUSION_UPDATE_SOURCE=index, FUSION_EXTENSIONS_SOURCE=other)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(self.status()['result'], 'done')
                self.assertEqual((state / 'extensions/list.json').read_bytes(), kept[1])
                self.assertFalse((state / 'extensions.new').exists())
        result = self.run_updater('OPERATION=extensions; STATUS=extensions-status.json; extensions_check',
                                  FUSION_EXTENSIONS_SOURCE=catalog)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((state / 'index/check.json').read_bytes(), kept[0])
        self.assertFalse((state / 'index.new').exists())

    def test_a_refresh_keeps_what_the_next_step_needs(self):
        if not shutil.which('curl'):
            self.skipTest('needs curl')
        self.install_extension(self.root)
        state = self.disk / '.fusion-update'
        source = self.serve_catalog(self.package('1.0-2'))
        site = self.tmp / 'site'
        # a mirror that keeps its signatures elsewhere: the packages still come from where the catalog is
        (site / 'signatures').mkdir()
        shutil.move(str(site / 'fusion-extensions.json.sig'), site / 'signatures/fusion-extensions.json.sig')

        class Mirror(RangeHandler):
            def do_GET(self):
                if self.path == '/fusion-extensions.json.sig':
                    self.send_response(302)
                    self.send_header('Location', '/signatures/fusion-extensions.json.sig')
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                else:
                    super().do_GET()
        mirror = start(self, functools.partial(Mirror, directory=str(site)))
        source = mirror + '/fusion-extensions.json'
        refresh = lambda **env: self.run_updater('OPERATION=check; also_refresh catalog', **{'FUSION_EXTENSIONS_SOURCE': source, **env})
        self.assertEqual(refresh().returncode, 0)
        self.assertEqual((state / 'extensions/published').read_text(), mirror + '\n')
        # a package half downloaded is continued afterwards
        partial = state / 'extensions/download/alpha-1.0-2.fusion-ext.zip.part'
        partial.parent.mkdir()
        partial.write_bytes(b'PK half')
        (state / 'extensions/list.json').write_text('{}')
        self.assertEqual(refresh().returncode, 0)
        self.assertIn('alpha', json.loads((state / 'extensions/list.json').read_text())['extensions'])
        self.assertEqual(partial.read_bytes(), b'PK half')
        # what --source fetched is for the next installation: a refresh leaves it, the next plain check does not
        result = self.run_updater(f'OPERATION=extensions; STATUS=extensions-status.json; extensions_check "{source}"')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((state / 'extensions/source').read_text(), source + '\n')
        (state / 'extensions/list.json').write_text('{"extensions": {}}')
        self.assertEqual(refresh().returncode, 0)
        self.assertEqual((state / 'extensions/list.json').read_text(), '{"extensions": {}}')
        result = self.run_updater('OPERATION=extensions; STATUS=extensions-status.json; extensions_check', FUSION_EXTENSIONS_SOURCE=source)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse((state / 'extensions/source').exists())

    def test_a_refresh_keeps_the_index_whose_bundle_is_downloaded(self):
        # the Extensions page's check replaced the release index between download and apply: the next release's index
        # named another bundle, apply asked for a download, and that deleted the verified one (1.3.4 review)
        if not shutil.which('curl'):
            self.skipTest('needs curl')
        state = self.disk / '.fusion-update'
        releases = self.tmp / 'releases'
        releases.mkdir()

        def publish(contents, name, data):
            (releases / 'fusion-index.json').write_bytes(INDEX['build'](
                contents, name, len(data), hashlib.sha256(data).hexdigest(), {'zh': '说明', 'en': 'notes'}, '2026-12-10'))
            Path(str(releases / 'fusion-index.json') + '.sig').unlink(missing_ok=True)
            ssh_sign(self.key, 'mu300-fusion-index', releases / 'fusion-index.json')
        path, contents = self.signed_bundle()
        data = path.read_bytes()
        shutil.move(str(path), releases / path.name)
        publish(contents, path.name, data)
        both = dict(FUSION_UPDATE_SOURCE=serve(self, releases), FUSION_EXTENSIONS_SOURCE=self.serve_catalog(self.package('1.0-2')))
        extensions = lambda: self.run_updater('OPERATION=extensions; STATUS=extensions-status.json; extensions_check', **both)
        result = self.run_updater('OPERATION=check; check', **both)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        checked = (state / 'index/check.json').read_bytes()
        # the next release comes out meanwhile
        later, later_contents = self.signed_bundle('fusion-1.2.0')
        publish(later_contents, later.name, later.read_bytes())
        # a download stopped part way keeps the index it was started from, and continues
        (state / 'download').mkdir()
        (state / 'download' / (path.name + '.part')).write_bytes(data[:1000])
        result = extensions()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((state / 'index/check.json').read_bytes(), checked)
        result = self.run_updater('OPERATION=download; download', **both)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((state / 'download' / path.name).read_bytes(), data)
        # so does the verified bundle: apply installs what download fetched
        result = extensions()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((state / 'index/check.json').read_bytes(), checked)
        result = self.run_updater('OPERATION=apply; apply', **both)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_handed_over(self.kept)
        self.assertEqual(self.status()['version'], NEW)
        # with nothing of its bundle downloaded, the Extensions page's check takes the newest index again
        result = extensions()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads((state / 'index/check.json').read_text())['version'], 'fusion-1.2.0')
        stale = state / 'download' / path.name
        stale.parent.mkdir()
        stale.write_bytes(data)   # a bundle of an index replaced since does not keep the new one either
        publish(contents, path.name, data)
        result = extensions()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads((state / 'index/check.json').read_text())['version'], NEW)

    def test_a_catalog_check_keeps_only_the_downloads_it_still_offers(self):
        # every catalog check carried the whole download directory into the new catalog: a package half downloaded by
        # an interrupted installation stayed after the catalog had moved to another version (another file name), and
        # nothing resumed or removed it; clean did not either (1.3.4 review)
        if not shutil.which('curl'):
            self.skipTest('needs curl')
        self.install_extension(self.root)
        state = self.disk / '.fusion-update'
        source = self.serve_catalog(self.package('1.0-2'))
        check = lambda: self.run_updater('OPERATION=extensions; STATUS=extensions-status.json; extensions_check',
                                         FUSION_EXTENSIONS_SOURCE=source)
        result = check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        download = state / 'extensions/download'
        download.mkdir()
        offered = download / 'alpha-1.0-2.fusion-ext.zip.part'
        offered.write_bytes(b'PK half')
        (download / 'alpha-1.0-1.fusion-ext.zip.part').write_bytes(b'PK half of an earlier catalog')
        (download / 'alpha.fusion-ext.zip').write_bytes(b'PK checked, never installed')
        result = check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(sorted(p.name for p in download.iterdir()), [offered.name])
        self.assertEqual(offered.read_bytes(), b'PK half')
        # the catalog moves on to the next version: the System update page's refresh of it drops the half
        source = self.serve_catalog(self.package('1.0-3'))
        result = self.run_updater('OPERATION=check; also_refresh catalog', FUSION_EXTENSIONS_SOURCE=source)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads((state / 'extensions/list.json').read_text())['extensions']['alpha']['version'], '1.0-3')
        self.assertFalse(download.exists())
        # clean deletes the extension downloads with the system's, and leaves the checked catalog
        download.mkdir()
        (download / 'alpha-1.0-3.fusion-ext.zip.part').write_bytes(b'PK half')
        (state / 'extensions.new').mkdir()
        result = self.run_updater('OPERATION=clean; clean')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(download.exists())
        self.assertFalse((state / 'extensions.new').exists())
        self.assertTrue((state / 'extensions/list.json').is_file())

    def test_a_refresh_is_short_and_a_check_cut_short_by_it_is_done(self):
        if not shutil.which('curl'):
            self.skipTest('needs curl')
        self.install_extension(self.root)
        # a source that accepts and never answers
        silent = socket.create_server(('127.0.0.1', 0))
        self.addCleanup(silent.close)
        address = 'http://127.0.0.1:%d/fusion-extensions.json' % silent.getsockname()[1]
        started = time.monotonic()
        result = self.run_updater('OPERATION=check ALSO_SECONDS=2; also_refresh catalog', FUSION_EXTENSIONS_SOURCE=address)
        self.assertEqual(result.returncode, 0)
        self.assertLess(time.monotonic() - started, 10)
        # a clock set back meanwhile does not lengthen it
        started = time.monotonic()
        result = self.run_updater('OPERATION=check ALSO_SECONDS=2 FETCH_UNTIL=9999999999; fetch "%s" "$STATE.x" && echo fetched' % address)
        self.assertNotIn('fetched', result.stdout)
        self.assertLess(time.monotonic() - started, 10)
        self.assertIn('ALSO_SECONDS=15\n', (BIN / 'fusion-update').read_text(encoding='utf-8'))
        # stopped while it refreshes (the check itself is over): its result is the state that stays
        (self.disk / '.fusion-update').mkdir(exist_ok=True)
        result = self.run_updater("OPERATION=check VERSION=fusion-1.1.0 FROM=fusion-1.0.0; lock_drop() { :; }; trap finish EXIT; "
                                  "DONE='fusion-1.1.0 is available' DONE_ZH='有新版本 fusion-1.1.0' RESULT=checked; exit 130")
        self.assertEqual(result.returncode, 130)
        self.assertEqual((self.status()['stage'], self.status()['result'], self.status()['message']),
                         ('checked', 'done', 'fusion-1.1.0 is available'))

    def test_catalog_packages_come_through_githubs_redirects(self):
        # the catalog's packages came from the release-assets directory the catalog was served from, where nothing
        # else is (fusion-1.3.1): they come from the release `extensions`, as the catalog's signature does
        if not shutil.which('curl'):
            self.skipTest('needs curl')
        self.install_extension(self.root)
        offered = self.package('1.0-2')
        source, seen = self.serve_catalog(offered, github=True)
        result = self.run_updater(f'OPERATION=extensions; STATUS=extensions-status.json; extensions_check "{source}"')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        checked = self.disk / '.fusion-update/extensions'
        self.assertEqual((checked / 'published').read_text(), source.rsplit('/', 1)[0] + '\n')
        self.assertIn('/releases/download/extensions/fusion-extensions.json.sig', seen)
        # the check outlives a system update: one made by fusion-1.3.1 or earlier kept only their `base`, which an
        # install does not trust; it asks for the catalog to be checked again
        published = (checked / 'published').read_text()
        (checked / 'published').unlink()
        (checked / 'base').write_text(f'{source.split("/releases/")[0]}/github-production-release-asset/1476333992\n')
        asked = len(seen)
        result = self.run_updater('OPERATION=extension-install; STATUS=extensions-status.json; extension_install alpha')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('run fusion-update extensions first', result.stderr)
        self.assertEqual(len(seen), asked)
        (checked / 'published').write_text(published)
        result = self.run_updater('OPERATION=extension-install; STATUS=extensions-status.json; '
                                  'fetch_extension "$STATE/extensions/list.json" alpha "$STATE/fetched"')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.disk / '.fusion-update/fetched/alpha.fusion-ext.zip').read_bytes(), offered.read_bytes())
        self.assertIn('/releases/download/extensions/' + offered.name, seen)

    def test_catalog_lists_this_systems_extensions_and_installs_one(self):
        if not shutil.which('curl'):
            self.skipTest('needs curl')
        self.install_extension(self.root)
        offered = self.package('1.0-2')
        beta = self.build(self.packages, 'beta', group='proxy', key=self.key, filename='beta-1.0-1.fusion-ext.zip')
        pro_only = self.build(self.packages, 'gamma', group=None, key=self.key, platforms=['ums9632'],
                              filename='gamma-1.0-1.fusion-ext.zip')
        source = self.serve_catalog(offered, beta, pro_only)
        result = self.run_updater(f'OPERATION=extensions; STATUS=extensions-status.json; extensions_check "{source}"')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        listed = json.loads((self.disk / '.fusion-update/extensions/list.json').read_text())
        self.assertEqual(sorted(listed['extensions']), ['alpha', 'beta'])
        alpha = listed['extensions']['alpha']
        self.assertEqual((alpha['version'], alpha['installed'], alpha['update'], alpha['kept']), ('1.0-2', '1.0-1', True, False))
        self.assertEqual(listed['extensions']['beta']['installed'], None)
        self.assertEqual(listed['target'], {'openwrt': '25.12.6', 'arch': 'aarch64_generic', 'platform': 'ums9620',
                                            'system': OLD})
        self.assertEqual(listed['installed']['alpha']['offered'], True)
        status = json.loads((self.disk / '.fusion-update/extensions-status.json').read_text())
        self.assertEqual((status['operation'], status['result']), ('extensions', 'done'))
        self.assertFalse((self.disk / '.fusion-update/status.json').exists())   # the system update's own state
        # installing downloads, checks and hands the file to mu300-ext; the list then says what is installed
        stub = self.tmp / 'stub-bin'
        stub.mkdir()
        (stub / 'mu300-ext').write_text(
            '#!/bin/sh\necho "$@" >> "$STUBLOG/mu300-ext"\n'
            # no sed -i: BSD sed (macOS) takes its next word for a backup suffix
            'f="$FUSION_ROOT/etc/mu300/extensions/alpha.json"\n'
            'sed "s/\\"1.0-1\\"/\\"1.0-2\\"/" "$f" > "$f.new" && mv "$f.new" "$f"\n')
        (stub / 'mu300-ext').chmod(0o755)
        result = self.run_updater(f'OPERATION=extension-install; STATUS=extensions-status.json; BIN="{stub}"; '
                                  'extension_install alpha')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        call = (self.tmp / 'mu300-ext').read_text().split()
        self.assertEqual(call[0], 'install')
        self.assertTrue(call[1].endswith('/extensions/download/alpha.fusion-ext.zip'))
        self.assertFalse((self.disk / '.fusion-update/extensions/download').exists())
        listed = json.loads((self.disk / '.fusion-update/extensions/list.json').read_text())
        self.assertEqual(listed['extensions']['alpha']['installed'], '1.0-2')
        result = self.run_updater('OPERATION=extension-install; STATUS=extensions-status.json; extension_install gamma')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('offers no gamma for this system', result.stderr)
        # a switch: mu300-ext gets --switch, and the status names the extension it replaced
        (stub / 'mu300-ext').write_text(
            '#!/bin/sh\necho "$@" >> "$STUBLOG/mu300-ext"\n'
            '[ "$2" != --switch ] || rm "$FUSION_ROOT/etc/mu300/extensions/alpha.json"\n')
        result = self.run_updater(f'OPERATION=extension-install; STATUS=extensions-status.json; BIN="{stub}"; '
                                  'extension_install --switch beta')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        call = (self.tmp / 'mu300-ext').read_text().splitlines()[-1].split()
        self.assertEqual(call[:2], ['install', '--switch'])
        self.assertTrue(call[2].endswith('/extensions/download/beta.fusion-ext.zip'))
        status = json.loads((self.disk / '.fusion-update/extensions-status.json').read_text(encoding='utf-8'))
        self.assertEqual(status['message'], 'beta 1.0-1 is installed; alpha was removed and its configuration deleted')
        self.assertEqual(status['message_zh'], 'beta 1.0-1 已安装；alpha 已卸载，它的配置已删除')
        result = self.run_updater('OPERATION=extension-install; STATUS=extensions-status.json; extension_install beta --force')
        self.assertIn('unknown option --force', result.stderr)
        # a package that does not match the catalog is not installed
        site = self.tmp / 'site'
        data = (site / beta.name).read_bytes()
        (site / beta.name).write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        result = self.run_updater(f'OPERATION=extension-install; STATUS=extensions-status.json; BIN="{stub}"; '
                                  'extension_install beta')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('failed its checks', result.stderr)
        self.assertEqual(len((self.tmp / 'mu300-ext').read_text().splitlines()), 2)

    def test_uploaded_package_or_bundle_and_removal(self):
        """The web page's upload: mu300-ext inspect says what the file offers (its checks are test_mu300_ext's), then
        one extension of it is installed; a file that fails the checks is deleted with mu300-ext's reason."""
        self.install_extension(self.root)
        stub = self.tmp / 'stub-bin'
        stub.mkdir()
        (stub / 'mu300-ext').write_text(
            '#!/bin/sh\necho "$@" >> "$STUBLOG/mu300-ext"\n'
            'case $1 in\n'
            'inspect) [ ! -s "$STUBLOG/inspect.err" ] || { cat "$STUBLOG/inspect.err" >&2; exit 1; }; cat "$STUBLOG/inspect.json" ;;\n'
            'install) [ "$2" != --switch ] || rm "$FUSION_ROOT/etc/mu300/extensions/alpha.json"\n'
            '    [ ! -f "$STUBLOG/install.err" ] || cat "$STUBLOG/install.err" >&2 ;;\n'
            'esac\n')
        (stub / 'mu300-ext').chmod(0o755)
        upload = self.disk / '.fusion-update/upload-extension.fusion-ext.zip'
        state = self.disk / '.fusion-update'
        upload.parent.mkdir(parents=True, exist_ok=True)
        run = lambda code: self.run_updater(f'STATUS=extensions-status.json; BIN="{stub}"; ' + code)
        log = lambda: (self.tmp / 'mu300-ext').read_text().splitlines()

        def offers(kind, **versions):
            upload.write_bytes(b'PK uploaded')
            (self.tmp / 'inspect.err').write_text('')
            info = {'kind': kind, 'signer': 'fusion-test', 'other': 0, 'file': {'bytes': 11, 'mtime': 1},
                    'extensions': {i: {'id': i, 'version': v} for i, v in versions.items()}}
            (self.tmp / 'inspect.json').write_text(json.dumps(info))
            return info

        def status():
            s = json.loads((state / 'extensions-status.json').read_text())
            return s['stage'], s['result'], s['message']
        # a package: checked, installed, the upload removed
        offers('package', alpha='1.0-2')
        result = run(f'OPERATION=extension-install-file; extension_install_file "{upload}"')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(log(), [f'inspect --json {upload}', f'install {upload}'])
        self.assertFalse(upload.exists())
        self.assertEqual(status(), ('installed', 'done', 'alpha 1.0-2 is installed'))
        result = run(f'OPERATION=extension-install-file; extension_install_file "{upload}"')
        self.assertIn('no such extension package', result.stderr)
        # an update whose services did not all restart is done, and the status names them
        offers('package', alpha='1.0-3')
        (self.tmp / 'install.err').write_text(
            'mu300-ext: cannot keep it: no space\n'
            'mu300-ext: alpha was not restarted (exit 1: no profile); try: /etc/init.d/alpha restart / alpha 未能重启\n'
            'mu300-ext: alpha_server was not restarted (not running afterwards); try: x / alpha_server 未能重启\n')
        result = run(f'OPERATION=extension-install-file; extension_install_file "{upload}"')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(status(), ('installed', 'done', 'alpha 1.0-3 is installed; alpha alpha_server did not restart '
                                                         'after the update: restart it by hand, or reboot'))
        self.assertEqual(json.loads((state / 'extensions-status.json').read_text())['message_zh'],
                         'alpha 1.0-3 已安装；alpha alpha_server 更新后没有重启成功，请手动重启它，或者重启设备')
        self.assertIn('alpha was not restarted (exit 1', result.stderr)
        (self.tmp / 'install.err').unlink()
        # what the page shows before it installs from an upload
        info = offers('bundle', alpha='1.0-2', beta='1.0-1')
        result = run(f'OPERATION=extension-inspect-file; extension_inspect_file "{upload}"')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads((state / 'extensions-upload.json').read_text()), info)
        self.assertEqual(status(), ('inspected', 'done', 'upload-extension.fusion-ext.zip is checked'))
        self.assertTrue(upload.exists())
        # a bundle needs the id of an extension it offers; nothing is installed or deleted without one
        for args, message in (('', 'name the extension to install from the bundle: alpha beta'),
                              ('gamma', 'the bundle has no gamma for this system'),
                              ('--force beta', 'unknown option --force'), ('../x', 'not an extension id')):
            with self.subTest(args):
                result = run(f'OPERATION=extension-install-file; extension_install_file "{upload}" {args}')
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertTrue(upload.exists())
        self.assertNotIn('install', [line.split()[0] for line in log()[4:]])
        # a switch to beta: mu300-ext gets --switch and the id, the status names what was replaced
        result = run(f'OPERATION=extension-install-file; extension_install_file "{upload}" beta --switch')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(log()[-1], f'install --switch {upload} beta')
        self.assertEqual(status(), ('installed', 'done', 'beta 1.0-1 is installed; alpha was removed and its configuration deleted'))
        self.assertFalse(upload.exists() or (state / 'extensions-upload.json').exists())
        # mu300-ext refuses: its reason is in the status, the upload is gone
        offers('bundle', alpha='1.0-2', beta='1.0-1')
        working = (stub / 'mu300-ext').read_text()
        (stub / 'mu300-ext').write_text(
            '#!/bin/sh\necho "$@" >> "$STUBLOG/mu300-ext"\n'
            '[ "$1" != inspect ] || { cat "$STUBLOG/inspect.json"; exit 0; }\n'
            'echo "Checking"; echo "mu300-ext: Alpha 1.0-1 has no kept package to go back to if the switch fails" >&2; exit 1\n')
        result = run(f'OPERATION=extension-install-file; extension_install_file "{upload}" beta --switch')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(status()[1:], ('failed', 'mu300-ext could not install beta 1.0-1: '
                                                  'Alpha 1.0-1 has no kept package to go back to if the switch fails'))
        self.assertIn('mu300-ext: Alpha 1.0-1 has no kept package', result.stderr)
        self.assertFalse(upload.exists())
        (stub / 'mu300-ext').write_text(working)
        # a package of another id than asked for
        offers('package', alpha='1.0-2')
        result = run(f'OPERATION=extension-install-file; extension_install_file "{upload}" beta')
        self.assertIn('is the package of alpha, not of beta', result.stderr)
        # a file mu300-ext refuses: deleted, its reason in the status, nothing installed
        for command in ('extension-inspect-file; extension_inspect_file', 'extension-install-file; extension_install_file'):
            with self.subTest(command):
                calls = len(log())
                offers('package', alpha='1.0-3')
                (self.tmp / 'inspect.err').write_text(
                    'Checking\nmu300-ext: This extension package is not signed, so its origin cannot be verified / 此扩展包没有签名\n')
                result = run(f'OPERATION={command} "{upload}"')
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('upload-extension.fusion-ext.zip is not a signed extension package or bundle for this system; '
                              'it was deleted: This extension package is not signed', result.stderr)
                self.assertFalse(upload.exists())
                self.assertEqual(len(log()), calls + 1)
                self.assertFalse((state / 'extensions-upload.json').exists())
        result = run('OPERATION=extension-remove; extension_remove alpha')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(log()[-1], 'remove alpha')
        result = run('OPERATION=extension-remove; extension_remove "../x"')
        self.assertIn('not an extension id', result.stderr)


class ExtensionSignature(ShellTest):
    """The helper's verify-extension, which mu300-ext runs for a signed extension package."""

    def test_signer_of_a_manifest_and_refusals(self):
        if not shutil.which('ssh-keygen'):
            self.skipTest('needs OpenSSH ssh-keygen')
        extension = runpy.run_path(str(TOP / 'installer/backend/extension.py'))
        helper = runpy.run_path(str(LIB_SOURCE / 'fusion_update.py'))
        self.assertEqual(helper['EXTENSION_NAMESPACE'], extension['NAMESPACE'])
        image = self.tmp / 'image'
        shutil.copytree(LIB_SOURCE, image / 'opt/mu300/lib/fusion-update')
        (image / 'opt/mu300/bin').mkdir(parents=True)
        shutil.copyfile(BIN / 'fusion-update', image / 'opt/mu300/bin/fusion-update')
        STAGE(image, TOP / 'installer/backend')
        lib = image / 'opt/mu300/lib/fusion-update'
        self.assertIn('mu300-fusion-extension', (lib / 'fusion-signers').read_text())
        key = self.tmp / 'key'
        (lib / 'fusion-signers').write_text('fusion-test namespaces="mu300-fusion-extension" %s\n' % keygen(key))
        manifest = self.tmp / 'extension.json'
        manifest.write_bytes(b'{"format": 1, "id": "alpha"}\n')

        def verify(namespace):
            Path(str(manifest) + '.sig').unlink(missing_ok=True)
            ssh_sign(key, namespace, manifest)
            return subprocess.run(['python3', str(lib / 'fusion_update.py'), 'verify-extension', str(manifest),
                                   str(manifest) + '.sig'], capture_output=True, text=True)
        good = verify('mu300-fusion-extension')
        self.assertEqual((good.returncode, json.loads(good.stdout)), (0, {'signer': 'fusion-test'}))
        wrong = verify('mu300-fusion-index')
        self.assertEqual(wrong.returncode, 1)
        self.assertEqual(wrong.stderr.strip(), 'fusion-update: Signature is for another purpose: mu300-fusion-index')
        self.assertEqual(verify('mu300-fusion-extension').returncode, 0)
        manifest.write_bytes(b'{"format": 1, "id": "beta"}\n')
        changed = subprocess.run(['python3', str(lib / 'fusion_update.py'), 'verify-extension', str(manifest),
                                  str(manifest) + '.sig'], capture_output=True, text=True)
        self.assertEqual(changed.stderr.strip(), 'fusion-update: Signature does not match the signed file')


class Commands(ShellTest):
    def test_status_json_escapes_messages(self):
        for shell in self.each_shell():
            disk = self.tmp / ('disk-' + shell[0])
            (disk / 'openwrt').mkdir(parents=True)
            code = (f'FUSION_UPDATE_SOURCED=1 . "{BIN}/fusion-update"; OPERATION=check VERSION=fusion-1.1.0; '
                    'status fetching running "a \\"quoted\\" \\\\ path$(printf "\\t")tab" "中文 \\"引号\\""')
            result = self.sh(shell, code, MU300_DISK=disk, MU300_BIN=BIN)
            self.assertEqual(result.returncode, 0, result.stderr)
            status = json.loads((disk / '.fusion-update/status.json').read_text(encoding='utf-8'))
            self.assertEqual((status['operation'], status['stage'], status['result'], status['version']),
                             ('check', 'fetching', 'running', 'fusion-1.1.0'))
            self.assertEqual(status['message'], 'a "quoted" \\ pathtab')
            self.assertEqual(status['message_zh'], '中文 "引号"')

    def test_a_failure_reports_its_chinese_message(self):
        for shell in self.each_shell():
            disk = self.tmp / ('disk-fail-' + shell[0])
            (disk / 'openwrt').mkdir(parents=True)
            code = (f'FUSION_UPDATE_SOURCED=1 . "{BIN}/fusion-update"; OPERATION=rollback STEP=writing; '
                    'fail "no previous version is kept" "没有保留上一版本"')
            result = self.sh(shell, code, MU300_DISK=disk, MU300_BIN=BIN)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('no previous version is kept', result.stderr)
            status = json.loads((disk / '.fusion-update/status.json').read_text(encoding='utf-8'))
            self.assertEqual((status['stage'], status['result'], status['message'], status['message_zh']),
                             ('writing', 'failed', 'no previous version is kept', '没有保留上一版本'))

    def test_every_message_the_pages_show_has_a_chinese_text(self):
        # the pages show a finished or failed operation's message: Chinese pages showed fusion-update's English
        # (G5 round on rc1); each fail and each final status carries its Chinese text as well
        source = (BIN / 'fusion-update').read_text(encoding='utf-8')
        fails = re.findall(r'''\bfail ("[^"]*"|'[^']*')( ("[^"]*"|'[^']*'))?''', source)
        self.assertGreater(len(fails), 60)
        self.assertEqual([f[0] for f in fails if not re.search(r'[一-鿿]', f[2])], [])
        done = re.findall(r'''\bstatus [\w${}:-]+ done (.*)$''', source, re.M)
        # a check's result waits in DONE and DONE_ZH while it refreshes the other page's data
        waiting = [d for d in done if d.startswith('"$DONE" "$DONE_ZH"')]
        results = re.findall(r'''\bDONE=("[^"]*"|'[^']+') DONE_ZH=("[^"]*"|'[^']+')''', source)
        self.assertEqual((len(waiting), len(results)), (3, 3))
        done = [d for d in done if d not in waiting] + [zh for _, zh in results]
        self.assertGreater(len(done), 9)
        self.assertEqual([d for d in done if not re.search(r'[一-鿿]|installed_message .* zh\)', d)], [])
        self.assertIn('"message_zh":"%s"', source)

    def test_mu300_update_hands_fusion_images_to_fusion_update(self):
        text = (BIN / 'mu300-update').read_text()
        block = text[text.index('case "$(installed_version)" in'):]
        self.assertIn('check) exec "${MU300_BIN:-/opt/mu300/bin}/fusion-update" check', block)
        self.assertIn('apply|boot|rollback|rollback-boot|clean)', block)
        self.assertIn('fusion-update', (BIN / 'mu300-toolkit').read_text())

    def test_fetch_keeps_the_address_the_file_is_published_at(self):
        # the last address redirected to that names the file, without its query: GitHub's release (not the signed
        # release-assets address after it) or a mirror's own redirect; else the address itself, as given (a source
        # that picks the file by its query, such as a proxy's ?url=, worked so before). A redirect loop, a redirect
        # to another protocol (a local file here) and an error fail.
        if not shutil.which('curl'):
            self.skipTest('needs curl')
        site = self.tmp / 'site'
        for folder in ('fusion-test', 'mirror/1.3.1', 'plain'):
            (site / folder).mkdir(parents=True)
            (site / folder / 'fusion-index.json').write_text('{}')
        secret = self.tmp / 'secret'
        secret.write_text('local file')
        address, _ = serve_github(self, site, moved={'/mirror/latest': '/mirror/1.3.1/fusion-index.json',
                                                      '/mirror/q': '/mirror/1.3.1/fusion-index.json?token=x/y',
                                                      '/loop/fusion-index.json': '/loop/fusion-index.json',
                                                      '/other/fusion-index.json': secret.as_uri()})
        cases = {'/releases/latest/download/fusion-index.json': '/releases/download/fusion-test/fusion-index.json',
                 '/mirror/latest': '/mirror/1.3.1/fusion-index.json',
                 '/mirror/q': '/mirror/1.3.1/fusion-index.json',
                 '/plain/fusion-index.json': '/plain/fusion-index.json',
                 '/proxy/?url=/plain/fusion-index.json': '/proxy/?url=/plain/fusion-index.json',
                 '/loop/fusion-index.json': None, '/other/fusion-index.json': None, '/missing/fusion-index.json': None}
        for shell in self.each_shell():
            disk = self.tmp / ('disk-fetch-' + shell[0])
            (disk / 'openwrt').mkdir(parents=True)
            for path, published in cases.items():
                out = disk / 'fetched'
                out.unlink(missing_ok=True)
                code = f'FUSION_UPDATE_SOURCED=1 . "{BIN}/fusion-update"; fetch "{address}{path}" "{out}" fusion-index.json'
                result = self.sh(shell, code, MU300_DISK=disk, MU300_BIN=BIN)
                if published is None:
                    self.assertNotEqual(result.returncode, 0, (shell, path, result.stdout))
                    self.assertFalse(out.exists() and 'local file' in out.read_text(), (shell, path))
                    continue
                self.assertEqual((result.returncode, result.stdout), (0, address + published), (shell, path, result.stderr))
                self.assertEqual(out.read_text(), '{}')

    def test_default_source_is_this_projects_releases(self):
        text = (BIN / 'fusion-update').read_text(encoding='utf-8')
        self.assertIn('DEFAULT_SOURCE=https://github.com/Snrat/mu300-linux-next/releases/latest/download/fusion-index.json', text)
        self.assertNotIn('dikeckaan', text)


if __name__ == '__main__':
    unittest.main()
