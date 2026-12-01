#!/usr/bin/env python3
"""Byte-level steps of fusion-update: release checks, bundle composition and the Linux boot.

fusion-update (sh) runs an update and owns the order of its steps; this helper does what the
shell cannot. It checks SSH signatures (fusion_signature.py) and the signed release index
(fusion_index.py), composes this model's release from the universal bundle
(fusion_components.py), and builds and writes the Linux boot with the boot codec and desktop
segment builder of the release being installed. These modules and fusion-signers are staged next
to this file when the image is built (tools/stage-fusion-update.py).

Every device path is under --root (/ on the device, a fixture directory in tests). Standard
library only. Results are printed as one JSON object; errors go to stderr with exit status 1.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import runpy
import shutil
import struct
import sys
import zipfile

HERE = Path(__file__).resolve().parent
FAMILY = 'mu300'
BOOT_SIZE = 64 << 20
LINUX_SENTINEL = b'loglevel=5\0'
# Files of the installed boot's desktop segment that belong to this installation, not to a release:
# they are carried into the new boot unchanged.
ROLE_FILES = ('etc/mu300-desktop-root-mode', 'etc/mu300-desktop-identity')
UPDATABLE_MODES = ('sd', 'part', 'data-image', 'legacy')


def module(name):
    return runpy.run_path(str(HERE / name))


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def signers():
    return (HERE / 'fusion-signers').read_text(encoding='utf-8')


def installed(root):
    """(profile, release version, private version) of the running system."""
    record = json.loads((Path(root) / 'etc/mu300/release.json').read_text(encoding='utf-8'))
    index = module('fusion_index.py')
    # image_version is <profile>-<private version>; older records may lack the second field.
    private = record.get('private_version') or str(record.get('image_version', '')).partition('-')[2]
    return record.get('profile'), index['release_version'](private), private


def newer(candidate, current):
    key = module('fusion_index.py')['version_key']
    return key(candidate) > key(current)


# --- the release ------------------------------------------------------------------------------

def verify_index(root, index_file, signature_file):
    index_mod, signature = module('fusion_index.py'), module('fusion_signature.py')
    profile, current, _ = installed(root)
    armored = Path(signature_file).read_text(encoding='ascii') if Path(signature_file).is_file() else None
    index, signer = index_mod['load'](Path(index_file).read_bytes(), armored, signers(), signature['verify'])
    if profile not in index['models']:
        raise ValueError(f'Release {index["version"]} has no image for this model ({profile})')
    return {'version': index['version'], 'installed': current, 'newer': newer(index['version'], current),
            'published': index['published'], 'bundle': index['bundle'], 'notes': index['notes'],
            'image_version': index['models'][profile]['image_version'], 'signer': signer}


def open_bundle(bundle):
    archive = zipfile.ZipFile(bundle)

    def open_member(name, limit):
        info = archive.getinfo(name)
        if info.file_size > limit:
            raise ValueError('Bundle member is larger than allowed: ' + name)
        return archive.open(info)
    return archive, open_member


def verify_bundle(root, bundle, index_file=None, signature_file=None, allow_same=False):
    """The signed catalog of BUNDLE for this model, checked against the signed index when given."""
    components, signature = module('fusion_components.py'), module('fusion_signature.py')
    profile, current, _ = installed(root)
    expected = None
    if index_file:
        expected = verify_index(root, index_file, signature_file)
        if (Path(bundle).stat().st_size != expected['bundle']['bytes']
                or sha256_file(bundle) != expected['bundle']['sha256']):
            raise ValueError('The downloaded bundle differs from the size or SHA-256 in the signed index')
    archive, _ = open_bundle(bundle)
    with archive:
        names = set(archive.namelist())
        if signature['SIGNATURE_MEMBER'] not in names:
            raise ValueError('This bundle is not signed; fusion-update installs signed releases only')
        catalog_bytes = archive.read(components['CATALOG'])
        armored = archive.read(signature['SIGNATURE_MEMBER']).decode('ascii')
    signer = signature['verify'](catalog_bytes, armored, signers())
    catalog = components['check_catalog'](json.loads(catalog_bytes))
    if expected and catalog['version'] != expected['version']:
        raise ValueError('The bundle is not the release the index describes')
    if profile not in catalog['payloads']:
        raise ValueError(f'The bundle has no image for this model ({profile})')
    version = catalog['version']
    if not newer(version, current) and not (allow_same and version == current):
        raise ValueError(f'{version} is not newer than the installed {current}; '
                         'an older release is installed only by rolling back')
    payload = catalog['payloads'][profile]
    return {'version': version, 'installed': current, 'profile': profile, 'signer': signer,
            'image_version': payload['image_version'], 'kernel_release': payload['kernel_release']}


def compose(root, bundle, out):
    """This model's release directory from BUNDLE (verified again here)."""
    components = module('fusion_components.py')
    checked = verify_bundle(root, bundle, allow_same=True)
    out = Path(out)
    if out.exists():
        raise ValueError(f'{out} already exists')
    out.mkdir(parents=True)
    archive, open_member = open_bundle(bundle)
    with archive:
        catalog = components['check_catalog'](json.loads(archive.read(components['CATALOG'])))
        components['compose'](open_member, catalog, checked['profile'], out)
    release = json.loads((out / 'desktop/release.json').read_text(encoding='utf-8'))
    if release.get('profile') != checked['profile'] or release.get('image_version') != checked['image_version']:
        raise ValueError('The composed release does not match the catalog')
    checked['rootfs'] = str(out / components['ROOTFS'])
    return checked


