"""The signed Fusion release index, fusion-index.json: the newest release and its bundle.

The maintainer publishes it next to the signed universal bundle (GitHub Releases of the
project, or a mirror) and signs it with the release key for its own namespace:
    ssh-keygen -Y sign -f KEY.pub -n mu300-fusion-index fusion-index.json
A reader trusts nothing in it before that signature verifies. The bundle is named, not
linked: it is fetched from the directory the index came from, and its size and SHA-256
here are what makes any copy of it acceptable.

Standard library only and no package-relative imports: tools/fusion-release.py writes the
index with this file, and the device updater reads it with the same file.
"""
import json
import re

FORMAT = 1
KIND = 'mu300-fusion-index'
NAMESPACE = 'mu300-fusion-index'
INDEX_FILE = 'fusion-index.json'
SIGNATURE_FILE = INDEX_FILE + '.sig'

_VERSION = re.compile(r'fusion-([0-9]+(?:\.[0-9]+){2})(?:-([a-z0-9][a-z0-9.]*))?')
_PRIVATE = re.compile(r'(fusion-[0-9]+(?:\.[0-9]+){2}(?:-[a-z0-9][a-z0-9.]*)?)-r[0-9]{8}\.[0-9]{6}(?:-.+)?')
_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,200}\.zip')
_DATE = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}')
_SHA256 = re.compile(r'[0-9a-f]{64}')
_PROFILE = re.compile(r'[a-z0-9][a-z0-9-]{0,31}')


def version_key(version):
    """Sort key of a release version: fusion-1.10.0 > fusion-1.9.0, and fusion-1.1.1-test < fusion-1.1.1."""
    match = _VERSION.fullmatch(version or '')
    if not match:
        raise ValueError(f'Not a Fusion release version: {version!r}')
    numbers = tuple(int(part) for part in match.group(1).split('.'))
    suffix = match.group(2) or ''
    return numbers, 0 if suffix else 1, suffix


def release_version(private_version):
    """fusion-1.0.0 from a build's private version (fusion-1.0.0-r20261201.153726-g97a7d641-...)."""
    match = _PRIVATE.fullmatch(private_version or '')
    if not match:
        raise ValueError(f'Not a Fusion build version: {private_version!r}')
    version_key(match.group(1))
    return match.group(1)


def build(catalog, bundle_name, bundle_bytes, bundle_sha256, notes, published):
    """The exact index bytes for a signed bundle's catalog (a dict) and the bundle file's size and digest."""
    models = {}
    for profile, payload in sorted(catalog['payloads'].items()):
        models[profile] = {'image_version': payload['image_version'], 'kernel_release': payload['kernel_release']}
    index = {
        'format': FORMAT,
        'kind': KIND,
        'version': catalog['version'],
        'published': published,
        'source_commit': catalog['source_commit'],
        'bundle': {'name': bundle_name, 'bytes': bundle_bytes, 'sha256': bundle_sha256,
                   'installer_set': catalog['installer_set']},
        'models': models,
        'notes': {'zh': notes['zh'], 'en': notes['en']},
    }
    data = (json.dumps(index, indent=2, ensure_ascii=False, sort_keys=True) + '\n').encode('utf-8')
    parse(data)
    return data


def _text(value, name, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or '\0' in value:
        raise ValueError(f'Index field {name} is missing or invalid')
    return value


def parse(data):
    """The index as a dict, after checking every field this project reads; ValueError otherwise."""
    if len(data) > 256 << 10:
        raise ValueError('The release index is too large')
    try:
        index = json.loads(data.decode('utf-8'))
    except (UnicodeDecodeError, ValueError):
        raise ValueError('The release index is not valid JSON') from None
    if not isinstance(index, dict) or index.get('kind') != KIND:
        raise ValueError('This is not a Fusion release index')
    if index.get('format') != FORMAT:
        raise ValueError(f'Unsupported release index format: {index.get("format")!r}; a newer updater is needed')
    version_key(index.get('version'))
    if not _DATE.fullmatch(str(index.get('published', ''))):
        raise ValueError('Index field published must be YYYY-MM-DD')
    if not re.fullmatch(r'[0-9a-f]{40}', str(index.get('source_commit', ''))):
        raise ValueError('Index field source_commit must be a full Git commit')
    bundle = index.get('bundle')
    if not isinstance(bundle, dict):
        raise ValueError('Index field bundle is missing')
    if not _NAME.fullmatch(str(bundle.get('name', ''))):
        raise ValueError('The bundle name in the index is not a plain ZIP file name')
    if not isinstance(bundle.get('bytes'), int) or isinstance(bundle['bytes'], bool) or bundle['bytes'] <= 0:
        raise ValueError('Index field bundle.bytes is invalid')
    if not _SHA256.fullmatch(str(bundle.get('sha256', ''))):
        raise ValueError('Index field bundle.sha256 is invalid')
    _text(bundle.get('installer_set'), 'bundle.installer_set', 32)
    models = index.get('models')
    if not isinstance(models, dict) or not models:
        raise ValueError('Index field models is missing')
    for profile, model in models.items():
        if not _PROFILE.fullmatch(profile) or not isinstance(model, dict):
            raise ValueError(f'Index model {profile!r} is invalid')
        if release_version(_text(model.get('image_version'), 'image_version', 200).split('-', 1)[1]) != index['version']:
            raise ValueError(f'Index model {profile} is not from release {index["version"]}')
        _text(model.get('kernel_release'), 'kernel_release', 64)
    notes = index.get('notes')
    if not isinstance(notes, dict):
        raise ValueError('Index field notes is missing')
    for language in ('zh', 'en'):
        _text(notes.get(language), 'notes.' + language, 16 << 10)
    return index


def load(data, armored, signers, verify, now=None):
    """(index, signer) from the exact index bytes and its armored signature.

    verify is fusion_signature.verify: the signature must be for this namespace from a key
    the signers list allows for it. There is no unsigned mode."""
    if armored is None:
        raise ValueError('The release index is not signed / 版本索引没有签名')
    signer = verify(data, armored, signers, namespace=NAMESPACE, now=now)
    return parse(data), signer
