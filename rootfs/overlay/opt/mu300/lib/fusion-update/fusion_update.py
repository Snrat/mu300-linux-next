#!/usr/bin/env python3
"""Byte-level steps of fusion-update: release checks, bundle composition and the Linux boot.

fusion-update (sh) runs an update and owns the order of its steps; this helper does what the
shell cannot. It checks SSH signatures (fusion_signature.py): of the signed release index
(fusion_index.py), and for mu300-ext of an extension package's manifest; composes this model's
release from the universal bundle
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
PERSIST = 48 << 20  # the persistent init log fills a MU300 Linux boot from here
LINUX_SENTINEL = b'loglevel=5\0'
# Files of the installed boot's desktop segment that belong to this installation, not to a release:
# they are carried into the new boot unchanged.
ROLE_FILES = ('etc/mu300-desktop-root-mode', 'etc/mu300-desktop-identity')
UPDATABLE_MODES = ('sd', 'part', 'data-image', 'legacy')
# The namespace of an extension package's signature (installer/backend/extension.py NAMESPACE).
EXTENSION_NAMESPACE = 'mu300-fusion-extension'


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


def verify_extension(manifest_file, signature_file):
    """The signer of an extension package's manifest (mu300-ext unpacks both members; the
    manifest lists every APK's SHA-256, which mu300-ext has already checked)."""
    signature = module('fusion_signature.py')
    armored = Path(signature_file).read_bytes().decode('utf-8', 'replace')
    signer = signature['verify'](Path(manifest_file).read_bytes(), armored, signers(), EXTENSION_NAMESPACE)
    return {'signer': signer}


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


def read_partition(path, size=None):
    with Path(path).open('rb') as stream:
        data = stream.read() if size is None else stream.read(size)
    if size is not None and len(data) != size:
        raise ValueError(f'{path} is not {size} bytes long')
    return data


def digest(data, kind):
    """What a write owns: a MU300 Linux boot up to the persistent log at 48 MiB plus its footer (the
    log between them changes on every boot); a native container whole."""
    if kind == 'generic':
        return hashlib.sha256(bytes(data[:PERSIST]) + bytes(data[-64:])).hexdigest()
    return hashlib.sha256(data).hexdigest()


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


def ram_files(codec, ram, wanted):
    """{name: (data, mode)} of a ramdisk's files that WANTED accepts; a later segment's file wins."""
    found = {}
    for archive in codec['archives'](ram):
        for name, data, mode in codec['entries'](archive):
            if wanted(name):
                found[name] = (data, mode)
    return found


def desktop_segment(boot_image, assets, android, carried):
    """The release's desktop segment with this installation's files carried over unchanged."""
    mode = carried.get('etc/mu300-desktop-root-mode', (b'', 0))[0].decode().strip()
    if mode not in UPDATABLE_MODES:
        raise ValueError(f'The installed boot is in mode {mode or "unknown"!r}: finish or repair the installation '
                         'with the desktop installer first; nothing was written')
    missing = [name for name in boot_image.CONTROL_FILES if name not in carried]
    if missing:
        raise ValueError('The installed boot lacks its boot-control records: ' + ', '.join(missing))
    identity = carried.get('etc/mu300-desktop-identity')
    dirs, files = boot_image.desktop_files(assets, mode, android,
                                           identity=identity[0].decode().rstrip('\n') if identity else None)
    for name in ('etc/mu300-desktop-identity', 'etc/mu300-android-slot'):
        if (name in files or name in carried) and files.get(name) != carried.get(name):
            raise ValueError(f'/{name} of the installation cannot be carried over unchanged; nothing was written')
    for name in boot_image.CONTROL_FILES:
        files[name] = carried[name]
    builder = boot_image.builder_module(assets)
    return mode, files, builder.lz4_literal(builder.cpio_archive(dirs, files))


