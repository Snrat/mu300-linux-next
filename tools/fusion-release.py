#!/usr/bin/env python3
"""Write, check and publish the signed release index of a Fusion release, and the signed catalog of the
extension packages.

A release (G4) is the four bundles tools/fusion-bundle.py writes, each signed: one for each computer
(MU300-<version>-windows-x64.zip, -macos-arm64.zip, -linux-x64.zip) and the device update
(MU300-<version>-device-update.zip), which the index names because a device's online update downloads it whole;
with a copy of the extension bundle (fusion-extensions-bundle.zip) as it stands in the release `extensions`, and
a copy of each package the bundle holds (<id>-<version>.fusion-ext.zip), for those who want one extension.

  fusion-release.py index BUNDLE --notes-zh FILE --notes-en FILE [--published YYYY-MM-DD] --out DIRECTORY
      checks that BUNDLE is the signed device update, then writes DIRECTORY/fusion-index.json (the bytes to sign)
  ssh-keygen -Y sign -f KEY -n mu300-fusion-index DIRECTORY/fusion-index.json
      run by the key holder, as for the bundles (docs/FUSION-SIGNING.zh-CN.md)
  fusion-release.py check DIRECTORY
      DIRECTORY holds the four bundles and their .sha256, fusion-index.json and fusion-index.json.sig, and the
      extension bundle with each of its packages: every signature, the device bundle's size and digest, the
      versions, the same firmware in all four bundles, the extension bundle's catalog and packages, and the
      packages next to it (the ones it holds, the same bytes, no others) must agree
  fusion-release.py publish DIRECTORY [--repo OWNER/NAME] [--yes]
      checks DIRECTORY, then creates the GitHub release of the existing tag named by the
      index version with those files (gh release create --verify-tag). Without --yes
      it only prints the command: a release of a public repository is visible to everyone.

Extension packages are released on their own cadence, in the one release `extensions`:
  fusion-release.py extensions-index DIRECTORY [--descriptions FILE] [--published YYYY-MM-DD]
      DIRECTORY holds the signed packages to offer (<id>-<version>.fusion-ext.zip, one per
      extension, OpenWrt version and architecture); writes DIRECTORY/fusion-extensions.json
      with their Chinese and English descriptions (openwrt/extensions/catalog-descriptions.json)
  ssh-keygen -Y sign -f KEY -n mu300-fusion-extensions DIRECTORY/fusion-extensions.json
  fusion-release.py extensions-check DIRECTORY
      the catalog's signature, and every listed package: present, size, digest, its own
      signature and its manifest as the catalog describes it; and the bundle, when
      DIRECTORY has one: the same catalog and signature, and the same packages
  fusion-release.py extensions-bundle DIRECTORY [--out FILE]
      checks DIRECTORY, then writes the extension bundle (DIRECTORY/fusion-extensions-bundle.zip):
      the signed catalog and every package it lists in one file, for offline installation.
      It needs no signature of its own; the catalog's signature covers it
  fusion-release.py extensions-bundle-check FILE
      a bundle on its own: the catalog's signature, every listed package present at its size
      and digest and nothing else, and each package's own signature and manifest
  fusion-release.py extensions-publish DIRECTORY [--repo OWNER/NAME] [--yes]
      checks DIRECTORY, then uploads the new packages to the release `extensions` (created,
      not marked latest, when missing) and replaces the catalog, its signature and the
      bundle (when DIRECTORY has one) there. A published package is never replaced: a file
      of the same name must be the same size. Without --yes it only prints the commands.

Nothing is overwritten. The device updater reads the same index (installer/backend/fusion_index.py)
and catalog (installer/backend/fusion_extensions.py).
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
from zipfile import BadZipFile, LargeZipFile, ZipFile

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / 'installer/backend'
SIGNATURE = runpy.run_path(str(BACKEND / 'fusion_signature.py'))
INDEX = runpy.run_path(str(BACKEND / 'fusion_index.py'))
EXTENSIONS = runpy.run_path(str(BACKEND / 'fusion_extensions.py'))
EXTENSION = runpy.run_path(str(BACKEND / 'extension.py'))
CATALOG = runpy.run_path(str(BACKEND / 'fusion_components.py'))['CATALOG']
SIGNERS_FILE = BACKEND / SIGNATURE['SIGNERS_FILE']
DESCRIPTIONS = ROOT / 'openwrt/extensions/catalog-descriptions.json'
REPOSITORY = 'Snrat/mu300-linux-next'
# the computers' bundles of a release and the suffix of their names (tools/fusion-bundle.py EDITIONS)
COMPUTERS = {'windows': 'windows-x64', 'macos': 'macos-arm64', 'linux': 'linux-x64'}
DEVICE_SUFFIX = '-device-update.zip'
# what every bundle of a release holds the same (the firmware and the device updater)
FIRMWARE = ('version', 'source_commit', 'components', 'payloads', 'updater')


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def signed_catalog(bundle, signers):
    """(catalog dict, signer) of a signed bundle; an unsigned or wrongly signed bundle is refused."""
    with ZipFile(bundle) as archive:
        names = set(archive.namelist())
        if SIGNATURE['SIGNATURE_MEMBER'] not in names:
            raise ValueError(f'{Path(bundle).name} is not signed; sign the bundle before writing its index')
        catalog = archive.read(CATALOG)
        armored = archive.read(SIGNATURE['SIGNATURE_MEMBER']).decode('ascii')
    signer = SIGNATURE['verify'](catalog, armored, signers)
    return json.loads(catalog), signer


def read_note(path):
    text = Path(path).read_text(encoding='utf-8').strip()
    if not text:
        raise ValueError(f'{path} is empty')
    return text


def write_index(bundle, notes, published, directory, signers=None):
    bundle, directory = Path(bundle), Path(directory)
    signers = signers if signers is not None else SIGNERS_FILE.read_text(encoding='utf-8')
    catalog, _ = signed_catalog(bundle, signers)
    if catalog.get('installer_set') != 'device' or not bundle.name.endswith(DEVICE_SUFFIX):
        raise ValueError(f'{bundle.name} is not the device update bundle (MU300-<version>{DEVICE_SUFFIX}); the index '
                         'names it because a device downloads that bundle whole, with no program for a computer')
    target = directory / INDEX['INDEX_FILE']
    if target.exists() or target.with_name(INDEX['SIGNATURE_FILE']).exists():
        raise ValueError(f'{target} or its signature already exists; use an empty directory')
    data = INDEX['build'](catalog, bundle.name, bundle.stat().st_size, digest(bundle), notes, published)
    directory.mkdir(parents=True, exist_ok=True)
    with target.open('xb') as stream:
        stream.write(data)
    return target


def check(directory, signers=None, now=None):
    """The checked index and its signer; every file of the release must agree."""
    directory = Path(directory)
    signers = signers if signers is not None else SIGNERS_FILE.read_text(encoding='utf-8')
    data = (directory / INDEX['INDEX_FILE']).read_bytes()
    sig = directory / INDEX['SIGNATURE_FILE']
    armored = sig.read_text(encoding='ascii') if sig.exists() else None
    index, signer = INDEX['load'](data, armored, signers, SIGNATURE['verify'], now=now)
    bundle = directory / index['bundle']['name']
    if not bundle.is_file():
        raise ValueError(f'The bundle the index names is missing: {bundle.name}')
    if bundle.stat().st_size != index['bundle']['bytes'] or digest(bundle) != index['bundle']['sha256']:
        raise ValueError(f'{bundle.name} differs from the size or SHA-256 in the index')
    checksum = bundle.with_name(bundle.name + '.sha256')
    if checksum.read_text(encoding='ascii').split() != [index['bundle']['sha256'], bundle.name]:
        raise ValueError(f'{checksum.name} does not match the bundle')
    catalog, bundle_signer = signed_catalog(bundle, signers)
    if catalog['version'] != index['version'] or catalog['source_commit'] != index['source_commit']:
        raise ValueError('The index and the bundle are from different releases')
    if {p: m['image_version'] for p, m in index['models'].items()} != {
            p: v['image_version'] for p, v in catalog['payloads'].items()}:
        raise ValueError('The index lists other model images than the bundle')
    if catalog.get('installer_set') != 'device' or not bundle.name.endswith(DEVICE_SUFFIX):
        raise ValueError(f'The index names {bundle.name}, not the device update bundle')
    for path in computer_bundles(directory, bundle.name).values():
        other, _ = signed_catalog(path, signers)
        listed = path.with_name(path.name + '.sha256')
        if not listed.is_file() or listed.read_text(encoding='ascii').split() != [digest(path), path.name]:
            raise ValueError(f'{listed.name} does not match the bundle')
        system = next(s for s, suffix in COMPUTERS.items() if path.name.endswith('-' + suffix + '.zip'))
        if other.get('installer_set') != system or not other.get('host'):
            raise ValueError(f'{path.name} is not the bundle for {system}')
        if any(other.get(key) != catalog.get(key) for key in FIRMWARE):
            raise ValueError(f'{path.name} holds other firmware than {bundle.name}')
    extensions = directory / EXTENSIONS['BUNDLE_FILE']
    if not extensions.is_file():
        raise ValueError(f'{extensions.name} is missing: a release carries a copy of the extension bundle')
    extension_catalog, _ = check_extensions_bundle(extensions, signers, now=now)
    release_packages(directory, extension_catalog)
    return index, signer, bundle_signer


def release_packages(directory, catalog):
    """The extension packages next to the release's extension bundle: each package the bundle's CATALOG lists,
    at its size and digest, and no other. The bundle check verified those bytes (signature and manifest)."""
    listed = {entry['file']: entry for entry in catalog['extensions']}
    extra = [p.name for p in packages_in(directory) if p.name not in listed]
    if extra:
        raise ValueError(f'Packages {EXTENSIONS["BUNDLE_FILE"]} does not hold: ' + ', '.join(extra))
    missing = [name for name in listed if not (Path(directory) / name).is_file()]
    if missing:
        raise ValueError('A release carries each package of its extension bundle; missing: ' + ', '.join(missing))
    for name, entry in listed.items():
        path = Path(directory) / name
        if path.stat().st_size != entry['bytes'] or digest(path) != entry['sha256']:
            raise ValueError(f'{name} differs from the package in {EXTENSIONS["BUNDLE_FILE"]}')
    return [Path(directory) / name for name in listed]


def computer_bundles(directory, device_name):
    """{system: path} of the computers' bundles next to the device bundle DEVICE_NAME; each must be there."""
    stem = device_name[:-len(DEVICE_SUFFIX)]
    paths = {system: Path(directory) / f'{stem}-{suffix}.zip' for system, suffix in COMPUTERS.items()}
    missing = [p.name for p in paths.values() if not p.is_file()]
    if missing:
        raise ValueError('The bundles for the computers are missing: ' + ', '.join(missing))
    return paths


