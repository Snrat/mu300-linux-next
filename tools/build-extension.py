#!/usr/bin/env python3
"""Build one installer extension package (<id>-<version>.fusion-ext.zip).

    python3 tools/build-extension.py passwall2 --workspace WS --output release/extensions \
        --default-rootfs MU300_IMAGE --check-rootfs U30PRO_IMAGE [--check-rootfs F50PRO_IMAGE] \
        [--container-engine docker]

Recipes live in openwrt/extensions/<id>/recipe.json. The build

  1. fetches every source at its pinned commit (nothing is taken from a moving branch),
  2. compiles the recipe's packages in the pinned OpenWrt 25.12.6 armsr/armv8 SDK container
     (its own named volume, fusion-ext-sdk-25.12.6),
  3. simulates installing the recipe's `world` into a copy of the default image's apk database
     with the official 25.12.6 feeds and the freshly built APKs, and fails on any missing
     dependency or any change to a package the default image already carries,
  4. collects the closure (built APKs plus the signature-verified official ones),
  5. writes extension.json and LICENSES/ (with the recipe's patches/ under LICENSES/patches/), zips
     the package, re-checks that it resolves with no network at all on every given image, and
     verifies it with installer/backend/extension.py.

A recipe package may list patches (openwrt/extensions/<id>/patches/<file>); the SDK build applies
them in order to the copied package directory with `patch -p1 --fuzz=0` after the Makefile checks,
and stops on any hunk that does not apply exactly.

Each image names its profile in etc/mu300/release.json (mu300: ums9620; u30pro, f50pro: ums9632).
Every platform the recipe declares needs an image (--default-rootfs or --check-rootfs), because
the images carry different package sets; this is checked before anything is fetched or built.

Specified in docs/EXTENSIONS.zh-CN.md. Host requirements: Python 3.11+, git and a Docker
compatible engine (tools/fusion-podman/docker maps the calls to Podman via FUSION_PODMAN).
The dependency simulation runs in an aarch64 container (qemu binfmt on an x86-64 host).
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile

TOP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOP / 'installer'))
from backend import extension as extlib  # noqa: E402

RECIPES = TOP / 'openwrt' / 'extensions'
SDK_IMAGE = 'fusion-ext-sdk-build'
SDK_VOLUME = 'fusion-ext-sdk-25.12.6'
SDK_DIR = 'openwrt-sdk-25.12.6-armsr-armv8_gcc-14.3.0_musl.Linux-x86_64'
DEPCHECK_IMAGE = 'u30pro-rootfs:25.12.6'
STAMP_FILES = ('build-inner.py', 'sdk.Dockerfile')
# Every build container gets a minimal init as PID 1 (podman: catatonit, docker: tini). Without it
# build-inner.py is PID 1 and never reaps the orphans of the SDK's make runs, so zombies pile up until the
# container's process limit (2048) stops the build, as it did for Nikki's kernel-module passes.
RUN = ('run', '--rm', '--init')
ZIP_TIME = (2026, 1, 1, 0, 0, 0)

_HEX40 = re.compile(r'[0-9a-f]{40}\Z')
_HEX64 = re.compile(r'[0-9a-f]{64}\Z')
_ID = re.compile(r'[a-z][a-z0-9_-]{0,31}\Z')
_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._+-]{0,127}\Z')
_SYSTEM = re.compile(r'fusion-[0-9]+\.[0-9]+\.[0-9]+(-[a-z0-9][a-z0-9.]*)?\Z')
_PATCH = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,95}\.patch\Z')
# The package carries each recipe patch as a notice of the change (GPL-3.0 section 5a); members under LICENSES/
# are the only extra files every reader of format 1 accepts.
PATCH_MEMBER = 'LICENSES/patches/'


class BuildError(Exception):
    pass


# ---------------------------------------------------------------- recipes (offline)

def _need(cond, message):
    if not cond:
        raise BuildError('recipe: ' + message)


def validate_recipe(recipe, recipe_id=None):
    """Check a recipe's structure and cross references. Returns the recipe."""
    _need(isinstance(recipe, dict) and recipe.get('format') == 1, 'format must be 1')
    ident = recipe.get('id')
    _need(isinstance(ident, str) and _ID.match(ident), 'bad id')
    _need(recipe_id is None or ident == recipe_id, 'id %r does not match its directory %r' % (ident, recipe_id))
    for key in ('name', 'description', 'openwrt', 'arch'):
        _need(isinstance(recipe.get(key), str) and recipe[key].strip(), 'missing %s' % key)
    _need(recipe['openwrt'] == '25.12.6' and recipe['arch'] == 'aarch64_generic',
          'the SDK container is pinned to OpenWrt 25.12.6 / aarch64_generic')
    _need(recipe.get('group') is None or _ID.match(recipe['group'] or ''), 'bad group')
    # only when the package cannot work on an older system: devices older than it are told to update first
    _need(recipe.get('min_system') is None or _SYSTEM.match(str(recipe['min_system'])), 'bad min_system')
    plats = recipe.get('platforms')
    _need(isinstance(plats, list) and plats and all(isinstance(p, str) and p for p in plats), 'bad platforms')
    version = recipe.get('version')
    _need(isinstance(version, dict) and isinstance(version.get('upstream'), str) and
          re.match(r'[A-Za-z0-9][A-Za-z0-9._+]*\Z', version['upstream']) and
          type(version.get('build')) is int and version['build'] >= 1, 'bad version')
    world = recipe.get('world')
    _need(isinstance(world, list) and world and all(isinstance(w, str) and _NAME.match(w) for w in world)
          and len(set(world)) == len(world), 'bad world')
    sources = recipe.get('sources')
    _need(isinstance(sources, list) and sources, 'no sources')
    names = set()
    for s in sources:
        _need(isinstance(s, dict), 'source entries must be objects')
        _need(isinstance(s.get('name'), str) and _NAME.match(s['name']) and s['name'] not in names, 'bad source name')
        names.add(s['name'])
        _need(isinstance(s.get('url'), str) and s['url'].startswith('https://'), '%s: url must be https' % s['name'])
        _need(isinstance(s.get('commit'), str) and _HEX40.match(s['commit']), '%s: commit must be a full SHA-1' % s['name'])
        _need(isinstance(s.get('license'), str) and s['license'], '%s: license is required' % s['name'])
        lf = s.get('license_file', False)
        _need(lf is None or (isinstance(lf, str) and lf and '..' not in lf and not lf.startswith('/')),
              '%s: license_file must be a path in the repository, or null when upstream has none' % s['name'])
        if 'sha256' in s:
            _need(isinstance(s['sha256'], str) and _HEX64.match(s['sha256']), '%s: bad sha256' % s['name'])
    sdk = recipe.get('sdk')
    _need(isinstance(sdk, dict), 'missing sdk')
    _need(isinstance(sdk.get('feeds'), list) and all(f in ('packages', 'luci', 'routing') for f in sdk['feeds']),
          'bad sdk.feeds')
    outputs, patches = [], []
    for pkg in sdk.get('packages', []):
        _need(pkg.get('source') in names, 'package %s: unknown source %r' % (pkg.get('name'), pkg.get('source')))
        _need(isinstance(pkg.get('path'), str) and '..' not in pkg['path'] and not pkg['path'].startswith('/'),
              'package %s: bad path' % pkg.get('name'))
        # patches/<file>, applied in order to the package directory after the Makefile checks (patch -p1)
        own = pkg.get('patches', [])
        _need(isinstance(own, list) and all(isinstance(p, str) and _PATCH.match(p) for p in own),
              'package %s: bad patches' % pkg.get('name'))
        for p in own:
            _need((RECIPES / ident / 'patches' / p).is_file(), 'package %s: patch %s is missing' % (pkg['name'], p))
        patches += own
        _need(isinstance(pkg.get('outputs'), list) and pkg['outputs'], 'package %s: no outputs' % pkg.get('name'))
        for key, value in (pkg.get('expect') or {}).items():
            _need(re.match(r'[A-Z_]+\Z', key) and isinstance(value, str), 'package %s: bad expect' % pkg['name'])
        for line in pkg.get('config', []):
            _need(isinstance(line, str) and re.match(r'CONFIG_[A-Za-z0-9_]+=[ymn]\Z', line),
                  'package %s: bad config line' % pkg['name'])
        if 'release' in pkg:
            _need(type(pkg['release']) is int and pkg['release'] >= 1, 'package %s: bad release' % pkg['name'])
        outputs += pkg['outputs']
    for name in sdk.get('local_packages', []):
        outputs.append(name)
        _need((RECIPES / ident / 'packages' / name / 'Makefile').is_file(), 'local package %s has no Makefile' % name)
    _need(len(set(outputs)) == len(outputs) and outputs, 'outputs must be unique')
    _need(len(set(patches)) == len(patches), 'a patch file belongs to one package and is listed once')
    downloads = recipe.get('downloads', [])
    for d in downloads:
        _need(d.get('source') in names and d.get('package') in sdk.get('local_packages', []),
              'download %s: unknown source or package' % d.get('name'))
        _need(isinstance(d.get('url'), str) and d['url'].startswith('https://') and
              d['url'].endswith('/' + str(d.get('file'))), 'download %s: url must end with its file name' % d.get('name'))
        _need(isinstance(d.get('sha256'), str) and _HEX64.match(d['sha256']), 'download %s: bad sha256' % d.get('name'))
        _need(isinstance(d.get('version'), str) and d['version'], 'download %s: bad version' % d.get('name'))
    for name in sdk.get('local_packages', []):
        _need(len([d for d in downloads if d['package'] == name]) == 1, 'local package %s needs one download' % name)
    # Every world entry must be something this recipe builds, or something the official feeds carry
    # (checked by the dependency simulation, not here).
    return recipe


