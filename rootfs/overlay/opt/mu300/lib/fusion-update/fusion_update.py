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
import base64
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import struct
import sys
import tarfile
import zipfile

HERE = Path(__file__).resolve().parent
FAMILY = 'mu300'
BOOT_SIZE = 64 << 20
PERSIST = 48 << 20  # the persistent init log fills a Linux boot from here, on every model (early-recorder)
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


def private_version(record):
    """The build's version in an etc/mu300/release.json."""
    # image_version is <profile>-<private version>; older records may lack the second field.
    return record.get('private_version') or str(record.get('image_version', '')).partition('-')[2]


def installed(root):
    """(profile, release version, private version) of the running system."""
    record = json.loads((Path(root) / 'etc/mu300/release.json').read_text(encoding='utf-8'))
    private = private_version(record)
    return record.get('profile'), module('fusion_index.py')['release_version'](private), private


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


# --- extensions -------------------------------------------------------------------------------
# The extension packages (mu300-ext installs them) and the signed catalog of the ones on offer
# (fusion_extensions.py). A full update keeps the installed extensions: before the switch every
# one gets a package for the new system (a file the user gave, the kept copy, or the catalog's),
# and the new system installs them at its first boot (etc/mu300/extensions/pending).

EXT_DIR = 'etc/mu300/extensions'
UPK_DIR = 'etc/mu300/user-packages'
UPK_ORPH = 'etc/mu300/orphaned-config'
_RECORD = re.compile(r'[a-z][a-z0-9_-]{0,31}')


def extension_lib():
    loaded = sys.modules.get('mu300_extension')
    if loaded is None:
        spec = importlib.util.spec_from_file_location('mu300_extension', HERE / 'extension.py')
        loaded = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = loaded
        spec.loader.exec_module(loaded)
    return loaded


def release_of(text):
    """The release of a system from its etc/mu300/release.json (fusion-1.3.4), None when it does not say."""
    try:
        return module('fusion_index.py')['release_version'](private_version(json.loads(text)))
    except (AttributeError, TypeError, ValueError):
        return None


def target_of(files):
    """(OpenWrt release, package architecture, platform) from a system's files, read as mu300-ext reads them."""
    release = re.search(r"^DISTRIB_RELEASE='([^']*)'", files.get('etc/openwrt_release') or '', re.M)
    arch = ((files.get('etc/apk/arch') or '').splitlines() or [''])[0].strip()
    if not release or not release[1] or not arch:
        raise ValueError('The system has no OpenWrt version or package architecture')
    marker = files.get('etc/mu300/platform')
    if marker is not None and marker.strip() != 'u30pro':
        raise ValueError('Unknown platform marker: ' + marker.strip())
    return {'openwrt': release[1], 'arch': arch, 'platform': 'ums9632' if marker is not None else 'ums9620',
            'system': release_of(files.get('etc/mu300/release.json'))}


TARGET_FILES = ('etc/openwrt_release', 'etc/apk/arch', 'etc/mu300/platform', 'etc/mu300/release.json')


def system_target(root):
    files = {}
    for name in TARGET_FILES:
        path = Path(root) / name
        if path.is_file():
            files[name] = path.read_text(encoding='utf-8', errors='replace')
    return target_of(files)


def rootfs_target(tarball):
    """The target of a release's root filesystem archive (mu300-openwrt.tar.gz)."""
    files = {}
    with tarfile.open(tarball, 'r:gz') as tar:
        for member in tar:
            name = member.name.removeprefix('./')
            if name in TARGET_FILES and member.isfile() and member.size < 65536:
                files[name] = tar.extractfile(member).read().decode('utf-8', 'replace')
                if len(files) == len(TARGET_FILES):
                    break
    return target_of(files)


def extension_records(system):
    """{id: record} of the extensions mu300-ext installed in SYSTEM (unreadable ones stop: they are installed)."""
    found = {}
    folder = Path(system) / EXT_DIR
    for path in sorted(folder.glob('*.json')) if folder.is_dir() else []:
        ident = path.name[:-5]
        if not _RECORD.fullmatch(ident) or ident == 'last-install':
            continue
        try:
            record = json.loads(path.read_text(encoding='utf-8'))
        except ValueError:
            record = None
        if not isinstance(record, dict) or record.get('id') != ident or not isinstance(record.get('packages'), list):
            raise ValueError(f'Unreadable extension record /{EXT_DIR}/{path.name}; repair or remove it first')
        found[ident] = record
    return found