def release_command(directory, index, repo):
    directory = Path(directory)
    name = index['bundle']['name']
    files = [directory / name, directory / (name + '.sha256'), directory / INDEX['INDEX_FILE'],
             directory / INDEX['SIGNATURE_FILE']]
    for path in computer_bundles(directory, name).values():
        files += [path, path.with_name(path.name + '.sha256')]
    files.append(directory / EXTENSIONS['BUNDLE_FILE'])
    files += packages_in(directory)  # check(): the packages of that bundle, no others
    notes = index['notes']['zh'] + '\n\n---\n\n' + index['notes']['en'] + '\n'
    # A pre-release (fusion-1.2.0-beta) is marked so and never becomes the latest release: releases/latest, where
    # devices look for updates by default, stays on the last full release.
    prerelease = INDEX['version_key'](index['version'])[1] == 0
    return (['gh', 'release', 'create', index['version'], '--repo', repo, '--verify-tag']
            + (['--prerelease', '--latest=false'] if prerelease else ['--latest'])
            + ['--title', 'MU300 Fusion ' + index['version'].removeprefix('fusion-'), '--notes', notes]
            + [str(path) for path in files])


# --- extension packages ---------------------------------------------------------------------------

def signed_extension(path, signers):
    """(Extension, signer) of a package; only a package signed by an allowed key is published."""
    ext = EXTENSION['load_extension'](path)
    return ext, EXTENSION['check_origin'](ext, signers, SIGNATURE['verify'])


