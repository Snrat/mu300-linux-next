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
its own OpenWrt release, architecture and platform (select).

Standard library only and no package-relative imports: tools/fusion-release.py writes the
catalog with this file, and the device updater reads it with the same file.
"""
import json
import re

FORMAT = 1
KIND = 'mu300-fusion-extensions'
NAMESPACE = 'mu300-fusion-extensions'
CATALOG_FILE = 'fusion-extensions.json'
SIGNATURE_FILE = CATALOG_FILE + '.sig'
TAG = 'extensions'
MAX_BYTES = 512 << 10
MAX_ENTRIES = 256

_ID = re.compile(r'[a-z][a-z0-9_-]{0,31}')
_TOKEN = re.compile(r'[A-Za-z0-9][A-Za-z0-9._+-]{0,63}')
_DATE = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}')
_SHA256 = re.compile(r'[0-9a-f]{64}')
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