# --- the Linux boot ---------------------------------------------------------------------------

def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


def read_partition(path, size=BOOT_SIZE):
    with Path(path).open('rb') as stream:
        data = stream.read(size)
    if len(data) != size:
        raise ValueError(f'{path} is not {size} bytes long')
    return data


def frames(codec, ram):
    """[(start, end)] of the LZ4 legacy frames that make up a boot ramdisk."""
    at, result = 0, []
    while at < len(ram):
        if ram[at:at + 4] != codec['MAGIC']:
            raise ValueError('The installed boot ramdisk is not a sequence of LZ4 legacy frames')
        start, at = at, at + 4
        while at < len(ram) and ram[at:at + 4] != codec['MAGIC']:
            if at + 4 > len(ram):
                raise ValueError('Truncated LZ4 frame in the installed boot')
            size = struct.unpack_from('<I', ram, at)[0]
            at += 4
            if not size:
                break
            if size > 9 << 20 or at + size > len(ram):
                raise ValueError('Invalid LZ4 block in the installed boot')
            at += size
        result.append((start, at))
    return result


def android_segment(codec, current):
    """The installed boot's Android runtime frame, byte for byte, and its entry count.

    Exactly one frame may hold only android/ entries (and the kernel's dev/console); anything
    else - none, two, or one mixed with other files - stops the update before any write."""
    kernel, size = struct.unpack_from('<II', current, 8)
    start = 4096 + ((kernel + 4095) & ~4095)
    ram = current[start:start + size]
    found = []
    for begin, end in frames(codec, ram):
        names = [name for data in codec['archives'](ram[begin:end]) for name, _, _ in codec['entries'](data)]
        payload = [n for n in names if n not in ('dev', 'dev/console')]
        if payload and all(n == 'android' or n.startswith('android/') for n in payload):
            found.append((bytes(ram[begin:end]), len(payload), payload))
    if len(found) != 1:
        raise ValueError(f'Cannot identify the Android runtime segment of the installed boot ({len(found)} candidates); '
                         'nothing was written / 无法确定当前 boot 中的 Android 运行库段，未写入')
    segment, count, payload = found[0]
    if 'android/vendor/bin/modem_control' not in payload:
        raise ValueError('The Android runtime segment of the installed boot is incomplete; nothing was written')
    return segment, count