def extension_entry(path, ext, descriptions):
    if ext.id not in descriptions:
        raise ValueError(f'No Chinese and English description of {ext.id} in {DESCRIPTIONS.name}')
    return {'id': ext.id, 'name': ext.name, 'group': ext.group, 'version': ext.version, 'openwrt': ext.openwrt,
            'arch': ext.arch, 'platforms': list(ext.platforms), 'file': Path(path).name,
            'bytes': Path(path).stat().st_size, 'sha256': digest(path), 'manifest_sha256': ext.manifest_sha256,
            'payload_bytes': ext.payload_bytes,
            'description': {'zh': descriptions[ext.id]['zh'], 'en': descriptions[ext.id]['en']},
            'sources': [{'name': s['name'], 'url': s['url'], 'license': s['license']} for s in ext.sources]}


def packages_in(directory):
    return sorted(Path(directory).glob('*' + EXTENSIONS['SUFFIX']))


def write_extensions_index(directory, published, descriptions=None, signers=None):
    directory = Path(directory)
    signers = signers if signers is not None else SIGNERS_FILE.read_text(encoding='utf-8')
    descriptions = json.loads((descriptions or DESCRIPTIONS).read_text(encoding='utf-8'))
    target = directory / EXTENSIONS['CATALOG_FILE']
    if target.exists() or target.with_name(EXTENSIONS['SIGNATURE_FILE']).exists():
        raise ValueError(f'{target} or its signature already exists; remove both to write a new catalog')
    entries = []
    for path in packages_in(directory):
        ext, _ = signed_extension(path, signers)
        if path.name != EXTENSIONS['file_name'](ext.id, ext.version):
            raise ValueError(f'{path.name} must be named {EXTENSIONS["file_name"](ext.id, ext.version)}')
        entries.append(extension_entry(path, ext, descriptions))
    if not entries:
        raise ValueError(f'No signed extension packages in {directory}')
    data = EXTENSIONS['build'](entries, published)
    with target.open('xb') as stream:
        stream.write(data)
    return target