def load_recipe(ident, recipes=None):
    path = Path(recipes or RECIPES) / ident / 'recipe.json'
    if not path.is_file():
        known = sorted(p.name for p in Path(recipes or RECIPES).glob('*/recipe.json') for p in [p.parent])
        raise BuildError('no recipe %r (known: %s)' % (ident, ', '.join(known) or 'none'))
    try:
        recipe = json.loads(path.read_text(encoding='utf-8'))
    except ValueError as exc:
        raise BuildError('recipe: %s is not valid JSON (%s)' % (path, exc))
    return validate_recipe(recipe, ident)


def recipe_version(recipe):
    return '%s-%d' % (recipe['version']['upstream'], recipe['version']['build'])


def package_filename(recipe):
    return '%s-%s%s' % (recipe['id'], recipe_version(recipe), extlib.SUFFIX)


def recipe_stamp(recipe_dir):
    """Fingerprint of everything that decides the compiled APKs."""
    h = hashlib.sha256()
    files = [Path(recipe_dir) / 'recipe.json'] + sorted((Path(recipe_dir) / 'packages').rglob('*'))
    files += sorted((Path(recipe_dir) / 'patches').rglob('*'))
    files += [RECIPES / n for n in STAMP_FILES]
    for p in files:
        if p.is_file():
            h.update(p.name.encode() + b'\0' + p.read_bytes() + b'\0')
    return h.hexdigest()


