"""Fusion bundle format 2: every file and root filesystem segment is stored once.

A universal bundle holds components/<sha256> and fusion-bundle.json. For each
product the catalog lists the files of its installer directory (path, component,
mode) and its root filesystem archive as an ordered list of parts: the gzip header,
deflate data for the members every product shares, for the platform's, for the
product's own, the deflated tar end, and the product's gzip trailer (CRC-32 and
length). Each deflate part ends at a full flush and does not refer to the one
before, so joining the parts byte for byte gives the product's
mu300-openwrt.tar.gz exactly as the bundle recorded it: one ordinary gzip stream
that every reader handles (a stream of several gzip members would not be: Python's
streaming tarfile mode stops after the first one without an error). Nothing is
recompressed on this computer.

Standard library only and no package-relative imports: the installer backend
imports this module, and each bundle ships the same file as fusion_components.py
next to Fusion-Install.py.
"""
import hashlib
import json
from pathlib import PurePosixPath
import re

FORMAT = 2
CATALOG = 'fusion-bundle.json'
PROFILES = ('mu300', 'u30pro', 'f50pro')
ROOTFS = 'payload/mu300-openwrt.tar.gz'
SHA = re.compile(r'[0-9a-f]{64}')
COMMIT = re.compile(r'[0-9a-f]{40}')
WINDOWS_DEVICE = re.compile(r'(?:con|conin\$|conout\$|prn|aux|nul|(?:com|lpt)[1-9¹²³])', re.I)
MAX_COMPONENT = 16 << 30
MAX_PRODUCT = 64 << 30
MAX_FILES = 100000
BLOCK = 1 << 20


def component(sha256):
    return 'components/' + sha256


def safe_path(name):
    """A relative POSIX path that is valid and harmless on Windows, macOS and Linux."""
    path = PurePosixPath(name)
    if (not isinstance(name, str) or not name or '\\' in name or any(ord(c) < 32 for c in name)
            or path.is_absolute() or path.as_posix() != name
            or any(p in ('.', '..') or p.endswith((' ', '.')) or any(c in p for c in ':"<>|?*')
                   or WINDOWS_DEVICE.fullmatch(p.partition('.')[0].rstrip(' ')) for p in path.parts)):
        raise ValueError('Unsafe path in Fusion bundle: %r' % (name,))
    return path


def check_catalog(catalog):
    """Validate a format 2 catalog's structure, references and limits; return it."""
    if not isinstance(catalog, dict) or catalog.get('format') != FORMAT:
        raise ValueError('Not a Fusion bundle of format %d' % FORMAT)
    if not isinstance(catalog.get('version'), str) or not COMMIT.fullmatch(catalog.get('source_commit', '')):
        raise ValueError('Invalid Fusion bundle identity')
    components = catalog.get('components')
    if not isinstance(components, dict) or not all(
            SHA.fullmatch(k) and isinstance(v, dict) and type(v.get('bytes')) is int
            and 0 <= v['bytes'] <= MAX_COMPONENT for k, v in components.items()):
        raise ValueError('Invalid Fusion component list')
    payloads = catalog.get('payloads')
    if not isinstance(payloads, dict) or set(payloads) != set(PROFILES):
        raise ValueError('A Fusion bundle carries exactly the products ' + ', '.join(PROFILES))
    for profile, row in payloads.items():
        if not all(isinstance(row.get(k), str) and row[k] for k in ('kernel_release', 'image_version')):
            raise ValueError(profile + ': invalid release identity')
        files, rootfs = row.get('files'), row.get('rootfs')
        if not isinstance(files, list) or not 0 < len(files) <= MAX_FILES or not isinstance(rootfs, dict):
            raise ValueError(profile + ': invalid file list')
        seen, total = set(), 0
        for entry in files + [dict(rootfs, path=ROOTFS, mode=0o644)]:
            if not isinstance(entry, dict) or entry.get('mode') not in (0o644, 0o755):
                raise ValueError(profile + ': invalid file entry')
            key = safe_path(entry.get('path')).as_posix().casefold()
            if key in seen:
                raise ValueError(profile + ': duplicate path ' + entry['path'])
            seen.add(key)
        for entry in files:
            if entry.get('sha256') not in components:
                raise ValueError(profile + ': unknown component for ' + entry['path'])
            total += components[entry['sha256']]['bytes']
        parts = rootfs.get('parts')
        if (not SHA.fullmatch(rootfs.get('sha256', '')) or type(rootfs.get('bytes')) is not int
                or not isinstance(parts, list) or not parts or any(p not in components for p in parts)
                or sum(components[p]['bytes'] for p in parts) != rootfs['bytes']):
            raise ValueError(profile + ': invalid root filesystem segments')
        if ROOTFS.casefold() not in seen or total + rootfs['bytes'] > MAX_PRODUCT:
            raise ValueError(profile + ': invalid or oversized installer')
    return catalog


def load_catalog(open_member):
    with open_member(CATALOG, 16 << 20) as stream:
        return check_catalog(json.load(stream))


def _copy(open_member, sha256, size, target, whole=None):
    """Append one component to TARGET, checking its size and hash (and feeding WHOLE)."""
    digest, total = hashlib.sha256(), 0
    with open_member(component(sha256), size) as source:
        for block in iter(lambda: source.read(BLOCK), b''):
            total += len(block)
            if total > size:
                raise ValueError('Fusion component exceeds its declared size: ' + sha256)
            digest.update(block)
            if whole is not None:
                whole.update(block)
            target.write(block)
    if total != size or digest.hexdigest() != sha256:
        raise ValueError('Fusion component checksum mismatch: ' + sha256)


def compose(open_member, catalog, profile, staging):
    """Write PROFILE's installer directory under STAGING (an empty pathlib.Path).

    open_member(name, limit) opens a bundle member for reading (a ZIP member or a file
    of the extracted bundle) and refuses one larger than LIMIT.
    """
    components = catalog['components']
    row = catalog['payloads'][profile]
    for entry in row['files']:
        path = staging.joinpath(*safe_path(entry['path']).parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('xb') as target:
            _copy(open_member, entry['sha256'], components[entry['sha256']]['bytes'], target)
        path.chmod(entry['mode'])
    rootfs = row['rootfs']
    path = staging.joinpath(*safe_path(ROOTFS).parts)
    path.parent.mkdir(parents=True, exist_ok=True)
    whole = hashlib.sha256()
    with path.open('xb') as target:
        for part in rootfs['parts']:
            _copy(open_member, part, components[part]['bytes'], target, whole)
    if whole.hexdigest() != rootfs['sha256']:
        raise ValueError(profile + ': root filesystem archive does not match the catalog')
    path.chmod(0o644)
    return staging


def identity(catalog, profile):
    """A stable name for PROFILE's composed installer (its exact file and segment list)."""
    row = catalog['payloads'][profile]
    text = json.dumps({'files': row['files'], 'rootfs': row['rootfs']}, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(text.encode()).hexdigest()
