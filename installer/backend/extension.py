"""Extension packages (`*.fusion-ext.zip`): read, validate and match a package.

The format is specified in docs/EXTENSIONS.zh-CN.md. This module is a
self-contained library (standard library only). It never installs anything and
never writes outside a directory the caller names. Everything it reads from the
archive is untrusted: the manifest is validated field by field, every listed APK
must be present with the listed SHA-256 and size, and the archive may hold
nothing else except the manifest and an optional LICENSES/ directory.

    ext = load_extension(path)                 # ExtensionError on a bad file
    check_origin(ext, signers, fusion_signature.verify)   # ExtensionOriginError
    check_compatibility(ext, openwrt='25.12.6', arch='aarch64_generic',
                        platform='ums9620')     # ExtensionIncompatible
    check_system(ext, 'fusion-1.3.4')          # ExtensionIncompatible
    check_groups([ext_a, ext_b])               # ExtensionConflict
    extract_packages(ext, directory)           # re-verified APK paths

Origin: a package may carry extension.json.sig, an SSH signature (ssh-keygen -Y sign,
namespace mu300-fusion-extension) of the manifest's exact bytes; the manifest lists every
APK's SHA-256, so the signature covers the whole package. check_origin verifies it against
the allowed release signers with the verify function it is given (fusion_signature.verify),
so this module stays free of other imports. An unsigned package is refused unless the
caller explicitly allows it.
"""
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import zipfile

FORMAT = 1
MANIFEST = 'extension.json'
SIGNATURE = 'extension.json.sig'
NAMESPACE = 'mu300-fusion-extension'
APK_DIR = 'apk/'
LICENSE_DIR = 'LICENSES/'
SUFFIX = '.fusion-ext.zip'

MAX_MANIFEST_BYTES = 1 << 20
MAX_SIGNATURE_BYTES = 64 << 10
MAX_PACKAGES = 512
MAX_APK_BYTES = 512 << 20
MAX_TOTAL_BYTES = 1 << 30
MAX_LICENSE_BYTES = 8 << 20
MAX_MEMBERS = 4096

_ID = re.compile(r'[a-z][a-z0-9_-]{0,31}\Z')
_GROUP = re.compile(r'[a-z][a-z0-9_-]{0,31}\Z')
_SHA256 = re.compile(r'[0-9a-f]{64}\Z')
_TOKEN = re.compile(r'[A-Za-z0-9][A-Za-z0-9._+-]{0,63}\Z')
_APK_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._+~-]{0,200}\.apk\Z')
_PKG_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._+-]{0,127}\Z')
_SYSTEM = re.compile(r'fusion-([0-9]+)\.([0-9]+)\.([0-9]+)(?:-([a-z0-9][a-z0-9.]*))?\Z')
_CHUNK = 1 << 20


class ExtensionError(Exception):
    """Base class. `code` is stable for programs; the message is for people."""
    code = 'extension'

    def __init__(self, message, **detail):
        super().__init__(message)
        self.detail = detail


class ExtensionFormatError(ExtensionError):
    code = 'format'


class ExtensionIntegrityError(ExtensionError):
    code = 'integrity'


class ExtensionIncompatible(ExtensionError):
    code = 'incompatible'


class ExtensionConflict(ExtensionError):
    code = 'conflict'


class ExtensionOriginError(ExtensionError):
    """Unsigned (and not allowed), or a signature that does not verify."""
    code = 'origin'


@dataclass(frozen=True)
class Package:
    file: str
    sha256: str
    bytes: int

    @property
    def name(self):
        return self.file[len(APK_DIR):]


@dataclass(frozen=True)
class Extension:
    path: str
    manifest_sha256: str
    id: str
    name: str
    version: str
    description: str
    group: str
    openwrt: str
    arch: str
    platforms: tuple
    packages: tuple
    world: tuple
    sources: tuple
    licenses: tuple = field(default=())
    signature: str = None  # the armored extension.json.sig, if the package has one
    min_system: str = None  # the oldest Fusion release it runs on, if the package names one

    @property
    def payload_bytes(self):
        """Sum of the APK file sizes (the compressed packages, not their installed size)."""
        return sum(p.bytes for p in self.packages)

    def record(self):
        """The fields a transaction/device record keeps: id, version and manifest hash."""
        return {'id': self.id, 'version': self.version, 'manifest_sha256': self.manifest_sha256}


def _fail(cls, en, zh, **detail):
    raise cls('%s / %s' % (en, zh), **detail)