# ---------------------------------------------------------------- manifest and package (offline)

def apk_identity(filename):
    """('xray-core', '26.11.9-r100') from 'xray-core-26.11.9-r100.apk'."""
    m = re.match(r'(?P<name>.+?)-(?P<version>[0-9].*)\.apk\Z', filename)
    if not m:
        raise BuildError('cannot read a package name from %s' % filename)
    return m.group('name'), m.group('version')


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def recipe_patches(recipe):
    """[(package, source, file name, Path)] in the order the build applies them."""
    return [(pkg['name'], pkg['source'], name, RECIPES / recipe['id'] / 'patches' / name)
            for pkg in recipe['sdk'].get('packages', []) for name in pkg.get('patches', [])]


def patch_members(recipe):
    """{'LICENSES/patches/<file>': bytes}: the changes made to the upstream sources, shipped with the package."""
    return {PATCH_MEMBER + name: path.read_bytes() for _, _, name, path in recipe_patches(recipe)}


def build_manifest(recipe, apks):
    """extension.json content. `apks` is a list of Paths; entries are sorted by file name. A package named like
    a tagged source must have that version: an official one is whatever the feed holds on the day of the build."""
    tags = {s['name']: s['tag'] for s in recipe['sources'] if s.get('tag')}
    packages = []
    for path in sorted(apks, key=lambda p: p.name):
        name, version = apk_identity(path.name)
        if name in tags and re.sub(r'-r[0-9]+\Z', '', version) != tags[name].removeprefix('v'):
            raise BuildError('%s is not the version of its source in the recipe (tag %s); update tag, commit and '
                             'sha256 of that source' % (path.name, tags[name]))
        packages.append({'file': 'apk/' + path.name, 'sha256': sha256_file(path), 'bytes': path.stat().st_size})
    sources = []
    for s in recipe['sources']:
        entry = {'name': s['name'], 'url': s['url'], 'commit': s['commit'], 'license': s['license']}
        if s.get('tag'):
            entry['tag'] = s['tag']
        if s.get('sha256'):
            entry['sha256'] = s['sha256']
        sources.append(entry)
    manifest = {
        'format': extlib.FORMAT, 'id': recipe['id'], 'name': recipe['name'],
        'version': recipe_version(recipe), 'description': recipe['description'],
        'openwrt': recipe['openwrt'], 'arch': recipe['arch'], 'platforms': list(recipe['platforms']),
        'packages': packages, 'world': list(recipe['world']), 'sources': sources,
    }
    if recipe.get('group'):
        manifest['group'] = recipe['group']
    if recipe.get('min_system'):
        manifest['min_system'] = recipe['min_system']
    # readers of format 1 ignore fields they do not know, so devices that predate this one still install it
    patched = [{'package': pkg, 'source': source, 'file': PATCH_MEMBER + name, 'sha256': sha256_file(path)}
               for pkg, source, name, path in recipe_patches(recipe)]
    if patched:
        manifest['patches'] = patched
    return manifest


