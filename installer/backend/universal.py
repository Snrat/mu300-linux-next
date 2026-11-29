"""Select one verified native release from a Fusion ZIP or its extracted directory."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import tempfile
import zipfile

from .model_compat import fusion_profile
from .package import inspect_package

CATALOG = 'fusion-bundle.json'
PROFILES = {'mu300': 'mu300-family', 'u30pro': 'u30pro', 'f50pro': 'f50pro'}
DEVICE_NAME = re.compile(r'(?:con|conin\$|conout\$|prn|aux|nul|(?:com|lpt)[1-9¹²³])', re.I)


def is_bundle(path):
    path = Path(path)
    if path.is_dir():
        return (path/CATALOG).is_file()
    if not path.is_file():
        return False
    with zipfile.ZipFile(path) as archive:
        return CATALOG in archive.namelist()


@contextmanager
def members(path):
    if path.is_dir():
        def open_member(name, limit):
            candidate = path/name
            if candidate.resolve() != candidate or candidate.stat().st_size > limit:
                raise ValueError('Invalid Fusion member: ' + name)
            return candidate.open('rb')
        yield open_member
    else:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            if len(names) != len(set(names)):
                raise ValueError('Duplicate member in Fusion bundle')

            def open_member(name, limit):
                row = archive.getinfo(name)
                if row.file_size > limit or stat.S_ISLNK(row.external_attr >> 16):
                    raise ValueError('Invalid Fusion member: ' + name)
                return archive.open(row)
            yield open_member


def extract_verified(archive, destination):
    rows = archive.infolist()
    total = sum(row.file_size for row in rows)
    if len(rows) > 100000 or total > 64 << 30 or shutil.disk_usage(destination).free < total:
        raise ValueError('Fusion payload exceeds import or storage limits')
    seen = set()
    for row in rows:
        name = row.filename.removesuffix('/')
        path = PurePosixPath(name)
        parts = path.parts
        key = name.casefold()
        mode = row.external_attr >> 16
        expected = stat.S_IFDIR if row.is_dir() else stat.S_IFREG
        if (not parts or path.is_absolute() or path.as_posix() != name or key in seen
                or '\\' in name or any(ord(c) < 32 for c in name)
                or any(p in ('.', '..') or p.endswith((' ', '.'))
                       or any(c in p for c in ':"<>|?*')
                       or DEVICE_NAME.fullmatch(p.partition('.')[0].rstrip(' ')) for p in parts)
                or stat.S_IFMT(mode) not in (0, expected)):
            raise ValueError('Unsafe Fusion payload path: ' + repr(name))
        seen.add(key)
        dest = destination.joinpath(*parts)
        if row.is_dir():
            dest.mkdir(parents=True, exist_ok=True)
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(row) as src, dest.open('xb') as out:
            shutil.copyfileobj(src, out, 1 << 20)
        dest.chmod(0o755 if mode & 0o111 else 0o644)


def verify_selected(directory, catalog, profile, row):
    result = inspect_package(directory)
    release = json.loads((directory/'desktop/release.json').read_text(encoding='utf-8'))
    if (result['adapter'] != 'mu300' or result['profile'] != PROFILES[profile]
            or release.get('profile') != profile or release.get('source_commit') != catalog['source_commit']
            or release.get('image_version') != row['image_version']):
        raise ValueError('Fusion payload belongs to another product or release')
    return result


def unpack_single(path, cache):
    path = Path(path).resolve()
    with path.open('rb') as stream:
        identity = hashlib.file_digest(stream, 'sha256').hexdigest()
    cache.mkdir(parents=True, exist_ok=True)
    output = cache/identity
    if output.is_symlink():
        raise ValueError('Unsafe cached release')
    if not output.is_dir():
        with tempfile.TemporaryDirectory(prefix='release-', dir=cache) as temp:
            staging = Path(temp)/'package'
            staging.mkdir()
            with zipfile.ZipFile(path) as archive:
                extract_verified(archive, staging)
            inspect_package(staging)
            try:
                staging.rename(output)
            except OSError:
                if not output.is_dir() or output.is_symlink():
                    raise
    return inspect_package(output)


def select(path, cache, adb_factory, serial=None):
    path = Path(path).resolve()
    devices = [d['serial'] for d in adb_factory(None).devices() if d['state'] == 'device']
    if not serial and len(devices) == 1:
        serial = devices[0]
    if serial not in devices:
        raise ValueError('Select one authorized Android device and verify again / 请选择一台已授权的 Android 设备，再校验安装包')
    profile = fusion_profile(adb_factory(serial).properties())
    with members(path) as read:
        with read(CATALOG, 64 << 10) as stream:
            catalog = json.load(stream)
        if (catalog.get('format') != 1 or set(catalog.get('payloads', {})) != set(PROFILES)
                or not re.fullmatch(r'[a-f0-9]{40}', catalog.get('source_commit', ''))):
            raise ValueError('Invalid Fusion bundle catalog')
        row = catalog['payloads'][profile]
        checksum, size = row['sha256'], row['bytes']
        if not re.fullmatch(r'[a-f0-9]{64}', checksum) or type(size) is not int or not 0 < size <= 16 << 30:
            raise ValueError('Invalid Fusion payload metadata')
        cache.mkdir(parents=True, exist_ok=True)
        output = cache/checksum
        if output.is_symlink():
            raise ValueError('Unsafe cached Fusion payload')
        with tempfile.TemporaryDirectory(prefix='fusion-', dir=cache) as temp:
            pending = Path(temp)/'device.zip'
            with read('payloads/'+profile+'.zip', size) as source, pending.open('xb') as target:
                digest = hashlib.sha256()
                total = 0
                for block in iter(lambda: source.read(1 << 20), b''):
                    total += len(block)
                    if total > size:
                        raise ValueError('Fusion payload exceeds its declared size')
                    digest.update(block)
                    target.write(block)
            if total != size or digest.hexdigest() != checksum:
                raise ValueError('Fusion payload checksum mismatch')
            if not output.is_dir():
                staging = Path(temp)/'package'
                staging.mkdir()
                with zipfile.ZipFile(pending) as archive:
                    extract_verified(archive, staging)
                verify_selected(staging, catalog, profile, row)
                try:
                    staging.rename(output)
                except OSError:
                    if not output.is_dir() or output.is_symlink():
                        raise
    return {**verify_selected(output, catalog, profile, row), 'selection_serial': serial}