def check_package(path, entry, signers):
    """A package as its catalog entry describes it: size, digest, its own signature and its manifest."""
    if path.stat().st_size != entry['bytes'] or digest(path) != entry['sha256']:
        raise ValueError(f'{entry["file"]} differs from the size or SHA-256 in the catalog')
    ext, _ = signed_extension(path, signers)
    described = extension_entry(path, ext, {ext.id: entry['description']})
    if described != entry:
        fields = sorted(k for k in entry if described.get(k) != entry[k])
        raise ValueError(f'The catalog describes {entry["file"]} otherwise than its manifest: ' + ', '.join(fields))


def check_extensions(directory, signers=None, now=None):
    """The checked catalog and its signer; every listed package must agree with it, and a bundle in
    DIRECTORY must hold this catalog, its signature and the same packages."""
    directory = Path(directory)
    signers = signers if signers is not None else SIGNERS_FILE.read_text(encoding='utf-8')
    data = (directory / EXTENSIONS['CATALOG_FILE']).read_bytes()
    sig = directory / EXTENSIONS['SIGNATURE_FILE']
    armored = sig.read_text(encoding='ascii') if sig.exists() else None
    catalog, signer = EXTENSIONS['load'](data, armored, signers, SIGNATURE['verify'], now=now)
    listed = {e['file'] for e in catalog['extensions']}
    extra = [p.name for p in packages_in(directory) if p.name not in listed]
    if extra:
        raise ValueError('Packages the catalog does not list: ' + ', '.join(extra))
    for entry in catalog['extensions']:
        path = directory / entry['file']
        if not path.is_file():
            raise ValueError(f'The package the catalog names is missing: {entry["file"]}')
        check_package(path, entry, signers)
    bundle = directory / EXTENSIONS['BUNDLE_FILE']
    if bundle.exists():
        # read_bundle checks every member against its catalog: the same catalog bytes and signature here
        # make it this release's packages, already checked above
        EXTENSIONS['read_bundle'](bundle, signers, SIGNATURE['verify'], now=now)
        with ZipFile(bundle) as archive:
            same = (archive.read(EXTENSIONS['CATALOG_FILE']) == data
                    and archive.read(EXTENSIONS['SIGNATURE_FILE']).decode('ascii', 'replace') == armored)
        if not same:
            raise ValueError(f'{bundle.name} holds another catalog than {directory}; write it again: '
                             'fusion-release.py extensions-bundle (after removing the old one)')
    return catalog, signer