def write_package(path, manifest, apks, licenses):
    """Write the zip atomically and byte-reproducibly (fixed times and order). `licenses` maps
    'LICENSES/<name>.txt' to bytes."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + '.part')
    members = [(extlib.MANIFEST, (json.dumps(manifest, indent=2, ensure_ascii=False) + '\n').encode('utf-8'))]
    members += [('apk/' + p.name, p.read_bytes()) for p in sorted(apks, key=lambda p: p.name)]
    members += sorted(licenses.items())
    with zipfile.ZipFile(part, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name, data in members:
            info = zipfile.ZipInfo(name, ZIP_TIME)
            info.compress_type = zipfile.ZIP_STORED if name.endswith('.apk') else zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, data)
    os.replace(part, path)


# ---------------------------------------------------------------- dependency simulation (offline parts)

_ACTION = re.compile(r'\(\s*\d+/\d+\)\s+(?P<action>\w+)\s+(?P<name>\S+)\s+\((?P<version>[^)]*)\)')


def parse_simulation(text):
    """Parse `apk add --simulate` output into [(action, name, version)]. Raises on an apk error."""
    rows = []
    for line in text.splitlines():
        m = _ACTION.search(line)
        if m:
            rows.append((m.group('action'), m.group('name'), m.group('version')))
    return rows


def check_simulation(rows, built, world):
    """Return [(name, version)] to ship. Fails when the transaction changes anything the default image
    has, when a built APK was not the one chosen, or when a world entry is not installed or provided."""
    problems = []
    ship = []
    for action, name, version in rows:
        if action != 'Installing':
            problems.append('%s %s (%s) would change the default image' % (action, name, version))
        else:
            ship.append((name, version))
    chosen = dict(ship)
    for name, version in built.items():
        if name not in chosen:
            problems.append('built package %s is not installed by the resolution (nothing needs it, or it conflicts)' % name)
        elif chosen[name] != version:
            problems.append('built %s %s lost to %s from the feeds' % (name, version, chosen[name]))
    if problems:
        raise BuildError('dependency check failed:\n  ' + '\n  '.join(problems))
    return ship


def read_default_apk_db(source, dest):
    """Copy the apk database, keys and feed list of the default image into `dest`; return
    (info dict, source sha256). `source`: rootfs .tar.gz, a release zip holding
    payload/mu300-openwrt.tar.gz, or a directory."""
    source = Path(source)
    wanted = ('lib/apk/db/', 'etc/apk/', 'etc/openwrt_release', 'etc/mu300/release.json')
    dest = Path(dest)
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    tmp = None
    try:
        if source.is_dir():
            digest = 'directory'
            for rel in wanted:
                src = source / rel
                if src.is_dir():
                    shutil.copytree(src, dest / rel)
                elif src.is_file():
                    (dest / rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dest / rel)
        else:
            tar_path = source
            if zipfile.is_zipfile(source):
                tmp = tempfile.TemporaryDirectory()
                with zipfile.ZipFile(source) as z:
                    inner = [n for n in z.namelist() if n.endswith('payload/mu300-openwrt.tar.gz')]
                    if len(inner) != 1:
                        raise BuildError('%s holds no single payload/mu300-openwrt.tar.gz' % source)
                    z.extract(inner[0], tmp.name)
                tar_path = Path(tmp.name) / inner[0]
            digest = sha256_file(tar_path)
            with tarfile.open(tar_path, 'r:*') as t:
                for member in t:
                    rel = member.name[2:] if member.name.startswith('./') else member.name
                    if not any(rel == w.rstrip('/') or rel.startswith(w) for w in wanted):
                        continue
                    if '..' in rel.split('/') or member.issym() or member.islnk():
                        continue
                    target = dest / rel
                    if member.isdir():
                        target.mkdir(parents=True, exist_ok=True)
                    elif member.isfile():
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with t.extractfile(member) as src, open(target, 'wb') as out:
                            shutil.copyfileobj(src, out)
    finally:
        if tmp:
            tmp.cleanup()
    release = {}
    rel_file = dest / 'etc' / 'openwrt_release'
    if rel_file.is_file():
        for line in rel_file.read_text().splitlines():
            m = re.match(r"(\w+)='(.*)'", line)
            if m:
                release[m.group(1)] = m.group(2)
    for need in ('lib/apk/db/installed', 'etc/apk/world', 'etc/apk/arch'):
        if not (dest / need).is_file():
            raise BuildError('default rootfs has no %s' % need)
    profile = None
    identity = dest / 'etc/mu300/release.json'
    if identity.is_file():
        try:
            profile = json.loads(identity.read_text()).get('profile')
        except (ValueError, AttributeError):
            raise BuildError('default rootfs has an unreadable etc/mu300/release.json')
    info = {'release': release.get('DISTRIB_RELEASE'), 'arch': (dest / 'etc/apk/arch').read_text().strip(),
            'profile': profile}
    return info, digest


# Each image's own profile (etc/mu300/release.json) and the platform its extensions declare. The images' package sets
# differ (U30 Pro / F50 Pro are assembled by their own packager), so a closure collected against one image is checked
# against an image of every platform the recipe declares.
PLATFORM_OF_PROFILE = {'mu300': 'ums9620', 'u30pro': 'ums9632', 'f50pro': 'ums9632'}


def image_platform(info, source):
    platform = PLATFORM_OF_PROFILE.get(info.get('profile'))
    if not platform:
        raise BuildError('%s names no known image profile in etc/mu300/release.json (%r; known: %s)' % (
            source, info.get('profile'), ', '.join(sorted(PLATFORM_OF_PROFILE))))
    return platform


def check_image_coverage(recipe, images):
    """images: [(source, platform)]. Every declared platform needs an image, and every image a declared platform."""
    declared = recipe['platforms']
    for source, platform in images:
        if platform not in declared:
            raise BuildError('%s is a %s image; the recipe declares only %s' % (source, platform, ', '.join(declared)))
    missing = [p for p in declared if p not in {platform for _, platform in images}]
    if missing:
        raise BuildError('the recipe declares %s, but no default image of %s was given (--default-rootfs, --check-rootfs)'
                         % (', '.join(declared), ', '.join(missing)))


def read_feeds(root):
    """The default image's own repository list (distfeeds.list), comments removed."""
    feeds = []
    for f in sorted((Path(root) / 'etc' / 'apk' / 'repositories.d').glob('*.list')):
        for line in f.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith('#'):
                feeds.append(line)
    if not feeds:
        raise BuildError('the default rootfs lists no package feeds')
    return feeds