def _safe_member(name):
    """A member path must be a plain relative path inside the archive."""
    if (not name or '\0' in name or '\\' in name or name.startswith('/') or
            re.match(r'[A-Za-z]:', name) or any(ord(c) < 32 or ord(c) == 127 for c in name)):
        return False
    parts = name.rstrip('/').split('/')
    return all(p not in ('', '.', '..') for p in parts)


def _string(obj, key, pattern=None, limit=512, optional=False):
    value = obj.get(key)
    if value is None and optional:
        return None
    if not isinstance(value, str) or not value.strip() or len(value) > limit or '\0' in value:
        _fail(ExtensionFormatError, 'Manifest field "%s" is missing or invalid' % key,
              '清单字段 "%s" 缺失或无效' % key, field=key)
    if pattern is not None and not pattern.match(value):
        _fail(ExtensionFormatError, 'Manifest field "%s" has an unacceptable value' % key,
              '清单字段 "%s" 的值不符合要求' % key, field=key)
    return value


def _string_list(obj, key, pattern, minimum=1, maximum=256):
    value = obj.get(key)
    if (not isinstance(value, list) or not minimum <= len(value) <= maximum or
            not all(isinstance(v, str) and pattern.match(v) for v in value) or
            len(set(value)) != len(value)):
        _fail(ExtensionFormatError, 'Manifest field "%s" must be a list of unique valid names' % key,
              '清单字段 "%s" 必须是互不重复的有效名称列表' % key, field=key)
    return tuple(value)


def _read_limited(archive, info, limit):
    """Read a member, refusing more bytes than the central directory announced or `limit`."""
    if info.file_size > limit:
        _fail(ExtensionFormatError, 'Archive member is too large: %s' % info.filename,
              '压缩包内的文件过大: %s' % info.filename)
    data = bytearray()
    with archive.open(info) as stream:
        while True:
            block = stream.read(_CHUNK)
            if not block:
                break
            data += block
            if len(data) > limit:
                _fail(ExtensionFormatError, 'Archive member is too large: %s' % info.filename,
                      '压缩包内的文件过大: %s' % info.filename)
    return bytes(data)


def _digest(archive, info, expected_bytes):
    h = hashlib.sha256()
    count = 0
    with archive.open(info) as stream:
        while True:
            block = stream.read(_CHUNK)
            if not block:
                break
            count += len(block)
            if count > expected_bytes:
                break
            h.update(block)
    return h.hexdigest(), count


def _validate_members(archive):
    infos = archive.infolist()
    if len(infos) > MAX_MEMBERS:
        _fail(ExtensionFormatError, 'Too many files in the package', '扩展包内的文件过多')
    seen = set()
    files = {}
    for info in infos:
        name = info.filename
        if not _safe_member(name):
            _fail(ExtensionFormatError, 'Unsafe path in the package: %r' % name,
                  '扩展包内含不安全的路径: %r' % name, path=name)
        key = name.rstrip('/')
        if key in seen or key.lower() in {s.lower() for s in seen}:
            _fail(ExtensionFormatError, 'Duplicate entry in the package: %s' % name,
                  '扩展包内有重复条目: %s' % name, path=name)
        seen.add(key)
        if info.flag_bits & 0x1:
            _fail(ExtensionFormatError, 'Encrypted entry in the package: %s' % name,
                  '扩展包内有加密条目: %s' % name, path=name)
        mode = info.external_attr >> 16
        if mode and (stat.S_ISLNK(mode) or stat.S_ISCHR(mode) or stat.S_ISBLK(mode) or
                     stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode)):
            _fail(ExtensionFormatError, 'Special file in the package: %s' % name,
                  '扩展包内有符号链接或设备文件: %s' % name, path=name)
        # OpenWrt's mu300-ext unpacks with busybox unzip: stored and deflated members only (what the builder writes)
        if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            _fail(ExtensionFormatError, 'Unsupported compression in the package: %s' % name,
                  '扩展包内的压缩方式不受支持: %s' % name, path=name)
        if info.is_dir():
            if not (key == LICENSE_DIR.rstrip('/') or key.startswith(LICENSE_DIR)):
                _fail(ExtensionFormatError, 'Unexpected directory in the package: %s' % name,
                      '扩展包内有不允许的目录: %s' % name, path=name)
            continue
        files[name] = info
    return files


