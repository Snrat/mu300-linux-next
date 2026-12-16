"""The signed extension catalog, fusion-extensions.json: the extension packages on offer.

The maintainer publishes it with the signed packages it lists in one release of the project
(the tag `extensions` on GitHub Releases, or a mirror), and signs it with the release key for
its own namespace:
    ssh-keygen -Y sign -f KEY.pub -n mu300-fusion-extensions fusion-extensions.json
Extensions are released on their own cadence: a new package version is uploaded next to the
older files and the catalog is replaced. A reader trusts nothing in it before that signature
verifies. Packages are named, not linked: a package is fetched from the directory the catalog
came from, and its size and SHA-256 here are what make any copy of it acceptable (the package
also carries its own signature, which mu300-ext checks).

One entry per extension, OpenWrt version and package architecture: a device takes the entry of
its own OpenWrt release, architecture and platform (select). An entry may name the oldest Fusion
release its package runs on (min_system, as in the package's manifest): an older system still lists
it, says that the system must be updated first, and does not install it. Systems up to fusion-1.3.3
do not know the field and ignore it.

The extension bundle (fusion-extensions-bundle.zip) is the whole release in one file for offline
use: the catalog's exact bytes, its signature and every package the catalog lists, each member
stored under its own flat name and nothing else (write_bundle, read_bundle). It adds no signature
of its own: the catalog's signature covers every package's size and SHA-256, and each package
still carries its own. The device reads it with mu300-ext (32-bit ZIP, stored or deflated
members, read with busybox unzip), so a bundle never uses ZIP64.

Standard library only and no package-relative imports: tools/fusion-release.py writes the
catalog with this file, and the device updater reads it with the same file.
"""
import hashlib
import json
from pathlib import Path
import re
import shutil
import stat
import zipfile

FORMAT = 1
KIND = 'mu300-fusion-extensions'
NAMESPACE = 'mu300-fusion-extensions'
CATALOG_FILE = 'fusion-extensions.json'
SIGNATURE_FILE = CATALOG_FILE + '.sig'
BUNDLE_FILE = 'fusion-extensions-bundle.zip'
TAG = 'extensions'
MAX_BYTES = 512 << 10
MAX_ENTRIES = 256
MAX_SIGNATURE_BYTES = 64 << 10
MAX_BUNDLE_BYTES = (4 << 30) - 1   # the end of a 32-bit ZIP: mu300-ext reads no ZIP64

_ID = re.compile(r'[a-z][a-z0-9_-]{0,31}')
_TOKEN = re.compile(r'[A-Za-z0-9][A-Za-z0-9._+-]{0,63}')
_DATE = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}')
_SHA256 = re.compile(r'[0-9a-f]{64}')
_SYSTEM = re.compile(r'fusion-[0-9]+(?:\.[0-9]+){2}(?:-[a-z0-9][a-z0-9.]*)?')
SUFFIX = '.fusion-ext.zip'


def file_name(ident, version):
    """The published name of a package: <id>-<version>.fusion-ext.zip (what the desktop installer stages too)."""
    return f'{ident}-{version}{SUFFIX}'