# ---------------------------------------------------------------- containers and sources (online)

class Engine:
    def __init__(self, command):
        self.command = shlex.split(command)

    def run(self, *args, capture=False, check=True):
        print('+', ' '.join(self.command + list(args)), flush=True)
        result = subprocess.run(self.command + list(args), text=True, errors='replace',
                                stdout=subprocess.PIPE if capture else None,
                                stderr=subprocess.STDOUT if capture else None)
        if check and result.returncode:
            if capture:
                sys.stdout.write(result.stdout or '')
            raise BuildError('%s failed (exit %d)' % (' '.join(args[:2]), result.returncode))
        return result


def git(*args, cwd=None):
    subprocess.run(['git', '-c', 'advice.detachedHead=false', *args], cwd=cwd, check=True,
                   env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'})


def fetch_sources(recipe, directory):
    """Check out each source at its pinned commit; returns {name: Path}."""
    directory = Path(directory)
    result = {}
    for s in recipe['sources']:
        target = directory / ('%s-%s' % (s['name'], s['commit'][:12]))
        head = None
        if (target / '.git').exists():
            out = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=target, text=True, capture_output=True)
            head = out.stdout.strip() if out.returncode == 0 else None
        if head != s['commit']:
            if target.exists():
                shutil.rmtree(target)
            target.mkdir(parents=True)
            git('init', '-q', cwd=target)
            git('fetch', '-q', '--depth', '1', s['url'], s['commit'], cwd=target)
            git('checkout', '-q', 'FETCH_HEAD', cwd=target)
            out = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=target, text=True, capture_output=True)
            if out.stdout.strip() != s['commit']:
                raise BuildError('%s: fetched %s, the recipe pins %s' % (s['name'], out.stdout.strip(), s['commit']))
        result[s['name']] = target
    return result


