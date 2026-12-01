#!/usr/bin/env python3
"""Sign a built Fusion bundle where the release key lives (for example on Windows).

  fusion-sign.py extract BUNDLE --out DIRECTORY
      writes DIRECTORY/fusion-bundle.json, the exact catalog bytes to sign
  ssh-keygen -Y sign -f KEY -n mu300-fusion-bundle DIRECTORY/fusion-bundle.json
      run by the key holder (prompts for the key's passphrase itself)
  fusion-sign.py attach BUNDLE DIRECTORY/fusion-bundle.json.sig OUTPUT
      checks the signature against the catalog and the allowed signers (the
      repository's installer/backend/fusion-signers and the list the bundle ships),
      then writes OUTPUT (the bundle plus fusion-bundle.json.sig) and OUTPUT.sha256

An extension package (*.fusion-ext.zip) the same way, its manifest for the namespace
mu300-fusion-extension:
  fusion-sign.py extension-extract PACKAGE --out DIRECTORY      writes DIRECTORY/extension.json
  ssh-keygen -Y sign -f KEY -n mu300-fusion-extension DIRECTORY/extension.json
  fusion-sign.py extension-attach PACKAGE DIRECTORY/extension.json.sig OUTPUT
      checks the package and the signature (the repository's fusion-signers), then writes
      OUTPUT, the package plus extension.json.sig

Nothing is overwritten: OUTPUT and its checksum must not exist, and a bundle or package that
is already signed is refused. docs/FUSION-SIGNING.zh-CN.md describes the whole flow.
"""
import argparse
import hashlib
import os
from pathlib import Path
import runpy
import shutil
import sys
import tempfile
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
SIGNATURE = runpy.run_path(str(ROOT / 'installer/backend/fusion_signature.py'))
EXTENSION = runpy.run_path(str(ROOT / 'installer/backend/extension.py'))
CATALOG = runpy.run_path(str(ROOT / 'installer/backend/fusion_components.py'))['CATALOG']
SIGNERS_FILE = ROOT / 'installer/backend' / SIGNATURE['SIGNERS_FILE']