def load_extension(path):
    """Validate a `.fusion-ext.zip` and return an Extension. Raises ExtensionError subclasses."""
    path = os.fspath(path)
    try:
        archive = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as exc:
        _fail(ExtensionFormatError, 'Not a readable extension package (%s)' % exc,
              '不是可读取的扩展包 (%s)' % exc)
    with archive:
        files = _validate_members(archive)
        if MANIFEST not in files:
            _fail(ExtensionFormatError, 'The package has no %s' % MANIFEST,
                  '扩展包缺少 %s' % MANIFEST)
        raw = _read_limited(archive, files[MANIFEST], MAX_MANIFEST_BYTES)
        try:
            manifest = json.loads(raw.decode('utf-8'))
        except (UnicodeDecodeError, ValueError) as exc:
            _fail(ExtensionFormatError, 'The manifest is not valid JSON (%s)' % exc,
                  '清单不是有效的 JSON (%s)' % exc)
        ext = _parse_manifest(manifest, path, hashlib.sha256(raw).hexdigest())
        _verify_files(archive, files, ext)
        licenses = tuple(sorted(n for n in files if n.startswith(LICENSE_DIR)))
        signature = None
        if SIGNATURE in files:
            signature = _read_limited(archive, files[SIGNATURE], MAX_SIGNATURE_BYTES).decode('utf-8', 'replace')
    return Extension(**{**ext.__dict__, 'licenses': licenses, 'signature': signature})


def _parse_manifest(manifest, path, manifest_sha256):
    if not isinstance(manifest, dict):
        _fail(ExtensionFormatError, 'The manifest must be a JSON object', '清单必须是 JSON 对象')
    fmt = manifest.get('format')
    if type(fmt) is not int or fmt != FORMAT:
        _fail(ExtensionFormatError, 'Unsupported package format %r (this installer reads format %d)' % (fmt, FORMAT),
              '不支持的扩展包格式 %r (本安装器只读取格式 %d)' % (fmt, FORMAT), format=fmt)
    ident = _string(manifest, 'id', _ID, 32)
    group = _string(manifest, 'group', _GROUP, 32, optional=True)
    packages = manifest.get('packages')
    if not isinstance(packages, list) or not 1 <= len(packages) <= MAX_PACKAGES:
        _fail(ExtensionFormatError, 'Manifest field "packages" must list the APK files',
              '清单字段 "packages" 必须列出 APK 文件', field='packages')
    rows, names = [], set()
    for entry in packages:
        if not isinstance(entry, dict):
            _fail(ExtensionFormatError, 'Manifest "packages" entries must be objects',
                  '清单 "packages" 的条目必须是对象', field='packages')
        name = entry.get('file')
        if (not isinstance(name, str) or not name.startswith(APK_DIR) or
                not _APK_NAME.match(name[len(APK_DIR):]) or not _safe_member(name)):
            _fail(ExtensionFormatError, 'Package file %r must be an .apk directly under apk/' % (name,),
                  '软件包文件 %r 必须是 apk/ 目录下的 .apk' % (name,), file=name)
        digest, size = entry.get('sha256'), entry.get('bytes')
        if not isinstance(digest, str) or not _SHA256.match(digest):
            _fail(ExtensionFormatError, 'Package %s has an invalid sha256' % name,
                  '软件包 %s 的 sha256 无效' % name, file=name)
        if type(size) is not int or not 0 < size <= MAX_APK_BYTES:
            _fail(ExtensionFormatError, 'Package %s has an invalid size' % name,
                  '软件包 %s 的大小无效' % name, file=name)
        if name.lower() in names:
            _fail(ExtensionFormatError, 'Package %s is listed twice' % name,
                  '软件包 %s 重复列出' % name, file=name)
        names.add(name.lower())
        rows.append(Package(name, digest, size))
    if sum(p.bytes for p in rows) > MAX_TOTAL_BYTES:
        _fail(ExtensionFormatError, 'The packages are too large', '软件包总量过大')
    sources = manifest.get('sources')
    if not isinstance(sources, list) or not sources:
        _fail(ExtensionFormatError, 'Manifest field "sources" must record where each component came from',
              '清单字段 "sources" 必须记录每个组件的来源', field='sources')
    kept = []
    for entry in sources:
        if not isinstance(entry, dict):
            _fail(ExtensionFormatError, 'Manifest "sources" entries must be objects',
                  '清单 "sources" 的条目必须是对象', field='sources')
        kept.append({k: _string(entry, k, limit=1024, optional=k not in ('name', 'url', 'license'))
                     for k in ('name', 'url', 'commit', 'license')} |
                    ({'sha256': entry['sha256']} if isinstance(entry.get('sha256'), str) else {}))
    platforms = _string_list(manifest, 'platforms', _TOKEN, 1, 32)
    world = _string_list(manifest, 'world', _PKG_NAME, 1, 64)
    return Extension(
        path=path, manifest_sha256=manifest_sha256, id=ident,
        name=_string(manifest, 'name', limit=64), version=_string(manifest, 'version', _TOKEN, 64),
        description=_string(manifest, 'description', limit=1024), group=group,
        openwrt=_string(manifest, 'openwrt', _TOKEN, 32), arch=_string(manifest, 'arch', _TOKEN, 64),
        platforms=platforms, packages=tuple(rows), world=world, sources=tuple(kept),
        min_system=_string(manifest, 'min_system', _SYSTEM, 64, optional=True))