def read_licenses(recipe, checkouts):
    """{'LICENSES/<source>.txt': bytes} from the pinned checkouts."""
    out = {}
    for s in recipe['sources']:
        if s['license_file'] is None:
            continue
        path = checkouts[s['name']] / s['license_file']
        if not path.is_file():
            raise BuildError('%s: license file %s not found at the pinned commit' % (s['name'], s['license_file']))
        out['LICENSES/%s.txt' % s['name']] = path.read_bytes()
    return out


def build_sdk(engine, recipe, recipe_dir, checkouts, out_dir, jobs):
    engine.run('build', '-q', '-t', SDK_IMAGE, '-f', str(RECIPES / 'sdk.Dockerfile'), str(RECIPES))
    engine.run('volume', 'create', SDK_VOLUME)
    args = [*RUN, '-v', '%s:/cache' % SDK_VOLUME, '-v', '%s:/ext:ro' % RECIPES,
            '-v', '%s:/recipe:ro' % recipe_dir, '-v', '%s:/out' % out_dir, '-e', 'JOBS=%d' % jobs]
    used = {p['source'] for p in recipe['sdk'].get('packages', [])}
    for name in sorted(used):
        args += ['-v', '%s:/src/%s:ro' % (checkouts[name], name)]
    engine.run(*args, SDK_IMAGE, 'python3', '/ext/build-inner.py')


def depcheck_container(engine, workdir, script, *extra, mounts=()):
    engine.run(*RUN, '--platform', 'linux/arm64', '-v', '%s:/w' % workdir,
               '-v', '%s:/ext:ro' % RECIPES, *mounts, DEPCHECK_IMAGE, 'sh', '/ext/depcheck.sh', script, *extra)


def make_index(engine, directory):
    """Index the APKs in `directory` as packages.adb with the SDK's own apk (the target image's apk
    has no mkndx). The index is unsigned, so the simulations use --allow-untrusted for it."""
    engine.run(*RUN, '-v', '%s:/cache:ro' % SDK_VOLUME, '-v', '%s:/idx' % directory, SDK_IMAGE,
               'sh', '-c', 'cd /idx && rm -f packages.adb && /cache/%s/staging_dir/host/bin/apk mkndx '
               '--allow-untrusted --output packages.adb ./*.apk' % SDK_DIR)


def depcheck(engine, recipe, state, default_root, feeds, built, offline):
    """Resolve the world against default image + feeds + built APKs. Returns [(name, version)]."""
    work = state / 'depcheck'
    work.mkdir(parents=True, exist_ok=True)
    for name in ('root', 'local', 'out'):
        shutil.rmtree(work / name, ignore_errors=True)
    shutil.copytree(default_root, work / 'root')
    (work / 'local').mkdir()
    for p in built:
        shutil.copy2(p, work / 'local' / p.name)
    make_index(engine, work / 'local')
    (work / 'feeds').write_text('\n'.join(feeds) + '\n')
    (work / 'world').write_text('\n'.join(recipe['world']) + '\n')
    (work / 'cache').mkdir(exist_ok=True)
    (work / 'out').mkdir()
    depcheck_container(engine, work, 'resolve', 'offline' if offline else 'online')
    text = (work / 'out' / 'simulate.txt').read_text(errors='replace')
    print(text)
    return check_simulation(parse_simulation(text), dict(apk_identity(p.name) for p in built), recipe['world'])