def compatible(ext, target, installing=False):
    lib = extension_lib()
    lib.check_compatibility(ext, target['openwrt'], target['arch'], target['platform'])
    lib.check_system(ext, target['system'], installing)


def needs_system(entry, system):
    """The release a catalog entry's package needs when SYSTEM (None: unknown) is older, else None."""
    wanted = entry.get('min_system')
    return wanted if wanted and (system is None or newer(wanted, system)) else None


def verify_catalog(catalog_file, signature_file):
    catalogs, signature = module('fusion_extensions.py'), module('fusion_signature.py')
    armored = Path(signature_file).read_text(encoding='ascii') if Path(signature_file).is_file() else None
    return catalogs['load'](Path(catalog_file).read_bytes(), armored, signers(), signature['verify'])


def extensions_catalog(root, catalog_file, signature_file, rootfs=None):
    """The signed catalog's extensions for this system (or the system in ROOTFS), keyed by id, with
    what is installed here: its version, whether the catalog has another build, and a kept copy; needs_system
    names the newer release that system must be updated to before the package can be installed."""
    catalogs = module('fusion_extensions.py')
    catalog, signer = verify_catalog(catalog_file, signature_file)
    target = rootfs_target(rootfs) if rootfs else system_target(root)
    offered = catalogs['select'](catalog, target['openwrt'], target['arch'], target['platform'])
    records = extension_records(root)
    rows = {}
    for ident, entry in offered.items():
        record = records.get(ident)
        rows[ident] = dict(entry, installed=record.get('version') if record else None,
                           update=bool(record) and record.get('manifest_sha256') != entry['manifest_sha256'],
                           needs_system=needs_system(entry, target['system']),
                           kept=(Path(root) / EXT_DIR / 'packages' / (ident + '.fusion-ext.zip')).is_file())
    installed = {i: {'version': r.get('version'), 'name': r.get('name', i), 'group': r.get('group'),
                     'offered': i in rows} for i, r in records.items()}
    return {'published': catalog['published'], 'signer': signer, 'target': target, 'extensions': rows,
            'installed': installed}


def extension_fetched(root, package, ident, sha256, size, rootfs=None):
    """A downloaded catalog package: its size and digest as listed, then the package itself (integrity,
    signature, compatibility)."""
    path = Path(package)
    if path.stat().st_size != size or sha256_file(path) != sha256:
        raise ValueError(f'{path.name} differs from the size or SHA-256 in the extension catalog')
    lib = extension_lib()
    ext = lib.load_extension(path)
    if ext.id != ident:
        raise ValueError(f'{path.name} is not the package of {ident}')
    signer = lib.check_origin(ext, signers(), module('fusion_signature.py')['verify'])
    compatible(ext, rootfs_target(rootfs) if rootfs else system_target(root), bool(rootfs))
    return {'id': ext.id, 'version': ext.version, 'signer': signer}