def _verify_files(archive, files, ext):
    listed = {p.file: p for p in ext.packages}
    for name in files:
        if name == MANIFEST or name in listed:
            continue
        if name == SIGNATURE:
            if files[name].file_size > MAX_SIGNATURE_BYTES:
                _fail(ExtensionFormatError, 'Archive member is too large: %s' % name,
                      '压缩包内的文件过大: %s' % name, path=name)
            continue
        if name.startswith(LICENSE_DIR):
            if files[name].file_size > MAX_LICENSE_BYTES:
                _fail(ExtensionFormatError, 'License file is too large: %s' % name,
                      '许可证文件过大: %s' % name, path=name)
            continue
        _fail(ExtensionIntegrityError, 'Unlisted file in the package: %s' % name,
              '扩展包内有清单未列出的文件: %s' % name, path=name)
    for name, pkg in listed.items():
        info = files.get(name)
        if info is None:
            _fail(ExtensionIntegrityError, 'Listed package is missing: %s' % name,
                  '清单列出的软件包不存在: %s' % name, path=name)
        if info.file_size != pkg.bytes:
            _fail(ExtensionIntegrityError, 'Size of %s differs from the manifest' % name,
                  '%s 的大小与清单不一致' % name, path=name)
        digest, count = _digest(archive, info, pkg.bytes)
        if count != pkg.bytes or digest != pkg.sha256:
            _fail(ExtensionIntegrityError, 'SHA-256 of %s differs from the manifest' % name,
                  '%s 的 SHA-256 与清单不一致' % name, path=name)


def check_origin(ext, signers, verify, allow_unsigned=False, flag='--allow-unsigned'):
    """The principal that signed the package's manifest, or None for an unsigned package the caller
    allowed. `signers` is the allowed-signers text (fusion-signers), `verify` fusion_signature.verify,
    `flag` the caller's option that allows unsigned packages (named in the refusal).
    A signature that does not verify is always refused (ExtensionOriginError)."""
    if ext.signature is None:
        if allow_unsigned:
            return None
        _fail(ExtensionOriginError,
              'This extension package is not signed, so its origin cannot be verified; only for a package '
              'you built yourself, add %s' % flag,
              '此扩展包没有签名，无法验证来源；只有自己构建的包才可加 %s' % flag)
    with zipfile.ZipFile(ext.path) as archive:
        files = _validate_members(archive)
        raw = _read_limited(archive, files[MANIFEST], MAX_MANIFEST_BYTES) if MANIFEST in files else b''
    if hashlib.sha256(raw).hexdigest() != ext.manifest_sha256:
        _fail(ExtensionIntegrityError, 'Package changed since it was imported: %s' % MANIFEST,
              '扩展包在导入后被改动: %s' % MANIFEST, path=MANIFEST)
    try:
        return verify(raw, ext.signature, signers, NAMESPACE)
    except ValueError as exc:
        _fail(ExtensionOriginError, 'The extension signature is not valid: %s' % exc,
              '扩展包签名无效: %s' % exc)


def check_compatibility(ext, openwrt, arch, platform):
    """Raise ExtensionIncompatible, naming the first mismatch, unless the payload fits the target."""
    label = ext.name
    if ext.openwrt != openwrt:
        _fail(ExtensionIncompatible,
              '%s is built for OpenWrt %s, but this package carries OpenWrt %s' % (label, ext.openwrt, openwrt),
              '%s 面向 OpenWrt %s, 而当前载荷是 OpenWrt %s' % (label, ext.openwrt, openwrt),
              field='openwrt', expected=ext.openwrt, actual=openwrt)
    if ext.arch != arch:
        _fail(ExtensionIncompatible,
              '%s is built for %s, but this package uses %s' % (label, ext.arch, arch),
              '%s 面向 %s 架构, 而当前载荷是 %s' % (label, ext.arch, arch),
              field='arch', expected=ext.arch, actual=arch)
    if platform not in ext.platforms:
        _fail(ExtensionIncompatible,
              '%s supports %s, not this platform (%s)' % (label, ', '.join(ext.platforms), platform),
              '%s 只支持 %s, 不支持当前平台 (%s)' % (label, ', '.join(ext.platforms), platform),
              field='platform', expected=list(ext.platforms), actual=platform)


