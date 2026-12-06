"""Assemble a generic release against the selected Android device before writes.

The on-device stage is process-local and never becomes part of a release.
The binary ADB reader verifies remote and local hashes before returning bytes.
"""
import hashlib
from io import BytesIO
from pathlib import PurePosixPath
import re
import runpy
import shlex
import stat
import tarfile


VENDOR_SCRIPT = 'mu300-vendor-from-device.sh'
PRO_MODELS = ('u30pro', 'f50pro')


def checked_archive(data):
    ramdisk, directories = {}, set()
    seen = set()
    with tarfile.open(fileobj=BytesIO(data), mode='r:') as archive:
        for member in archive:
            path = PurePosixPath(member.name.removeprefix('./'))
            name = path.as_posix()
            if (path.is_absolute() or '..' in path.parts or name in seen
                    or not (member.isdir() or member.isfile() or member.issym() or member.islnk())):
                raise ValueError('Invalid Android vendor archive entry: ' + name)
            seen.add(name)
            prefix = 'opt/mu300/android/'
            if not name.startswith(prefix):
                continue
            relative = name[len(prefix):]
            if relative == 'dev-properties' or relative.startswith('dev-properties/'):
                relative = 'dev/__properties__' + relative[len('dev-properties'):]
            target = 'android/' + relative
            if member.isdir():
                directories.add(target)
            elif member.issym():
                if relative != 'system/bin/linker64' or member.linkname != '/apex/com.android.runtime/bin/linker64':
                    raise ValueError('Unexpected link in Android boot runtime: ' + relative)
                ramdisk[target] = (member.linkname.encode(), stat.S_IFLNK | 0o777)
            else:
                if member.islnk():
                    link = PurePosixPath(member.linkname.removeprefix('./'))
                    if link.is_absolute() or '..' in link.parts or not link.as_posix().startswith(prefix):
                        raise ValueError('Invalid Android vendor hardlink')
                ramdisk[target] = (archive.extractfile(member).read(), stat.S_IFREG | (member.mode & 0o777))
    for name in ('vendor/bin/modem_control', 'apex/com.android.runtime/bin/linker64', 'linkerconfig/ld.config.txt'):
        if 'android/'+name not in ramdisk:
            raise ValueError('Android boot runtime is incomplete: ' + name)
    if not any(name.startswith('android/dev/__properties__/') for name in ramdisk):
        raise ValueError('Android property snapshot is missing')
    return directories, ramdisk


def verify_identity(saved, current):
    if saved != current:
        raise ValueError('Android build or stock boot changed since the preparation step')


def prepare(root, android, manifest, payload_file):
    dest = root/'desktop'
    descriptor = runpy.run_path(str(dest/'boot-payload.py'))
    codec = runpy.run_path(str(dest/'boot-runtime.py'))
    selector = runpy.run_path(str(dest/'model-compat.py'))['fusion_profile']
    names = ('ro.product.model', 'ro.product.device', 'ro.board.platform')
    identity = android.shell('; '.join('getprop '+n for n in names), root=False).splitlines()
    profile = selector(dict(zip(names, identity)))
    if profile != manifest.get('product', 'mu300'):
        raise ValueError('Selected Android changed or does not match the generic package')
    if android.slot not in ('a', 'b'):
        raise ValueError('Invalid Android slot')
    part = '/dev/block/by-name/boot_' + android.slot
    if android.shell('blockdev --getsize64 ' + part).strip() != str(64 << 20):
        raise ValueError('Unsupported size of target stock boot')
    template = android.read('cat ' + part, expected_size=64 << 20)
    if len(template) != 64 << 20 or template[44:55] == b'loglevel=5\0':
        raise ValueError('Active Android slot has no verified stock boot template')
    identity = {'stock_sha256': hashlib.sha256(template).hexdigest(),
                'build': android.shell('getprop ro.build.fingerprint', root=False).strip(), 'profile': profile}
    if not identity['build']:
        raise ValueError('Missing Android build fingerprint')
    boot = root/descriptor['boot_member'](manifest)
    bound = codec['generic_image'](template, boot.read_bytes())
    # Verify the slot control and both endpoints before staging any filesystem.
    live = android.live()
    if len(live) != 32:
        raise ValueError('Incomplete target boot control')
    builder = runpy.run_path(str(dest/'files/boot/build-boot-image.py'))
    builder['bootloader_control'](b'\0'*2048+live)
    platform = 'u30pro' if profile in PRO_MODELS else 'mu300'
    if platform == 'u30pro':
        android.push(payload_file(root, 'u30pro-map.tsv'), 'u30pro-map.tsv')
    android.push(payload_file(root, VENDOR_SCRIPT), VENDOR_SCRIPT)
    stage = shlex.quote(android.p)
    prepared = 'set -eu; umask 077; stage='+stage+'; '
    prepared += 'mkdir "$stage/vendor" "$stage/vendor-tmp"; chmod 700 "$stage/vendor" "$stage/vendor-tmp"; '
    # The 0700 stage directories are the private boundary. The tree inside is
    # merged into the rootfs as it is, so it is built with the umask of a direct
    # installation: under 077 its lib/ and opt/ were 0700 and closed /lib to
    # every service that does not run as root.
    prepared += ('(umask 022; MU300_PLATFORM='+platform+' MU300_VENDOR_PRECHECK=1 TMPDIR="$stage/vendor-tmp" '
                 'MU300_PAYLOAD_DIR="$stage" sh "$stage/'+VENDOR_SCRIPT+'" "$stage/vendor" openwrt); '
                 'rmdir "$stage/vendor-tmp"; ')
    prepared += ('(cd "$stage/vendor" && find . -type f -exec sha256sum {} +) > "$stage/vendor.sha256"; '
                 'test -s "$stage/vendor.sha256"; ')
    if platform == 'mu300':
        prepared += 'tar -cf "$stage/vendor.tar" -C "$stage/vendor" .; '
    prepared += 'sha256sum "$stage/vendor.sha256"'
    output = android.shell(prepared).splitlines()
    checksum = output[-1].split()[0] if output else ''
    if not re.fullmatch('[a-f0-9]{64}', checksum):
        raise ValueError('Target vendor preflight did not produce a checksum')
    if platform == 'u30pro':
        import xml.etree.ElementTree as xml
        for name in ('modem_cp_info.xml', 'modem_sp_info.xml', 'modem_ch_info.xml'):
            source = stage+'/vendor/opt/mu300/vendor/u30pro/modem/'+name
            size = int(android.shell('stat -c %s '+source).strip())
            if not 0 < size <= 1 << 20:
                raise ValueError('Target modem XML is missing or oversized: ' + name)
            content = android.read('cat '+source, expected_size=size)
            try:
                if len(content) != size:
                    raise ValueError('Incomplete target modem XML: ' + name)
                xml.fromstring(content)
            except xml.ParseError as error:
                raise ValueError('Invalid target modem XML: ' + name) from error
    if platform == 'mu300':
        source = stage+'/vendor.tar'
        size = int(android.shell('stat -c %s ' + source).strip())
        if not 0 < size < 192 << 20:
            raise ValueError('Target vendor archive is missing or oversized')
        data = android.read('cat ' + source, expected_size=size)
        if len(data) != size:
            raise ValueError('Incomplete target vendor archive')
        directories, entries = checked_archive(data)
        extra = builder['lz4_legacy'](builder['cpio_archive'](directories, entries))
        bound = codec['generic_image'](template, boot.read_bytes(), extra)
        android.shell('rm -f ' + source)
    android.vendor_checksum = checksum
    android.generic_base = bound
    android.vendor_identity = identity
    return live
