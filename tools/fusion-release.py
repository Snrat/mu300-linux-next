#!/usr/bin/env python3
"""Write, check and publish the signed release index of a Fusion universal bundle.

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

Nothing is overwritten. The device updater reads the same index (installer/backend/fusion_index.py).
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
CATALOG = runpy.run_path(str(BACKEND / 'fusion_components.py'))['CATALOG']
SIGNERS_FILE = BACKEND / SIGNATURE['SIGNERS_FILE']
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
    args = parser.parse_args(argv)
    try:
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
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'Fusion release: {error}\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