def system_key(version):
    """Sort key of a Fusion release, as fusion_index.version_key orders them: a test build (fusion-1.3.4-rc1) is
    older than its release."""
    match = _SYSTEM.match(version or '')
    if not match:
        raise ValueError('Not a Fusion release version: %r' % (version,))
    return tuple(int(part) for part in match.group(1, 2, 3)), 0 if match.group(4) else 1, match.group(4) or ''


def check_system(ext, system, installing=False):
    """Raise ExtensionIncompatible when the package needs a newer Fusion release than SYSTEM (None: a system that
    does not say which release it is, which no package that names one accepts). INSTALLING: SYSTEM is the one an
    update installs, not the one that runs."""
    if ext.min_system is None or (system and system_key(system) >= system_key(ext.min_system)):
        return
    if installing:
        _fail(ExtensionIncompatible,
              '%s needs system %s or newer, but the system being installed is %s; install a newer one, or leave this '
              'extension out' % (ext.name, ext.min_system, system or 'unknown'),
              '%s 需要系统 %s 或更新的版本, 而要安装的系统是 %s; 请安装更新的系统, 或者不带这个扩展' % (
                  ext.name, ext.min_system, system or '未知版本'),
              field='min_system', expected=ext.min_system, actual=system)
    _fail(ExtensionIncompatible,
          '%s needs system %s or newer, but this system is %s; update the system first' % (
              ext.name, ext.min_system, system or 'unknown'),
          '%s 需要系统 %s 或更新的版本, 而本系统是 %s; 请先升级系统' % (ext.name, ext.min_system, system or '未知版本'),
          field='min_system', expected=ext.min_system, actual=system)


def group_choices(extensions):
    """{group: [extensions]} for the grouped ones, in the given order (the UI shows 2+ as a radio set)."""
    groups = {}
    for ext in extensions:
        if ext.group:
            groups.setdefault(ext.group, []).append(ext)
    return groups


def check_groups(extensions):
    """Enforce unique ids and at most one extension per mutually exclusive group."""
    extensions = list(extensions)
    ids = {}
    for ext in extensions:
        if ext.id in ids:
            _fail(ExtensionConflict,
                  '"%s" was selected more than once' % ext.name, '"%s" 被重复选择' % ext.name, id=ext.id)
        ids[ext.id] = ext
    for group, members in group_choices(extensions).items():
        if len(members) > 1:
            names = ', '.join(m.name for m in members)
            _fail(ExtensionConflict,
                  'Only one extension of the "%s" group can be installed; selected: %s' % (group, names),
                  '"%s" 组的扩展只能选一个; 当前选择了: %s' % (group, names),
                  group=group, ids=[m.id for m in members])


def extract_packages(ext, directory):
    """Write the APKs into `directory` (flat), re-verifying each one, and return their paths in manifest order."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    out = []
    with zipfile.ZipFile(ext.path) as archive:
        files = _validate_members(archive)
        for pkg in ext.packages:
            info = files.get(pkg.file)
            if info is None or info.file_size != pkg.bytes:
                _fail(ExtensionIntegrityError, 'Package changed since it was imported: %s' % pkg.file,
                      '扩展包在导入后被改动: %s' % pkg.file, path=pkg.file)
            target = directory / pkg.name
            h, count = hashlib.sha256(), 0
            with archive.open(info) as src, open(str(target) + '.part', 'wb') as dst:
                while True:
                    block = src.read(_CHUNK)
                    if not block:
                        break
                    count += len(block)
                    if count > pkg.bytes:
                        break
                    h.update(block)
                    dst.write(block)
            if count != pkg.bytes or h.hexdigest() != pkg.sha256:
                os.unlink(str(target) + '.part')
                _fail(ExtensionIntegrityError, 'SHA-256 of %s differs from the manifest' % pkg.file,
                      '%s 的 SHA-256 与清单不一致' % pkg.file, path=pkg.file)
            os.replace(str(target) + '.part', target)
            out.append(target)
    return out