def collect_official(engine, state, default_root, ship, built_files, offline):
    """Fetch (signature-verified) every shipped APK that is not one of ours into the cache."""
    work = state / 'depcheck'
    pool = state / 'official'
    pool.mkdir(exist_ok=True)
    ours = {p.name for p in built_files}
    need = [(n, v) for n, v in ship if '%s-%s.apk' % (n, v) not in ours]
    missing = [(n, v) for n, v in need if not (pool / ('%s-%s.apk' % (n, v))).is_file()]
    if missing:
        if offline:
            raise BuildError('offline: %d official APKs are not cached yet (first build needs the network)' % len(missing))
        # apk fetch takes names only (it rejects name=version); the result is compared with the
        # resolution, so a different version from the same feeds is an error, not a surprise.
        (work / 'fetch').write_text('\n'.join(n for n, _ in missing) + '\n')
        shutil.rmtree(work / 'out' / 'fetched', ignore_errors=True)
        depcheck_container(engine, work, 'fetch')
        wanted = {'%s-%s.apk' % nv for nv in missing}
        got = {f.name for f in (work / 'out' / 'fetched').iterdir()}
        if got != wanted:
            raise BuildError('apk fetch returned %s, the resolution needs %s' % (
                sorted(got - wanted), sorted(wanted - got)))
        for f in (work / 'out' / 'fetched').iterdir():
            shutil.move(str(f), str(pool / f.name))
    # apk checks every downloaded package against the signed repository index; the files are not signed
    # one by one, so `apk verify` cannot be used on them afterwards. Their hashes are recorded at download
    # and checked on every reuse instead.
    sums_file = pool / 'SHA256SUMS'
    sums = {}
    if sums_file.is_file():
        for line in sums_file.read_text().splitlines():
            digest, _, name = line.partition('  ')
            sums[name] = digest
    files = []
    for n, v in need:
        p = pool / ('%s-%s.apk' % (n, v))
        if not p.is_file():
            raise BuildError('official package %s %s was not fetched' % (n, v))
        digest = sha256_file(p)
        if p.name in sums and sums[p.name] != digest:
            raise BuildError('cached %s no longer matches the hash recorded when apk downloaded it; '
                             'delete %s and build again' % (p.name, p))
        sums[p.name] = digest
        files.append(p)
    sums_file.write_text(''.join('%s  %s\n' % (d, n) for n, d in sorted(sums.items())))
    return files


def offline_closure_check(engine, recipe, state, default_root, apks):
    """Resolve the world from the package's own APKs only, no feeds and no network."""
    work = state / 'closure'
    shutil.rmtree(work, ignore_errors=True)
    for name in ('local', 'out'):
        (work / name).mkdir(parents=True)
    shutil.copytree(default_root, work / 'root')
    for p in apks:
        shutil.copy2(p, work / 'local' / p.name)
    make_index(engine, work / 'local')
    (work / 'world').write_text('\n'.join(recipe['world']) + '\n')
    depcheck_container(engine, work, 'closure')
    text = (work / 'out' / 'simulate.txt').read_text(errors='replace')
    print(text)
    rows = parse_simulation(text)
    bad = [r for r in rows if r[0] != 'Installing']
    got = sorted('%s-%s.apk' % (n, v) for a, n, v in rows if a == 'Installing')
    want = sorted(p.name for p in apks)
    if bad or got != want:
        raise BuildError('the package does not resolve on its own: extra=%s missing=%s changes=%s' % (
            sorted(set(got) - set(want)), sorted(set(want) - set(got)), bad))