def extensions_plan(old, rootfs, out, given=()):
    """A package of every extension installed in OLD for the system in ROOTFS, copied to OUT/<id>.fusion-ext.zip:
    a file the user gave (an unsigned one is their choice; a bad signature is refused), else the kept copy. The
    rest are listed as missing (the catalog's then). Nothing of OLD changes."""
    lib, out = extension_lib(), Path(out)
    for pending in ('.transaction.json', '.switch.json'):
        # mu300-ext finishes or undoes it under its lock (at boot, or with its next command); until then the records
        # do not say which extensions are installed
        if (Path(old) / EXT_DIR / pending).exists():
            raise ValueError(f'An extension installation or switch was interrupted (/{EXT_DIR}/{pending}); '
                             'run mu300-ext install-pending first, which finishes or undoes it')
    records = extension_records(old)
    out.mkdir(parents=True, exist_ok=True)
    if not records and not given:
        plan = {'target': None, 'ready': [], 'missing': [], 'missing_ids': '', 'unused': []}
        (out / 'plan.json').write_text(json.dumps(plan, indent=2, sort_keys=True) + '\n', encoding='utf-8')
        return plan
    target = rootfs_target(rootfs)
    offered = {}
    for name in given:
        ext = lib.load_extension(name)
        lib.check_origin(ext, signers(), module('fusion_signature.py')['verify'], allow_unsigned=True)
        compatible(ext, target, installing=True)
        if ext.id in offered:
            raise ValueError(f'Two packages of {ext.id} were given')
        offered[ext.id] = (Path(name), 'given', ext)
    ready, missing = [], []
    for ident, record in records.items():
        choice = offered.get(ident)
        kept = Path(old) / EXT_DIR / 'packages' / (ident + '.fusion-ext.zip')
        if choice is None and kept.is_file():
            try:
                ext = lib.load_extension(kept)
                compatible(ext, target)
                if ext.id == ident:
                    choice = (kept, 'kept', ext)
            except (lib.ExtensionError, OSError):
                choice = None
        if choice is None:
            missing.append({'id': ident, 'name': record.get('name', ident), 'version': record.get('version')})
            continue
        shutil.copyfile(choice[0], out / (ident + '.fusion-ext.zip'))
        ready.append({'id': ident, 'version': choice[2].version, 'source': choice[1]})
    unused = sorted(set(offered) - set(records))
    plan = {'target': target, 'ready': ready, 'missing': missing, 'missing_ids': ' '.join(m['id'] for m in missing),
            'unused': unused}
    (out / 'plan.json').write_text(json.dumps(plan, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    return plan


def apk_digest(value, sha256_160):
    """(algorithm, digest) of a Z: line of the apk database, or None. Q1 holds 20 bytes: a SHA-1, or the start of a
    SHA-256 where the package's f: flags have an S (apk's v3 format, OpenWrt's packages); Q2 a whole SHA-256."""
    kinds = {'Q1': ('sha256' if sha256_160 else 'sha1', 20), 'Q2': ('sha256', 32)}
    algorithm, size = kinds.get(value[:2], (None, 0))
    try:
        digest = base64.b64decode(value[2:], validate=True)
    except ValueError:
        return None
    return (algorithm, digest) if algorithm and len(digest) == size else None


def etc_files(system):
    """{etc/... file: (package, its apk_digest)} from SYSTEM's apk database."""
    files, name, flags, folder, path = {}, None, '', None, None
    database = Path(system) / 'lib/apk/db/installed'
    for line in database.read_text(encoding='utf-8', errors='replace').splitlines() if database.is_file() else []:
        tag, value = line[:2], line[2:]
        if not line:
            name, flags, folder, path = None, '', None, None
        elif tag == 'P:':
            name = value
        elif tag == 'f:':
            flags = value
        elif tag == 'F:':
            folder, path = value, None
        elif tag == 'R:':
            path = None
            if name and folder and (folder == 'etc' or folder.startswith('etc/')):
                path = folder + '/' + value
                files[path] = (name, None)
        elif tag == 'Z:' and path:
            files[path] = (name, apk_digest(value, 'S' in flags))
    return files


def as_shipped(path, digest):
    """Whether PATH still is what its package installed, as apk judges it: by content alone, a link by its target.
    Without a digest to compare it is not."""
    if digest is None:
        return False
    algorithm, expected = digest
    if path.is_symlink():
        found = hashlib.new(algorithm, os.fsencode(os.readlink(path)))
    elif path.is_file():
        found = hashlib.new(algorithm)
        with path.open('rb') as stream:
            for block in iter(lambda: stream.read(1 << 20), b''):
                found.update(block)
    else:
        return False
    return found.digest()[:len(expected)] == expected


def extensions_carry(old, new, staged):
    """In NEW (unpacked, settings carried over, before the switch): the staged packages go to pending/ for the
    first boot, OLD's extension records and kept copies go (the installation writes new ones), the extension
    packages are no user packages to fetch from the feeds, their settings come back from where the user-package
    record set them aside, and the /etc directories only extension packages own in OLD are copied.
    A file the extension's packages installed and nobody changed (as_shipped) stays behind: the package brings its
    own. apk keeps a file it finds without a database entry, so a newer version's scripts and cores would lose to
    the old ones."""
    lib = extension_lib()
    old, new, staged = Path(old), Path(new), Path(staged)
    records = extension_records(old)
    if not records:
        return {'pending': [], 'restored': [], 'carried': [], 'left': []}
    folder = new / EXT_DIR
    pending = folder / 'pending'
    pending.mkdir(parents=True, exist_ok=True)
    moved = []
    for ident in records:
        ext = lib.load_extension(staged / (ident + '.fusion-ext.zip'))
        name = ext.id + '-' + ext.version + '.fusion-ext.zip'
        shutil.copyfile(staged / (ident + '.fusion-ext.zip'), pending / name)
        moved.append(name)
        for stale in (folder / (ident + '.json'), folder / 'packages' / (ident + '.fusion-ext.zip'),
                      folder / 'packages' / (ident + '.fusion-ext.zip.part')):
            stale.unlink(missing_ok=True)
    # a transaction or switch of the old system's database means nothing to the new one
    for stale in ('.transaction.json', '.transaction-failed.json', '.switch.json', '.switch-failed.json'):
        (folder / stale).unlink(missing_ok=True)
    shutil.rmtree(folder / '.switch', ignore_errors=True)
    names = {n for r in records.values() for n in r['packages']}
    files = etc_files(old)
    restored, left = [], []

    def stays(name, path):
        """PATH, the /etc file NAME of OLD or its copy, is left to the package."""
        package, digest = files.get(name, (None, None))
        if package not in names or not as_shipped(path, digest):
            return False
        left.append('/' + name)
        return True
    record = new / UPK_DIR
    if (record / 'wanted').is_file():
        wanted = [n for n in (record / 'wanted').read_text().split() if n not in names]
        lines = (record / 'files').read_text().splitlines() if (record / 'files').is_file() else []
        for line in lines:
            package, _, path = line.partition(' ')
            if package not in names or not path.startswith('etc/config/'):
                continue
            aside, back = new / UPK_ORPH / path, new / path
            if aside.is_file() and not back.exists():
                if stays(path, aside):
                    aside.unlink()
                    continue
                os.replace(aside, back)
                restored.append('/' + path)
        if wanted:
            (record / 'wanted').write_text(''.join(n + '\n' for n in wanted))
            (record / 'files').write_text(''.join(l + '\n' for l in lines if l.partition(' ')[0] not in names))
        else:
            shutil.rmtree(record)
    top = lambda path: '/'.join(path.split('/')[:2])
    own = {top(f) for f, (p, _) in files.items() if p in names} - {top(f) for f, (p, _) in files.items() if p not in names}
    own -= {top(f) for f in etc_files(new)}   # the new image has the package itself: its files are the right ones

    def left_files(folder, entries):
        """The ENTRIES of OLD's FOLDER not to copy: the package's own, and what NEW has. NEW already has a part of the
        directory where /etc/sysupgrade.conf names it; unchanged files of the package in that part go again."""
        folder, skip = Path(folder).relative_to(old), []
        for entry in entries:
            name = (folder / entry).as_posix()
            source, target = old / name, new / name
            if stays(name, source):
                if as_shipped(target, files[name][1]):
                    target.unlink()
            elif not (target.exists() or target.is_symlink()):
                continue
            elif source.is_dir() and target.is_dir() and not (source.is_symlink() or target.is_symlink()):
                continue
            skip.append(entry)
        return skip
    carried = []
    for path in sorted(own - {'etc/config', 'etc'}):
        source, target = old / path, new / path
        if source.is_symlink() or left_files(source.parent, [source.name]):
            continue
        if source.is_dir():
            shutil.copytree(source, target, symlinks=True, ignore=left_files, dirs_exist_ok=True)
        elif source.is_file():
            shutil.copy2(source, target)
        else:
            continue
        carried.append('/' + path)
    return {'pending': moved, 'restored': restored, 'carried': carried, 'left': left}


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
        return without_log(data)
    return hashlib.sha256(data).hexdigest()


def without_log(boot):
    """The digest of a Linux boot partition without the log area, which every boot writes."""
    return hashlib.sha256(bytes(boot[:PERSIST]) + bytes(boot[-64:])).hexdigest()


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


def write_full(device, data, logged=False):
    """Write a native container whole, then read it back (LOGGED: a boot, whose log area may be written meanwhile)."""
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
        # Read back from the medium: the kernel drops a device's pages at its last close, and early-recorder has the
        # boot open for the first minutes.
        os.posix_fadvise(stream.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
    content = read_partition(device, len(data))
    if (without_log(content) != without_log(data)) if logged else (content != data):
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
        # A native plan records whole images, and the partition's boot also holds the log of the boots since: compare
        # it with the two images without that area. The plan of a rollback comes from the version before this one.
        # After a failed write the partition may hold anything: only the backup that is written back matters.
        logged = kind == 'native' and row['name'] == 'boot'
        known = {}
        for image in ('new' if which == 'previous' else 'previous', which):
            known[image] = row[image + '_sha256']
            if image == which or (logged and not after_failure):
                data = (boot / f'{row["name"]}.{image}.img').read_bytes()
                if len(data) != row['bytes'] or digest(data, kind) != known[image]:
                    raise ValueError(f'The staged {image} {row["name"]} changed since it was prepared; nothing was written')
                if logged:
                    known[image] = without_log(data)
        device = codec['partition_device'](root, row['device'])
        content = read_partition(device)
        if len(content) != row['bytes']:
            raise ValueError(f'{row["device"]} changed size; nothing was written')
        before = without_log(content) if logged else digest(content, kind)
        del content
        if before not in known.values() and not after_failure:
            raise ValueError(f'{row["device"]} changed since the boot was prepared; nothing was written')
        targets.append((row, device, data, before == known[which], logged))
    written = []
    for row, device, data, current, logged in targets:
        if current:
            continue
        if kind == 'generic':
            codec['write'](device, data, FAMILY)
        else:
            write_full(device, data, logged)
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
    eight = actions.add_parser('extensions-catalog', help="the signed catalog's extensions for this system")
    eight.add_argument('catalog')
    eight.add_argument('signature')
    eight.add_argument('--rootfs', help='for the system in this root filesystem archive instead')
    nine = actions.add_parser('extension-fetched', help='a downloaded catalog package')
    nine.add_argument('package')
    nine.add_argument('--id', required=True)
    nine.add_argument('--sha256', required=True)
    nine.add_argument('--bytes', type=int, required=True)
    nine.add_argument('--rootfs')
    ten = actions.add_parser('extensions-plan', help="packages of the installed extensions for a new system")
    ten.add_argument('--old', required=True)
    ten.add_argument('--rootfs', required=True)
    ten.add_argument('--out', required=True)
    ten.add_argument('--given', action='append', default=[])
    eleven = actions.add_parser('extensions-carry', help='hand the installed extensions to the new system')
    eleven.add_argument('--old', required=True)
    eleven.add_argument('--new', required=True)
    eleven.add_argument('--staged', required=True)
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
        elif args.action == 'extensions-catalog':
            result = extensions_catalog(args.root, args.catalog, args.signature, args.rootfs)
        elif args.action == 'extension-fetched':
            result = extension_fetched(args.root, args.package, args.id, args.sha256, args.bytes, args.rootfs)
        elif args.action == 'extensions-plan':
            result = extensions_plan(args.old, args.rootfs, args.out, args.given)
        elif args.action == 'extensions-carry':
            result = extensions_carry(args.old, args.new, args.staged)
        else:
            result = boot_write(args.root, args.state, args.image, args.folder, args.after_failure)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, tarfile.TarError) as error:
        print(f'fusion-update: {error}', file=sys.stderr)
        return 1
    except Exception as error:   # an extension package's own errors (extension.py ExtensionError)
        lib = sys.modules.get('mu300_extension')
        if lib is None or not isinstance(error, lib.ExtensionError):
            raise
        print(f'fusion-update: {error}', file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