def generic_boot(root, codec, boot_image, desktop, payload, linux, android):
    """MU300: one 64 MiB Linux boot from the stock template, the release and the Android runtime frame."""
    current = read_partition(codec['partition_device'](root, 'boot_' + linux), BOOT_SIZE)
    template = read_partition(codec['partition_device'](root, 'boot_' + android), BOOT_SIZE)
    if current[44:55] != LINUX_SENTINEL:
        raise ValueError(f'boot_{linux} does not hold an installed Linux boot; nothing was written')
    if template[44:55] == LINUX_SENTINEL:
        raise ValueError(f'boot_{android} is not the stock Android boot; nothing was written')
    segment, android_entries = android_segment(codec, current)
    wanted = set(ROLE_FILES) | set(boot_image.CONTROL_FILES)
    carried = codec['metadata'](current, FAMILY, lambda name: name in wanted)
    mode, files, desktop_ram = desktop_segment(boot_image, desktop / 'files/boot', android, carried)
    image = boot_image.append_segment(codec['generic_image'](template, payload, segment), desktop_ram)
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
    plan = {'kind': 'generic', 'mode': mode, 'android_entries': android_entries,
            'android_segment_sha256': hashlib.sha256(segment).hexdigest(),
            'template_sha256': hashlib.sha256(template).hexdigest(),
            'image_end': struct.unpack_from('>Q', image, len(image) - 52)[0]}
    return {'boot': (current, image)}, plan


def native_boot(root, codec, boot_image, desktop, payload, linux, android):
    """U30 Pro / F50 Pro: the Linux slot's boot, vendor_boot and init_boot built from the Android slot's
    containers as the desktop installer builds them, and the Android slot's dtbo."""
    device = lambda name: codec['partition_device'](root, name)
    names = tuple(codec['NATIVE_IMAGES']) + ('dtbo',)
    templates = {name: read_partition(device(name + '_' + android)) for name in names}
    current = {name: read_partition(device(name + '_' + linux)) for name in names}
    if len(templates['boot']) != BOOT_SIZE or templates['boot'][44:55] == LINUX_SENTINEL:
        raise ValueError(f'boot_{android} is not the stock 64 MiB Android boot; nothing was written')
    if current['boot'][44:55] != LINUX_SENTINEL:
        raise ValueError(f'boot_{linux} does not hold an installed Linux boot; nothing was written')
    _, ram = codec['native_boot_parts'](current['boot'])
    wanted = set(ROLE_FILES) | set(boot_image.CONTROL_FILES) | {'etc/mu300-android-slot'}
    carried = ram_files(codec, ram, lambda name: name in wanted)
    if carried.get('etc/mu300-android-slot', (b'', 0))[0] != (android + '\n').encode():
        raise ValueError('The installed boot names another Android slot; nothing was written')
    mode, files, desktop_ram = desktop_segment(boot_image, desktop / 'files/boot', android, carried)
    canonical = boot_image.append_segment(codec['generic_image'](templates['boot'], payload), desktop_ram)
    outputs = codec['native_images'](canonical, {name: templates[name] for name in codec['NATIVE_IMAGES']})
    outputs['dtbo'] = templates['dtbo']
    for name in names:
        if len(outputs[name]) != len(current[name]):
            raise ValueError(f'The new {name} does not fit {name}_{linux}; nothing was written')
    kernel, ram = codec['native_boot_parts'](outputs['boot'])
    if kernel != codec['generic_parts'](payload)[0]:
        raise ValueError('The new boot does not hold the release kernel')
    check = ram_files(codec, ram, lambda name: name in wanted or name == 'init')
    if check.get('init') != files['init'] or any(check.get(name) != carried[name] for name in carried):
        raise ValueError('The new boot does not carry the installation files unchanged; nothing was written')
    if codec['native_vendor_parts'](outputs['vendor_boot'])[0] != ram:
        raise ValueError('The new vendor_boot does not hold the new ramdisk')
    plan = {'kind': 'native', 'mode': mode,
            'template_sha256': {name: hashlib.sha256(data).hexdigest() for name, data in templates.items()}}
    return {name: (current[name], outputs[name]) for name in names}, plan