def _text(value, name, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or '\0' in value:
        raise ValueError(f'Catalog field {name} is missing or invalid')
    return value


def _token(value, name, pattern=_TOKEN):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(f'Catalog field {name} is invalid')
    return value


def _count(value, name):
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ValueError(f'Catalog field {name} is invalid')
    return value


def check_entry(entry):
    """One extension entry, every field this project reads checked; ValueError otherwise."""
    if not isinstance(entry, dict):
        raise ValueError('A catalog entry is not an object')
    ident = _token(entry.get('id'), 'id', _ID)
    where = f'extensions[{ident}]'
    _text(entry.get('name'), where + '.name', 64)
    if entry.get('group') is not None:
        _token(entry['group'], where + '.group', _ID)
    version = _token(entry.get('version'), where + '.version')
    _token(entry.get('openwrt'), where + '.openwrt')
    _token(entry.get('arch'), where + '.arch')
    if entry.get('min_system') is not None:
        _token(_text(entry['min_system'], where + '.min_system', 64), where + '.min_system', _SYSTEM)
    platforms = entry.get('platforms')
    if (not isinstance(platforms, list) or not platforms or len(set(platforms)) != len(platforms)
            or not all(isinstance(p, str) and _TOKEN.fullmatch(p) for p in platforms)):
        raise ValueError(f'Catalog field {where}.platforms is invalid')
    if entry.get('file') != file_name(ident, version):
        raise ValueError(f'Catalog field {where}.file must be {file_name(ident, version)}')
    _count(entry.get('bytes'), where + '.bytes')
    _count(entry.get('payload_bytes'), where + '.payload_bytes')
    for key in ('sha256', 'manifest_sha256'):
        if not isinstance(entry.get(key), str) or not _SHA256.fullmatch(entry[key]):
            raise ValueError(f'Catalog field {where}.{key} is invalid')
    description = entry.get('description')
    if not isinstance(description, dict):
        raise ValueError(f'Catalog field {where}.description is missing')
    for language in ('zh', 'en'):
        _text(description.get(language), f'{where}.description.{language}', 1024)
    sources = entry.get('sources')
    if not isinstance(sources, list) or not sources:
        raise ValueError(f'Catalog field {where}.sources is missing')
    for source in sources:
        if not isinstance(source, dict):
            raise ValueError(f'Catalog field {where}.sources is invalid')
        for key in ('name', 'url', 'license'):
            _text(source.get(key), f'{where}.sources.{key}', 1024)
    return entry


def build(entries, published):
    """The exact catalog bytes for these entries (dicts as check_entry reads them)."""
    catalog = {'format': FORMAT, 'kind': KIND, 'published': published,
               'extensions': sorted(entries, key=lambda e: (e['id'], e['openwrt'], e['arch']))}
    data = (json.dumps(catalog, indent=2, ensure_ascii=False, sort_keys=True) + '\n').encode('utf-8')
    parse(data)
    return data


def parse(data):
    """The catalog as a dict, after checking every field this project reads; ValueError otherwise."""
    if len(data) > MAX_BYTES:
        raise ValueError('The extension catalog is too large')
    try:
        catalog = json.loads(data.decode('utf-8'))
    except (UnicodeDecodeError, ValueError):
        raise ValueError('The extension catalog is not valid JSON') from None
    if not isinstance(catalog, dict) or catalog.get('kind') != KIND:
        raise ValueError('This is not a Fusion extension catalog')
    if catalog.get('format') != FORMAT:
        raise ValueError(f'Unsupported extension catalog format: {catalog.get("format")!r}; a newer updater is needed')
    if not _DATE.fullmatch(str(catalog.get('published', ''))):
        raise ValueError('Catalog field published must be YYYY-MM-DD')
    entries = catalog.get('extensions')
    if not isinstance(entries, list) or len(entries) > MAX_ENTRIES:
        raise ValueError('Catalog field extensions is missing or too long')
    seen, groups, names = set(), {}, set()
    for entry in entries:
        check_entry(entry)
        key = (entry['id'], entry['openwrt'], entry['arch'])
        if key in seen:
            raise ValueError('The catalog lists {} for OpenWrt {} ({}) twice'.format(*key))
        seen.add(key)
        if groups.setdefault(entry['id'], entry.get('group')) != entry.get('group'):
            raise ValueError(f'The catalog gives {entry["id"]} more than one group')
        if entry['file'] in names:
            raise ValueError(f'The catalog names {entry["file"]} twice')
        names.add(entry['file'])
    return catalog


def load(data, armored, signers, verify, now=None):
    """(catalog, signer) from the exact catalog bytes and its armored signature.

    verify is fusion_signature.verify: the signature must be for this namespace from a key
    the signers list allows for it. There is no unsigned mode."""
    if armored is None:
        raise ValueError('The extension catalog is not signed / 扩展索引没有签名')
    signer = verify(data, armored, signers, namespace=NAMESPACE, now=now)
    return parse(data), signer


def select(catalog, openwrt, arch, platform):
    """{id: entry} of the catalog's extensions for this system (its OpenWrt release, package
    architecture and platform), in catalog order."""
    return {e['id']: e for e in catalog['extensions']
            if e['openwrt'] == openwrt and e['arch'] == arch and platform in e['platforms']}


# --- the extension bundle ---------------------------------------------------------------------

def bundle_members(catalog):
    """The members of the bundle of CATALOG, in their order: the catalog, its signature, every listed package."""
    return [CATALOG_FILE, SIGNATURE_FILE] + sorted(e['file'] for e in catalog['extensions'])


def write_bundle(target, data, armored, packages):
    """Write the bundle TARGET (it must not exist yet) from the catalog's exact bytes DATA, its armored
    signature and {file: path} of the packages it lists. Every member is stored, dated by the catalog,
    so the same release gives the same bytes. The signature is not verified here: read_bundle does."""
    catalog = parse(data)
    if set(packages) != {e['file'] for e in catalog['extensions']}:
        raise ValueError('The packages given are not the ones the catalog lists')
    stamp = tuple(int(x) for x in catalog['published'].split('-')) + (0, 0, 0)
    contents = {CATALOG_FILE: data, SIGNATURE_FILE: armored.encode('ascii')}
    with zipfile.ZipFile(target, 'x', allowZip64=False) as archive:
        for name in bundle_members(catalog):
            info = zipfile.ZipInfo(name, stamp)
            info.compress_type = zipfile.ZIP_STORED
            info.external_attr = 0o644 << 16
            if name in contents:
                archive.writestr(info, contents[name])
                continue
            info.file_size = Path(packages[name]).stat().st_size
            with Path(packages[name]).open('rb') as source, archive.open(info, 'w') as member:
                shutil.copyfileobj(source, member, 1 << 20)
    if Path(target).stat().st_size > MAX_BUNDLE_BYTES:
        raise ValueError('The bundle is larger than a ZIP without ZIP64 can be')


def _zip64(info):
    extra = info.extra
    while len(extra) >= 4:
        kind, size = int.from_bytes(extra[:2], 'little'), int.from_bytes(extra[2:4], 'little')
        if kind == 1:
            return True
        extra = extra[4 + size:]
    return False


def read_bundle(path, signers, verify, now=None):
    """(catalog, signer) of a bundle, after checking it the way mu300-ext does: flat members, none
    encrypted, special, ZIP64 or compressed other than stored or deflated; the catalog's signature for
    this namespace; every package the catalog lists, at its size and SHA-256, and nothing else.
    ValueError otherwise (each package's own manifest and signature are its reader's to check)."""
    path = Path(path)
    if path.stat().st_size > MAX_BUNDLE_BYTES:
        raise ValueError('The extension bundle is too large')
    try:
        archive = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise ValueError('The extension bundle is not a ZIP file') from None
    with archive:
        members, seen = {}, set()
        for info in archive.infolist():
            name = info.filename
            if (not name or '/' in name or '\\' in name or name in ('.', '..') or name.lower() in seen
                    or any(ord(c) < 32 or ord(c) == 127 for c in name)):
                raise ValueError(f'Unexpected entry in the extension bundle: {name!r}')
            seen.add(name.lower())
            mode = info.external_attr >> 16
            special = mode and (stat.S_ISLNK(mode) or stat.S_ISCHR(mode) or stat.S_ISBLK(mode) or stat.S_ISFIFO(mode)
                                or stat.S_ISSOCK(mode) or stat.S_ISDIR(mode))
            if (info.flag_bits & 1 or special or _zip64(info)
                    or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                raise ValueError(f'Unsupported entry in the extension bundle: {name}')
            members[name] = info
        for name, limit in ((CATALOG_FILE, MAX_BYTES), (SIGNATURE_FILE, MAX_SIGNATURE_BYTES)):
            if name not in members:
                raise ValueError(f'The extension bundle has no {name}')
            if members[name].file_size > limit:
                raise ValueError(f'{name} in the extension bundle is too large')
        data = archive.read(members[CATALOG_FILE])
        armored = archive.read(members[SIGNATURE_FILE]).decode('utf-8', 'replace')
        catalog, signer = load(data, armored, signers, verify, now=now)
        listed = {e['file']: e for e in catalog['extensions']}
        extra = sorted(set(members) - set(listed) - {CATALOG_FILE, SIGNATURE_FILE})
        if extra:
            raise ValueError('Files the bundle catalog does not list: ' + ', '.join(extra))
        missing = sorted(set(listed) - set(members))
        if missing:
            raise ValueError('Packages the bundle catalog lists are missing: ' + ', '.join(missing))
        for name, entry in listed.items():
            digest, count = hashlib.sha256(), 0
            with archive.open(members[name]) as stream:
                for block in iter(lambda: stream.read(1 << 20), b''):
                    count += len(block)
                    digest.update(block)
            if members[name].file_size != entry['bytes'] or count != entry['bytes'] or digest.hexdigest() != entry['sha256']:
                raise ValueError(f'{name} in the extension bundle differs from the size or SHA-256 in its catalog')
    return catalog, signer