def write_extensions_bundle(directory, out=None, signers=None, now=None):
    """The bundle of a checked release directory: its signed catalog and every package the catalog lists."""
    directory = Path(directory)
    signers = signers if signers is not None else SIGNERS_FILE.read_text(encoding='utf-8')
    target = Path(out) if out else directory / EXTENSIONS['BUNDLE_FILE']
    if target.exists():
        raise ValueError(f'{target} already exists; remove it to write a new bundle')
    catalog, _ = check_extensions(directory, signers, now=now)
    data = (directory / EXTENSIONS['CATALOG_FILE']).read_bytes()
    armored = (directory / EXTENSIONS['SIGNATURE_FILE']).read_text(encoding='ascii')
    try:
        EXTENSIONS['write_bundle'](target, data, armored, {e['file']: directory / e['file'] for e in catalog['extensions']})
        check_extensions_bundle(target, signers, now=now)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return target


def check_extensions_bundle(path, signers=None, now=None):
    """(catalog, signer) of a bundle on its own: its catalog's signature, every listed package at its size and
    digest and nothing else, and each package's own signature and manifest as the catalog describes it."""
    signers = signers if signers is not None else SIGNERS_FILE.read_text(encoding='utf-8')
    catalog, signer = EXTENSIONS['read_bundle'](path, signers, SIGNATURE['verify'], now=now)
    with tempfile.TemporaryDirectory(prefix='fusion-bundle-') as temp, ZipFile(path) as archive:
        for entry in catalog['extensions']:
            target = Path(temp) / entry['file']
            with archive.open(entry['file']) as source, target.open('wb') as stream:
                shutil.copyfileobj(source, stream, 1 << 20)
            check_package(target, entry, signers)
            target.unlink()
    return catalog, signer


def published_assets(repo):
    """{name: size} of the release `extensions`, or None when it does not exist yet."""
    result = subprocess.run(['gh', 'release', 'view', EXTENSIONS['TAG'], '--repo', repo, '--json', 'assets'],
                            capture_output=True, text=True)
    if result.returncode != 0:
        if 'not found' in (result.stderr + result.stdout).lower():
            return None
        raise ValueError('gh release view failed: ' + (result.stderr or result.stdout).strip())
    return {a['name']: a['size'] for a in json.loads(result.stdout)['assets']}