def boot_prepare(root, release, state):
    """Build the new Linux boot from RELEASE and the installed one; stage it with a backup and a plan."""
    root, release, state = Path(root), Path(release), Path(state)
    manifest = json.loads((release / 'desktop/manifest.json').read_text(encoding='utf-8'))
    if manifest.get('format') != 3:
        raise ValueError('This updater installs generic releases (format 3) only')
    desktop = release / 'desktop'
    codec_file = desktop / 'boot-runtime.py'
    codec = runpy.run_path(str(codec_file))
    boot_image = load_module('fusion_update_boot_image', desktop / 'boot_image.py')
    member = runpy.run_path(str(desktop / 'boot-payload.py'))['boot_member'](manifest)
    payload = (release / member).read_bytes()
    linux = codec['linux_slot'](root, FAMILY)
    android = 'a' if linux == 'b' else 'b'
    native = manifest.get('platform') == 'u30pro'
    if native != (desktop / 'files/boot/native-u30pro').is_file():
        raise ValueError('The release does not say consistently whether its boot is native')
    build = native_boot if native else generic_boot
    images, plan = build(root, codec, boot_image, desktop, payload, linux, android)
    kind = plan['kind']
    boot = state / 'boot'
    if boot.exists():
        shutil.rmtree(boot)
    boot.mkdir(parents=True)
    rows = []
    for name, (previous, new) in images.items():
        for which, data in (('new', new), ('previous', previous)):
            with (boot / f'{name}.{which}.img').open('xb') as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        rows.append({'name': name, 'device': f'{name}_{linux}', 'bytes': len(new),
                     'previous_sha256': digest(previous, kind), 'new_sha256': digest(new, kind)})
    shutil.copyfile(codec_file, boot / 'boot-codec.py')
    plan.update({'format': 2, 'family': FAMILY, 'linux_slot': linux, 'images': rows})
    (boot / 'plan.json').write_text(json.dumps(plan, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    return plan


def write_full(device, data):
    """Write a native container whole, then read it back."""
    with Path(device).open('r+b', buffering=0) as stream:
        view = memoryview(data)
        for at in range(0, len(data), 1 << 20):
            chunk = view[at:at + (1 << 20)]
            while chunk:
                count = stream.write(chunk)
                if not count:
                    raise OSError('Short boot write')
                chunk = chunk[count:]
        os.fsync(stream.fileno())
    if read_partition(device, len(data)) != data:
        raise ValueError(f'{device} readback differs')


def boot_write(root, state, which='new', folder='boot', after_failure=False):
    """Write the staged boot (new) or its backup (previous) to the Linux slot, with readback.

    FOLDER is boot/ while an update runs and rollback/ for the boot kept from the last update.
    Every partition must still hold one of its two planned images before the first write.
    AFTER_FAILURE restores the backup over whatever an interrupted write of this same run left."""
    boot = Path(state) / folder
    plan = json.loads((boot / 'plan.json').read_text(encoding='utf-8'))
    if plan.get('format') != 2 or plan.get('kind') not in ('generic', 'native'):
        raise ValueError('Unknown boot plan; nothing was written')
    kind = plan['kind']
    codec = runpy.run_path(str(boot / 'boot-codec.py'))
    if after_failure and which != 'previous':
        raise ValueError('Only the backup is restored after a failed write')
    if codec['linux_slot'](root, FAMILY) != plan['linux_slot']:
        raise ValueError('The Linux slot changed since the boot was prepared; nothing was written')
    targets = []
    for row in plan['images']:
        if not row['device'].endswith('_' + plan['linux_slot']):
            raise ValueError('The boot plan names a partition outside the Linux slot')
        data = (boot / f'{row["name"]}.{which}.img').read_bytes()
        expected = row[which + '_sha256']
        if len(data) != row['bytes'] or digest(data, kind) != expected:
            raise ValueError(f'The staged {which} {row["name"]} changed since it was prepared; nothing was written')
        device = codec['partition_device'](root, row['device'])
        content = read_partition(device)
        if len(content) != row['bytes']:
            raise ValueError(f'{row["device"]} changed size; nothing was written')
        before = digest(content, kind)
        del content
        if before not in (row['previous_sha256'], row['new_sha256']) and not after_failure:
            raise ValueError(f'{row["device"]} changed since the boot was prepared; nothing was written')
        targets.append((row, device, data, before == expected))
    written = []
    for row, device, data, current in targets:
        if current:
            continue
        if kind == 'generic':
            codec['write'](device, data, FAMILY)
        else:
            write_full(device, data)
        written.append(row['device'])
    return {'written': which, 'devices': written, 'kind': kind}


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
    seven = actions.add_parser('verify-extension', help="an extension package's manifest signature (mu300-ext)")
    seven.add_argument('manifest')
    seven.add_argument('signature')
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
        elif args.action == 'verify-extension':
            result = verify_extension(args.manifest, args.signature)
        else:
            result = boot_write(args.root, args.state, args.image, args.folder, args.after_failure)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as error:
        print(f'fusion-update: {error}', file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