def extract(bundle, directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / CATALOG
    if target.exists() or target.with_name(target.name + '.sig').exists():
        raise ValueError(f'{target} or its signature already exists; use an empty directory')
    with ZipFile(bundle) as archive:
        if SIGNATURE['SIGNATURE_MEMBER'] in archive.namelist():
            raise ValueError('This bundle is already signed')
        target.write_bytes(archive.read(CATALOG))
    return target


def attach(bundle, signature, output):
    bundle, output = Path(bundle), Path(output).absolute()
    checksum = output.with_name(output.name + '.sha256')
    if output.exists() or output.is_symlink() or checksum.exists() or checksum.is_symlink():
        raise ValueError('An existing release will not be overwritten')
    armored = Path(signature).read_text(encoding='ascii')
    with ZipFile(bundle) as archive:
        names = archive.namelist()
        if SIGNATURE['SIGNATURE_MEMBER'] in names:
            raise ValueError('This bundle is already signed')
        catalog = archive.read(CATALOG)
        shipped = archive.read(SIGNATURE['SIGNERS_FILE']).decode('utf-8')
    signer = SIGNATURE['verify'](catalog, armored, SIGNERS_FILE.read_text(encoding='utf-8'))
    try:
        SIGNATURE['verify'](catalog, armored, shipped)
    except ValueError as error:
        raise ValueError('The bundle was built before this key was listed in installer/backend/fusion-signers, '
                         'so its own installer would refuse the signature; rebuild it: ' + str(error)) from None
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.fusion-sign-', dir=output.parent) as temp:
        pending = Path(temp) / output.name
        with ZipFile(bundle) as source, ZipFile(pending, 'x') as target:
            for member in source.infolist():
                copy = ZipInfo(member.filename, member.date_time)
                copy.create_system, copy.external_attr = member.create_system, member.external_attr
                copy.compress_type = member.compress_type
                with source.open(member) as reader, target.open(copy, 'w') as writer:
                    shutil.copyfileobj(reader, writer, 1 << 20)
            member = ZipInfo(SIGNATURE['SIGNATURE_MEMBER'])
            member.create_system, member.external_attr = 3, 0o100644 << 16
            target.writestr(member, armored.encode('ascii'), compress_type=ZIP_DEFLATED)
        with ZipFile(pending) as check:
            if check.testzip() is not None or check.read(CATALOG) != catalog:
                raise ValueError('The signed copy does not match the bundle')
            SIGNATURE['verify'](check.read(CATALOG), check.read(SIGNATURE['SIGNATURE_MEMBER']).decode('ascii'), shipped)
        with pending.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        # Hard-link from the same directory so a concurrent release cannot be overwritten.
        os.link(pending, output)
        try:
            with checksum.open('x', encoding='ascii') as stream:
                stream.write(f'{digest}  {output.name}\n')
        except OSError:
            output.unlink()
            raise
    return output, signer


def extension_extract(package, directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / EXTENSION['MANIFEST']
    if target.exists() or target.with_name(EXTENSION['SIGNATURE']).exists():
        raise ValueError(f'{target} or its signature already exists; use an empty directory')
    ext = EXTENSION['load_extension'](package)
    if ext.signature is not None:
        raise ValueError('This extension package is already signed')
    with ZipFile(package) as archive:
        target.write_bytes(archive.read(EXTENSION['MANIFEST']))
    return target


def extension_attach(package, signature, output):
    package, output = Path(package), Path(output).absolute()
    if output.exists() or output.is_symlink():
        raise ValueError('An existing package will not be overwritten')
    ext = EXTENSION['load_extension'](package)
    if ext.signature is not None:
        raise ValueError('This extension package is already signed')
    armored = Path(signature).read_text(encoding='ascii')
    signers = SIGNERS_FILE.read_text(encoding='utf-8')
    with ZipFile(package) as archive:
        manifest = archive.read(EXTENSION['MANIFEST'])
    signer = SIGNATURE['verify'](manifest, armored, signers, EXTENSION['NAMESPACE'])
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.fusion-sign-', dir=output.parent) as temp:
        pending = Path(temp) / output.name
        with ZipFile(package) as source, ZipFile(pending, 'x') as target:
            members = source.infolist()
            # the signature right after the manifest; every member keeps its bytes and compression
            for member in members:
                copy = ZipInfo(member.filename, member.date_time)
                copy.create_system, copy.external_attr = member.create_system, member.external_attr
                copy.compress_type = member.compress_type
                with source.open(member) as reader, target.open(copy, 'w') as writer:
                    shutil.copyfileobj(reader, writer, 1 << 20)
                if member.filename == EXTENSION['MANIFEST']:
                    added = ZipInfo(EXTENSION['SIGNATURE'], member.date_time)
                    added.create_system, added.external_attr = 3, 0o100644 << 16
                    target.writestr(added, armored.encode('ascii'), compress_type=ZIP_DEFLATED)
        signed = EXTENSION['load_extension'](pending)
        if signed.manifest_sha256 != ext.manifest_sha256 or signed.packages != ext.packages:
            raise ValueError('The signed copy does not match the package')
        if EXTENSION['check_origin'](signed, signers, SIGNATURE['verify']) != signer:
            raise ValueError('The signed copy does not verify')
        os.link(pending, output)
    return output, signer


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    actions = parser.add_subparsers(dest='action', required=True)
    one = actions.add_parser('extract', help='write the catalog to sign')
    one.add_argument('bundle', type=Path)
    one.add_argument('--out', type=Path, required=True)
    two = actions.add_parser('attach', help='add a checked signature as a new release')
    two.add_argument('bundle', type=Path)
    two.add_argument('signature', type=Path)
    two.add_argument('output', type=Path)
    three = actions.add_parser('extension-extract', help="write an extension package's manifest to sign")
    three.add_argument('package', type=Path)
    three.add_argument('--out', type=Path, required=True)
    four = actions.add_parser('extension-attach', help='add a checked signature to an extension package')
    four.add_argument('package', type=Path)
    four.add_argument('signature', type=Path)
    four.add_argument('output', type=Path)
    args = parser.parse_args(argv)
    try:
        if args.action == 'extract':
            print(extract(args.bundle, args.out))
        elif args.action == 'attach':
            output, signer = attach(args.bundle, args.signature, args.output)
            print(f'Signed by {signer}: {output}')
        elif args.action == 'extension-extract':
            print(extension_extract(args.package, args.out))
        else:
            output, signer = extension_attach(args.package, args.signature, args.output)
            print(f'Signed by {signer}: {output}')
    except (OSError, ValueError, KeyError, EXTENSION['ExtensionError']) as error:
        parser.exit(1, f'Fusion signing: {error}\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
