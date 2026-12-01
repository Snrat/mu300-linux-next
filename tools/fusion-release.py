#!/usr/bin/env python3
"""Write, check and publish the signed release index of a Fusion universal bundle, and the
signed catalog of the extension packages.

  fusion-release.py index BUNDLE --notes-zh FILE --notes-en FILE [--published YYYY-MM-DD] --out DIRECTORY
      checks the bundle's signature, then writes DIRECTORY/fusion-index.json (the bytes to sign)
  ssh-keygen -Y sign -f KEY -n mu300-fusion-index DIRECTORY/fusion-index.json
      run by the key holder, as for the bundle (docs/FUSION-SIGNING.zh-CN.md)
  fusion-release.py check DIRECTORY
      DIRECTORY holds the bundle, its .sha256, fusion-index.json and fusion-index.json.sig:
      both signatures, the bundle's size and digest and the versions must agree
  fusion-release.py publish DIRECTORY [--repo OWNER/NAME] [--yes]
      checks DIRECTORY, then creates the GitHub release of the existing tag named by the
      index version with those four files (gh release create --verify-tag). Without --yes
      it only prints the command: a release of a public repository is visible to everyone.

Extension packages are released on their own cadence, in the one release `extensions`:
  fusion-release.py extensions-index DIRECTORY [--descriptions FILE] [--published YYYY-MM-DD]
      DIRECTORY holds the signed packages to offer (<id>-<version>.fusion-ext.zip, one per
      extension, OpenWrt version and architecture); writes DIRECTORY/fusion-extensions.json
      with their Chinese and English descriptions (openwrt/extensions/catalog-descriptions.json)
  ssh-keygen -Y sign -f KEY -n mu300-fusion-extensions DIRECTORY/fusion-extensions.json
  fusion-release.py extensions-check DIRECTORY
      the catalog's signature, and every listed package: present, size, digest, its own
      signature and its manifest as the catalog describes it
  fusion-release.py extensions-publish DIRECTORY [--repo OWNER/NAME] [--yes]
      checks DIRECTORY, then uploads the new packages to the release `extensions` (created,
      not marked latest, when missing) and replaces the catalog and its signature there. A
      published package is never replaced: a file of the same name must be the same size.
      Without --yes it only prints the commands.

Nothing is overwritten. The device updater reads the same index (installer/backend/fusion_index.py)
and catalog (installer/backend/fusion_extensions.py).
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import sys
from zipfile import ZipFile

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
    return index, signer, bundle_signer


def release_command(directory, index, repo):
    directory = Path(directory)
    name = index['bundle']['name']
    files = [directory / name, directory / (name + '.sha256'), directory / INDEX['INDEX_FILE'],
             directory / INDEX['SIGNATURE_FILE']]
    notes = index['notes']['zh'] + '\n\n---\n\n' + index['notes']['en'] + '\n'
    return (['gh', 'release', 'create', index['version'], '--repo', repo, '--verify-tag', '--latest',
             '--title', 'MU300 Fusion ' + index['version'].removeprefix('fusion-'), '--notes', notes]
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


def check_extensions(directory, signers=None, now=None):
    """The checked catalog and its signer; every listed package must agree with it."""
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
        if path.stat().st_size != entry['bytes'] or digest(path) != entry['sha256']:
            raise ValueError(f'{entry["file"]} differs from the size or SHA-256 in the catalog')
        ext, _ = signed_extension(path, signers)
        described = extension_entry(path, ext, {ext.id: entry['description']})
        if described != entry:
            fields = sorted(k for k in entry if described.get(k) != entry[k])
            raise ValueError(f'The catalog describes {entry["file"]} otherwise than its manifest: ' + ', '.join(fields))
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
                 'The newest list is fusion-extensions.json.\n\n'
                 '设备网页“系统 → 扩展包”安装的扩展包。最新的列表见 fusion-extensions.json。\n')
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
    args = parser.parse_args(argv)
    try:
        if args.action == 'extensions-index':
            print(write_extensions_index(args.directory, args.published, args.descriptions))
            return 0
        if args.action in ('extensions-check', 'extensions-publish'):
            catalog, signer = check_extensions(args.directory)
            print(f'extensions {catalog["published"]}: catalog signed by {signer}; ' + ', '.join(
                f'{e["id"]} {e["version"]} (OpenWrt {e["openwrt"]})' for e in catalog['extensions']))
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
        print(f'{index["version"]}: index signed by {signer}, bundle signed by {bundle_signer}, '
              f'{index["bundle"]["name"]} {index["bundle"]["bytes"]} bytes')
        if args.action == 'publish':
            command = release_command(args.directory, index, args.repo)
            if not args.yes:
                print('Would run (add --yes to publish):\n  ' + ' '.join(command[:9]) + ' ...')
                return 0
            subprocess.run(command, check=True)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError, EXTENSION['ExtensionError']) as error:
        parser.exit(1, f'Fusion release: {error}\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