def boot_prepare(root, release, state):
    """Build the new Linux boot from RELEASE and the installed one; stage it with a backup and a plan."""
    root, release, state = Path(root), Path(release), Path(state)
    manifest = json.loads((release / 'desktop/manifest.json').read_text(encoding='utf-8'))
    if manifest.get('product', 'mu300') != 'mu300' or manifest.get('format') != 3:
        raise ValueError('This updater writes the generic MU300 boot only (format 3); '
                         'the U30 Pro / F50 Pro native boot is not supported here yet')
    desktop = release / 'desktop'
    codec_file = desktop / 'boot-runtime.py'
    codec = runpy.run_path(str(codec_file))
    boot_image = load_module('fusion_update_boot_image', desktop / 'boot_image.py')
    member = runpy.run_path(str(desktop / 'boot-payload.py'))['boot_member'](manifest)
    payload = (release / member).read_bytes()
    linux = codec['linux_slot'](root, FAMILY)
    android = 'a' if linux == 'b' else 'b'
    current_device = codec['partition_device'](root, 'boot_' + linux)
    template_device = codec['partition_device'](root, 'boot_' + android)
    current = read_partition(current_device)
    template = read_partition(template_device)
    if current[44:55] != LINUX_SENTINEL:
        raise ValueError(f'boot_{linux} does not hold an installed Linux boot; nothing was written')
    if template[44:55] == LINUX_SENTINEL:
        raise ValueError(f'boot_{android} is not the stock Android boot; nothing was written')
    segment, android_entries = android_segment(codec, current)
    wanted = set(ROLE_FILES) | set(boot_image.CONTROL_FILES)
    carried = codec['metadata'](current, FAMILY, lambda name: name in wanted)
    mode = carried.get('etc/mu300-desktop-root-mode', (b'', 0))[0].decode().strip()
    if mode not in UPDATABLE_MODES:
        raise ValueError(f'The installed boot is in mode {mode or "unknown"!r}: finish or repair the installation '
                         'with the desktop installer first; nothing was written')
    missing = [name for name in boot_image.CONTROL_FILES if name not in carried]
    if missing:
        raise ValueError('The installed boot lacks its boot-control records: ' + ', '.join(missing))
    identity = carried.get('etc/mu300-desktop-identity')
    dirs, files = boot_image.desktop_files(desktop / 'files/boot', mode, android,
                                           identity=identity[0].decode().rstrip('\n') if identity else None)
    if identity and files.get('etc/mu300-desktop-identity') != identity:
        raise ValueError('The installation identity cannot be carried over unchanged')
    for name in boot_image.CONTROL_FILES:
        files[name] = carried[name]
    builder = boot_image.builder_module(desktop / 'files/boot')
    base = codec['generic_image'](template, payload, segment)
    image = boot_image.append_segment(base, builder.lz4_literal(builder.cpio_archive(dirs, files)))
    # Read the result back through the codec before anything is written.
    codec['layout'](image, FAMILY)
    check = codec['metadata'](image, FAMILY, lambda name: name in wanted or name == 'init'
                              or name == 'android/vendor/bin/modem_control')
    if check.get('init') != files['init'] or any(check.get(name) != carried[name] for name in carried):
        raise ValueError('The new boot does not carry the installation files unchanged; nothing was written')
    if 'android/vendor/bin/modem_control' not in check:
        raise ValueError('The new boot lost the Android runtime; nothing was written')
    kernel = codec['generic_parts'](payload)[0]
    if image[4096:4096 + len(kernel)] != kernel:
        raise ValueError('The new boot does not hold the release kernel')
    boot = state / 'boot'
    if boot.exists():
        shutil.rmtree(boot)
    boot.mkdir(parents=True)
    for name, data in (('new.img', image), ('previous.img', current)):
        with (boot / name).open('xb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    shutil.copyfile(codec_file, boot / 'boot-codec.py')
    plan = {'format': 1, 'family': FAMILY, 'linux_slot': linux, 'device': 'boot_' + linux,
            'mode': mode, 'previous_sha256': hashlib.sha256(current).hexdigest(),
            'new_sha256': hashlib.sha256(image).hexdigest(),
            'android_segment_sha256': hashlib.sha256(segment).hexdigest(), 'android_entries': android_entries,
            'template_sha256': hashlib.sha256(template).hexdigest(),
            'image_end': struct.unpack_from('>Q', image, len(image) - 52)[0]}
    (boot / 'plan.json').write_text(json.dumps(plan, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    return plan


def boot_write(root, state, which='new', folder='boot', after_failure=False):
    """Write the staged boot (new) or its backup (previous) to the Linux slot, with readback.

    FOLDER is boot/ while an update runs and rollback/ for the boot kept from the last update.
    Normally the partition must still hold one of the two planned images. AFTER_FAILURE restores
    the backup over whatever an interrupted write of this same run left there."""
    boot = Path(state) / folder
    plan = json.loads((boot / 'plan.json').read_text(encoding='utf-8'))
    codec = runpy.run_path(str(boot / 'boot-codec.py'))
    image = (boot / (which + '.img')).read_bytes()
    expected = plan['new_sha256' if which == 'new' else 'previous_sha256']
    if hashlib.sha256(image).hexdigest() != expected:
        raise ValueError(f'The staged {which} boot changed since it was prepared; nothing was written')
    if codec['linux_slot'](root, FAMILY) != plan['linux_slot']:
        raise ValueError('The Linux slot changed since the boot was prepared; nothing was written')
    device = codec['partition_device'](root, plan['device'])
    if after_failure and which != 'previous':
        raise ValueError('Only the backup is restored after a failed write')
    before = hashlib.sha256(read_partition(device)).hexdigest()
    other = plan['previous_sha256' if which == 'new' else 'new_sha256']
    if before not in (expected, other) and not after_failure:
        raise ValueError(f'{plan["device"]} changed since the boot was prepared; nothing was written')
    codec['write'](device, image, FAMILY)
    return {'written': which, 'device': plan['device'], 'sha256': expected}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--root', default='/')
    actions = parser.add_subparsers(dest='action', required=True)
    one = actions.add_parser('verify-index')
    one.add_argument('index')
    one.add_argument('signature')
    two = actions.add_parser('verify-bundle')
    two.add_argument('bundle')
    two.add_argument('--index')
    two.add_argument('--signature')
    three = actions.add_parser('compose')
    three.add_argument('bundle')
    three.add_argument('--out', required=True)
    four = actions.add_parser('boot-prepare')
    four.add_argument('--release', required=True)
    four.add_argument('--state', required=True)
    five = actions.add_parser('boot-write')
    five.add_argument('--state', required=True)
    five.add_argument('--image', choices=('new', 'previous'), default='new')
    five.add_argument('--folder', choices=('boot', 'rollback'), default='boot')
    five.add_argument('--after-failure', action='store_true')
    six = actions.add_parser('get', help='print one field of a JSON file (dotted path)')
    six.add_argument('file')
    six.add_argument('path')
    args = parser.parse_args(argv)
    try:
        if args.action == 'get':
            value = json.loads(Path(args.file).read_text(encoding='utf-8'))
            for key in args.path.split('.'):
                value = value[key]
            print(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False))
            return 0
        if args.action == 'verify-index':
            result = verify_index(args.root, args.index, args.signature)
        elif args.action == 'verify-bundle':
            result = verify_bundle(args.root, args.bundle, args.index, args.signature)
        elif args.action == 'compose':
            result = compose(args.root, args.bundle, args.out)
        elif args.action == 'boot-prepare':
            result = boot_prepare(args.root, args.release, args.state)
        else:
            result = boot_write(args.root, args.state, args.image, args.folder, args.after_failure)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as error:
        print(f'fusion-update: {error}', file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