# ---------------------------------------------------------------- main

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('id', help='extension id (a directory under openwrt/extensions)')
    ap.add_argument('--workspace', required=True, help='download, source and APK cache directory')
    ap.add_argument('--output', required=True, help='directory that receives the .fusion-ext.zip (release/extensions)')
    ap.add_argument('--default-rootfs', default=os.environ.get('FUSION_DEFAULT_ROOTFS'),
                    help='default image rootfs: mu300-openwrt.tar.gz, a release ZIP, or a directory')
    ap.add_argument('--check-rootfs', action='append', default=[], metavar='ROOTFS',
                    help='another default image (same forms) the package must install on with only its own APKs; '
                         'repeat so that every platform the recipe declares has an image')
    ap.add_argument('--container-engine', default=os.environ.get('FUSION_CONTAINER_ENGINE', 'docker'),
                    help='container CLI (docker, podman, or tools/fusion-podman/docker with FUSION_PODMAN set)')
    ap.add_argument('--jobs', type=int, default=int(os.environ.get('FUSION_EXT_JOBS', '4')))
    ap.add_argument('--rebuild', action='store_true', help='recompile even when the recipe is unchanged')
    ap.add_argument('--offline', action='store_true', help='use only cached indexes and APKs (after a first build)')
    args = ap.parse_args(argv)
    if not args.default_rootfs:
        ap.error('--default-rootfs (or FUSION_DEFAULT_ROOTFS) is required: the dependency check runs against it')

    recipe_dir = RECIPES / args.id
    recipe = load_recipe(args.id)
    ws = Path(args.workspace).resolve() / 'extensions'
    state = ws / args.id
    state.mkdir(parents=True, exist_ok=True)
    engine = Engine(args.container_engine)

    # The first image decides the closure; each one, the first included, must take it with no feeds at all.
    images = []
    for index, source in enumerate([args.default_rootfs] + args.check_rootfs):
        root = state / ('default-root' if index == 0 else 'check-root-%d' % index)
        info, digest = read_default_apk_db(source, root)
        if info['release'] != recipe['openwrt'] or info['arch'] != recipe['arch']:
            raise BuildError('the default rootfs %s is OpenWrt %s / %s, the recipe targets %s / %s' % (
                source, info['release'], info['arch'], recipe['openwrt'], recipe['arch']))
        images.append({'source': str(source), 'root': root, 'profile': info['profile'],
                       'platform': image_platform(info, source), 'sha256': digest})
    check_image_coverage(recipe, [(i['source'], i['platform']) for i in images])
    rootfs_digest = images[0]['sha256']
    feeds = read_feeds(state / 'default-root')

    checkouts = fetch_sources(recipe, ws / 'src')

    apk_dir = state / 'build' / 'apk'
    stamp = recipe_stamp(recipe_dir)
    stamp_file = state / 'build' / 'stamp'
    if args.rebuild or not apk_dir.is_dir() or not stamp_file.is_file() or stamp_file.read_text() != stamp:
        (state / 'build').mkdir(parents=True, exist_ok=True)
        if stamp_file.exists():
            stamp_file.unlink()
        build_sdk(engine, recipe, recipe_dir, checkouts, state / 'build', args.jobs)
        stamp_file.write_text(stamp)
    else:
        print('SDK build: reusing the APKs compiled from this recipe')
    built = sorted(apk_dir.glob('*.apk'))
    expected = [o for p in recipe['sdk'].get('packages', []) for o in p['outputs']] + list(recipe['sdk'].get('local_packages', []))
    if sorted(apk_identity(p.name)[0] for p in built) != sorted(expected):
        raise BuildError('the build produced %s, the recipe lists %s' % ([p.name for p in built], expected))

    ship = depcheck(engine, recipe, state, state / 'default-root', feeds, built, args.offline)
    official = collect_official(engine, state, state / 'default-root', ship, built, args.offline)
    apks = built + official
    if sorted(p.name for p in apks) != sorted('%s-%s.apk' % nv for nv in ship):
        raise BuildError('the collected APKs differ from the resolution')

    manifest = build_manifest(recipe, apks)
    out = Path(args.output) / package_filename(recipe)
    write_package(out, manifest, apks, {**read_licenses(recipe, checkouts), **patch_members(recipe)})
    ext = extlib.load_extension(out)
    for platform in recipe['platforms']:
        extlib.check_compatibility(ext, recipe['openwrt'], recipe['arch'], platform)
    for image in images:
        try:
            offline_closure_check(engine, recipe, state, image['root'], apks)
        except BuildError as exc:
            raise BuildError('%s (%s, %s): %s' % (image['source'], image['profile'], image['platform'], exc))

    record = {'package': out.name, 'sha256': sha256_file(out), 'bytes': out.stat().st_size,
              'manifest_sha256': ext.manifest_sha256, 'recipe_stamp': stamp, 'default_rootfs_sha256': rootfs_digest,
              'images': [{k: i[k] for k in ('profile', 'platform', 'sha256')} for i in images],
              'feeds': feeds, 'built_at': int(time.time()), 'apks': {p.name: sha256_file(p) for p in apks}}
    (state / 'build-record.json').write_text(json.dumps(record, indent=2) + '\n')
    print('%s  %d bytes  %s' % (record['sha256'], record['bytes'], out))
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except BuildError as exc:
        print('build-extension: %s' % exc, file=sys.stderr)
        sys.exit(1)