def extensions_commands(directory, catalog, repo, assets):
    """The gh commands that publish a checked directory, given the release's current assets."""
    directory = Path(directory)
    index = [str(directory / EXTENSIONS['CATALOG_FILE']), str(directory / EXTENSIONS['SIGNATURE_FILE'])]
    if (directory / EXTENSIONS['BUNDLE_FILE']).exists():
        # replaced with the catalog it holds (check_extensions made sure it is this one)
        index.append(str(directory / EXTENSIONS['BUNDLE_FILE']))
    packages = []
    for entry in catalog['extensions']:
        if assets is not None and entry['file'] in assets:
            if assets[entry['file']] != entry['bytes']:
                raise ValueError(f'{entry["file"]} is already published with another size; a published package '
                                 'never changes: give the new build a new version')
            continue
        packages.append(str(directory / entry['file']))
    tag = EXTENSIONS['TAG']
    if assets is None:
        notes = ('Extension packages for MU300 Fusion, installed from the device page System -> Extensions. '
                 'The newest list is fusion-extensions.json; fusion-extensions-bundle.zip holds the list and every '
                 'package in one file, to upload on that page without internet access.\n\n'
                 '设备网页“系统 → 扩展包”安装的扩展包。最新的列表见 fusion-extensions.json；'
                 'fusion-extensions-bundle.zip 把列表和全部扩展包合成一个文件，设备不联网时在同一页面上传安装。\n')
        return [['gh', 'release', 'create', tag, '--repo', repo, '--latest=false', '--title',
                 'MU300 Fusion extensions', '--notes', notes] + packages + index]
    commands = [['gh', 'release', 'upload', tag, '--repo', repo] + packages] if packages else []
    return commands + [['gh', 'release', 'upload', tag, '--repo', repo, '--clobber'] + index]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    actions = parser.add_subparsers(dest='action', required=True)
    one = actions.add_parser('index', help='write the index of a signed bundle')
    one.add_argument('bundle', type=Path)
    one.add_argument('--notes-zh', type=Path, required=True)
    one.add_argument('--notes-en', type=Path, required=True)
    one.add_argument('--published', default=datetime.now(timezone.utc).strftime('%Y-%m-%d'))
    one.add_argument('--out', type=Path, required=True)
    two = actions.add_parser('check', help='check a release directory')
    two.add_argument('directory', type=Path)
    three = actions.add_parser('publish', help='create the GitHub release of a checked directory')
    three.add_argument('directory', type=Path)
    three.add_argument('--repo', default=REPOSITORY)
    three.add_argument('--yes', action='store_true', help='really create the public release')
    four = actions.add_parser('extensions-index', help='write the catalog of the signed packages in a directory')
    four.add_argument('directory', type=Path)
    four.add_argument('--descriptions', type=Path, default=DESCRIPTIONS)
    four.add_argument('--published', default=datetime.now(timezone.utc).strftime('%Y-%m-%d'))
    five = actions.add_parser('extensions-check', help='check an extension release directory')
    five.add_argument('directory', type=Path)
    six = actions.add_parser('extensions-publish', help='upload a checked extension directory')
    six.add_argument('directory', type=Path)
    six.add_argument('--repo', default=REPOSITORY)
    six.add_argument('--yes', action='store_true', help='really change the public release')
    seven = actions.add_parser('extensions-bundle', help='write the bundle of a checked extension directory')
    seven.add_argument('directory', type=Path)
    seven.add_argument('--out', type=Path)
    eight = actions.add_parser('extensions-bundle-check', help='check an extension bundle on its own')
    eight.add_argument('bundle', type=Path)
    args = parser.parse_args(argv)
    listing = lambda catalog: ', '.join(f'{e["id"]} {e["version"]} (OpenWrt {e["openwrt"]})' for e in catalog['extensions'])
    try:
        if args.action == 'extensions-index':
            print(write_extensions_index(args.directory, args.published, args.descriptions))
            return 0
        if args.action == 'extensions-bundle':
            print(write_extensions_bundle(args.directory, args.out))
            return 0
        if args.action == 'extensions-bundle-check':
            catalog, signer = check_extensions_bundle(args.bundle)
            print(f'{args.bundle.name}: extensions {catalog["published"]}, catalog signed by {signer}; ' + listing(catalog))
            return 0
        if args.action in ('extensions-check', 'extensions-publish'):
            catalog, signer = check_extensions(args.directory)
            bundle = args.directory / EXTENSIONS['BUNDLE_FILE']
            print(f'extensions {catalog["published"]}: catalog signed by {signer}; ' + listing(catalog)
                  + (f'; {bundle.name} holds them' if bundle.exists() else ''))
            if args.action == 'extensions-publish':
                commands = extensions_commands(args.directory, catalog, args.repo, published_assets(args.repo))
                if not args.yes:
                    print('Would run (add --yes to publish):')
                    for command in commands:
                        print('  ' + ' '.join(c if len(c) < 100 else '<notes>' for c in command))
                    return 0
                for command in commands:
                    subprocess.run(command, check=True)
            return 0
        if args.action == 'index':
            notes = {'zh': read_note(args.notes_zh), 'en': read_note(args.notes_en)}
            print(write_index(args.bundle, notes, args.published, args.out))
            return 0
        index, signer, bundle_signer = check(args.directory)
        print(f'{index["version"]}: index signed by {signer}, bundles signed by {bundle_signer}, '
              f'{index["bundle"]["name"]} {index["bundle"]["bytes"]} bytes; the bundles for '
              + ', '.join(COMPUTERS) + f' and {EXTENSIONS["BUNDLE_FILE"]} agree')
        if args.action == 'publish':
            command = release_command(args.directory, index, args.repo)
            if not args.yes:
                print('Would run (add --yes to publish):\n  ' + ' '.join(command[:9]) + ' ...')
                return 0
            subprocess.run(command, check=True)
    except (OSError, ValueError, KeyError, BadZipFile, LargeZipFile, subprocess.CalledProcessError,
            EXTENSION['ExtensionError']) as error:
        parser.exit(1, f'Fusion release: {error}\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
