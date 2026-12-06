#!/usr/bin/env python3
"""The host programs of a Fusion bundle (G4): the installer for every computer it supports and a pinned ADB.

A host set is a folder that holds, at the paths the bundle uses:

    Fusion-Installer.exe, fusion-install.exe        Windows x64: graphical (default) and command line
    Fusion-Installer-macos, fusion-install-macos    macOS on Apple silicon (no Intel Macs)
    Fusion-Installer-linux, fusion-install-linux    Linux x86_64
    tools/adb.exe, AdbWinApi.dll, AdbWinUsbApi.dll, ADB-NOTICE.txt
    tools/macos/adb, ADB-NOTICE.txt
    tools/linux/adb, ADB-NOTICE.txt

and host-set.json, which records the installer/engine tree the programs were built from, the platform-tools
pins and the SHA-256 of every file. Each system gets a bundle of its own (tools/fusion-bundle.py), which holds
that system's files under the names SYSTEM_FILES gives (the programs without the system's suffix). The
programs find their bundle in their own folder and ADB under tools/ (installer/engine/internal/adb).

The Windows programs are built here, without cgo, from a clean installer/engine; every program is linked
without its symbol table and DWARF (LDFLAGS). The macOS and Linux
programs need cgo, so .github/workflows/gui-native.yml builds them; `fetch-ci` downloads the artifacts of a
successful run of the same installer/engine tree, and `build` checks their source record and hashes. ADB comes
from the platform-tools archives pinned in installer/platform-tools*.json; nothing is downloaded here.

    fusion-host-set.py fetch-ci --output DIR            the CI programs of this installer/engine tree (gh)
    fusion-host-set.py build --workspace W --ci DIR --platform-tools DIR
                                                        writes W/artifacts/fusion-host/<tree, 7 digits>
    fusion-host-set.py check DIR                        DIR is a complete host set of this checkout
"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
ENGINE = 'installer/engine'
FORMAT = 1
RECORD = 'host-set.json'
PROGRAMS = {
    'windows': ('Fusion-Installer.exe', 'fusion-install.exe'),
    'macos': ('Fusion-Installer-macos', 'fusion-install-macos'),
    'linux': ('Fusion-Installer-linux', 'fusion-install-linux'),
}
# ADB: bundle path -> member of the platform-tools archive
ADB = {
    'windows': {'tools/adb.exe': 'platform-tools/adb.exe', 'tools/AdbWinApi.dll': 'platform-tools/AdbWinApi.dll',
                'tools/AdbWinUsbApi.dll': 'platform-tools/AdbWinUsbApi.dll',
                'tools/ADB-NOTICE.txt': 'platform-tools/NOTICE.txt'},
    'macos': {'tools/macos/adb': 'platform-tools/adb', 'tools/macos/ADB-NOTICE.txt': 'platform-tools/NOTICE.txt'},
    'linux': {'tools/linux/adb': 'platform-tools/adb', 'tools/linux/ADB-NOTICE.txt': 'platform-tools/NOTICE.txt'},
}
PINS = {'windows': 'installer/platform-tools.json', 'macos': 'installer/platform-tools-macos.json',
        'linux': 'installer/platform-tools-linux.json'}
# the platforms gui-native.yml builds, by artifact name
CI = {'macos': 'fusion-installer-macos', 'linux': 'fusion-installer-linux'}
WORKFLOW = 'gui-native.yml'
# every release program is built without the symbol table and DWARF (the user's choice, 2026-12-06); a panic still
# names its functions. gui-native.yml uses the same flags and records them in source.json.
LDFLAGS = '-s -w'
EXECUTABLE = {name for platform in ('macos', 'linux') for name in PROGRAMS[platform]} | {'tools/macos/adb', 'tools/linux/adb'}
# what each system's bundle holds: bundle path -> host set file
SYSTEM_FILES = {
    'windows': {name: name for name in (*PROGRAMS['windows'], *ADB['windows'])},
    'macos': {'Fusion-Installer': 'Fusion-Installer-macos', 'fusion-install': 'fusion-install-macos',
              **{name: name for name in ADB['macos']}},
    'linux': {'Fusion-Installer': 'Fusion-Installer-linux', 'fusion-install': 'fusion-install-linux',
              **{name: name for name in ADB['linux']}},
}
SHA = re.compile(r'[0-9a-f]{64}')
COMMIT = re.compile(r'[0-9a-f]{40}')


def files():
    """Every file of a host set, in order."""
    return [name for platform in PROGRAMS for name in PROGRAMS[platform]] + [
        name for platform in ADB for name in ADB[platform]]


def host_names():
    """Every name a host program has in a host set or a bundle: a model release carries none of them."""
    return set(files()) | {name for system in SYSTEM_FILES.values() for name in system}


def digest(path):
    h = hashlib.sha256()
    with open(path, 'rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def pins(root=ROOT):
    """{platform: {version, url, sha256}} from installer/platform-tools*.json."""
    out = {}
    for platform, name in PINS.items():
        pin = json.loads((Path(root) / name).read_text(encoding='utf-8'))
        if (set(pin) != {'version', 'url', 'sha256'} or not all(isinstance(v, str) for v in pin.values())
                or not SHA.fullmatch(pin['sha256']) or not pin['url'].startswith('https://dl.google.com/')):
            raise ValueError(f'{name} is not a platform-tools pin')
        out[platform] = pin
    return out


def git(*args, root=ROOT):
    return subprocess.check_output(['git', '-C', str(root), *args], text=True).strip()


def engine_identity(root=ROOT):
    """(installer/engine tree, commit) of a clean checkout: the programs and pins must be committed."""
    tracked = [ENGINE, *PINS.values()]
    if git('status', '--porcelain', '--', *tracked, root=root):
        raise ValueError('Commit installer/engine and the platform-tools pins before building the host programs')
    return git('rev-parse', 'HEAD:' + ENGINE, root=root), git('rev-parse', 'HEAD', root=root)


def check(directory, tree, expected_pins):
    """The record of a complete host set built from installer/engine TREE with the platform-tools pins
    EXPECTED_PINS; refuses a missing, changed or unrecorded file."""
    directory = Path(directory)
    path = directory / RECORD
    if not path.is_file():
        raise ValueError(f'No host set in {directory} ({RECORD} is missing); build it with tools/fusion-host-set.py')
    record = json.loads(path.read_text(encoding='utf-8'))
    if record.get('format') != FORMAT or not isinstance(record.get('files'), dict):
        raise ValueError(f'{path} is not a host set record of format {FORMAT}')
    if record.get('engine_tree') != tree:
        raise ValueError(f'The host set in {directory} was built from installer/engine {record.get("engine_tree")}, '
                         f'not {tree}; build it again')
    if record.get('platform_tools') != expected_pins:
        raise ValueError(f'The host set in {directory} has other platform-tools than installer/platform-tools*.json')
    listed = record['files']
    if sorted(listed) != sorted(files()):
        raise ValueError(f'The host set in {directory} does not list exactly the host programs and ADB')
    present = {p.relative_to(directory).as_posix() for p in directory.rglob('*') if p.is_file() or p.is_symlink()}
    if present != set(listed) | {RECORD}:
        raise ValueError(f'Files the host set does not record, or that are missing: '
                         f'{", ".join(sorted(present ^ (set(listed) | {RECORD})))}')
    for name, wanted in listed.items():
        target = directory / PurePosixPath(name)
        if target.is_symlink() or not target.is_file() or digest(target) != wanted:
            raise ValueError(f'{name} in the host set differs from its record')
    return record


def ci_programs(directory, tree):
    """{platform: {name: path}} of the CI artifacts in DIRECTORY (one folder per artifact, as gh run download
    writes them), each built from installer/engine TREE, with its SHA256SUMS."""
    out, sources = {}, {}
    for platform, artifact in CI.items():
        folder = Path(directory) / artifact
        source = folder / 'source.json'
        if not source.is_file():
            raise ValueError(f'The CI artifact {artifact} is missing from {directory}; run fetch-ci')
        record = json.loads(source.read_text(encoding='utf-8'))
        if (set(record) != {'commit', 'engine_tree', 'go', 'ldflags'} or not COMMIT.fullmatch(str(record['commit']))
                or not isinstance(record['go'], str)):
            raise ValueError(f'{source} is not a source record (an artifact from before {LDFLAGS!r}?)')
        if record['engine_tree'] != tree:
            raise ValueError(f'{artifact} was built from installer/engine {record["engine_tree"]}, not {tree}')
        if record['ldflags'] != LDFLAGS:
            raise ValueError(f'{artifact} was linked with {record["ldflags"]!r}, not {LDFLAGS!r}')
        listed = {}
        for line in (folder / 'SHA256SUMS').read_text(encoding='ascii').splitlines():
            match = re.fullmatch(r'([0-9a-f]{64}) [ *]?(\S+)', line)
            if not match or match[2] in listed:
                raise ValueError(f'{artifact}/SHA256SUMS: {line!r}')
            listed[match[2]] = match[1]
        programs = PROGRAMS[platform]
        present = {p.name for p in folder.iterdir()}
        if set(listed) != set(programs) or present != set(programs) | {'SHA256SUMS', 'source.json'}:
            raise ValueError(f'{artifact} does not hold exactly {", ".join(programs)} with SHA256SUMS and source.json')
        for name in programs:
            if (folder / name).is_symlink() or digest(folder / name) != listed[name]:
                raise ValueError(f'{artifact}/{name} differs from its SHA256SUMS')
        out[platform] = {name: folder / name for name in programs}
        sources[platform] = record
    return out, sources


def adb_files(directory, expected_pins):
    """{bundle path: bytes} of ADB for every platform, from the pinned platform-tools archives in DIRECTORY."""
    out = {}
    for platform, members in ADB.items():
        pin = expected_pins[platform]
        archive = Path(directory) / pin['url'].rsplit('/', 1)[1]
        if not archive.is_file():
            raise ValueError(f'{archive} is missing: download {pin["url"]} (SHA-256 {pin["sha256"]}) there first')
        if digest(archive) != pin['sha256']:
            raise ValueError(f'{archive} differs from the pinned SHA-256 {pin["sha256"]}')
        with ZipFile(archive) as z:
            for name, member in members.items():
                out[name] = z.read(member)
    return out


def go_build(engine, output, goos, package, gui=False):
    """Builds PACKAGE of ENGINE for GOOS/amd64 without cgo into OUTPUT, linked with LDFLAGS (and as a windowed
    program for GUI)."""
    env = dict(os.environ, GOOS=goos, GOARCH='amd64', CGO_ENABLED='0', GOFLAGS='-mod=readonly')
    flags = LDFLAGS + (' -H windowsgui' if gui else '')
    subprocess.run(['go', 'build', '-trimpath', '-ldflags', flags, '-o', str(output), package], cwd=engine, env=env,
                   check=True)


def build(workspace, ci, platform_tools, *, root=ROOT, identity=None, compile=go_build):
    """Writes the host set of this checkout to WORKSPACE/artifacts/fusion-host/<tree, 7 digits> and returns it."""
    tree, commit = identity or engine_identity(root)
    expected_pins = pins(root)
    programs, sources = ci_programs(ci, tree)
    adb = adb_files(platform_tools, expected_pins)
    target = Path(workspace) / 'artifacts/fusion-host' / tree[:7]
    if target.exists() or target.is_symlink():
        raise ValueError(f'{target} exists; check it with `check` or move it away, it is not replaced')
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix='.fusion-host-', dir=target.parent))
    try:
        engine = Path(root) / ENGINE
        gui, cli = PROGRAMS['windows']
        compile(engine, staging / gui, 'windows', './cmd/fusion-installer', gui=True)
        compile(engine, staging / cli, 'windows', './cmd/fusion-install')
        for platform in CI:
            for name, path in programs[platform].items():
                shutil.copyfile(path, staging / name)
        for name, data in adb.items():
            (staging / name).parent.mkdir(parents=True, exist_ok=True)
            (staging / name).write_bytes(data)
        for name in files():
            (staging / name).chmod(0o755 if name in EXECUTABLE else 0o644)
        if identity is None and engine_identity(root) != (tree, commit):
            raise ValueError('installer/engine changed while the host programs were built')
        record = {'format': FORMAT, 'engine_tree': tree, 'engine_commit': commit, 'ldflags': LDFLAGS,
                  'platform_tools': expected_pins, 'ci': sources, 'files': {name: digest(staging / name) for name in files()}}
        (staging / RECORD).write_text(json.dumps(record, indent=2) + '\n', encoding='utf-8', newline='\n')
        check(staging, tree, expected_pins)
        staging.rename(target)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return target


def fetch_ci(output, *, root=ROOT, repo=None, tree=None):
    """Downloads into OUTPUT the gui-native.yml artifacts of the latest successful run whose commit has this
    checkout's installer/engine tree; returns the run id."""
    tree = tree or engine_identity(root)[0]
    output = Path(output)
    if output.exists() and any(output.iterdir()):
        raise ValueError(f'{output} is not empty')
    where = ['--repo', repo] if repo else []
    runs = json.loads(subprocess.check_output(
        ['gh', 'run', 'list', *where, '--workflow', WORKFLOW, '--status', 'success', '--limit', '100',
         '--json', 'databaseId,headSha'], cwd=root, text=True))
    for run in runs:
        try:
            if git('rev-parse', run['headSha'] + ':' + ENGINE, root=root) != tree:
                continue
        except subprocess.CalledProcessError:
            continue  # a commit this checkout does not have
        names = [arg for artifact in CI.values() for arg in ('-n', artifact)]
        subprocess.run(['gh', 'run', 'download', str(run['databaseId']), *where, *names, '-D', str(output)],
                       cwd=root, check=True)
        ci_programs(output, tree)
        return run['databaseId']
    raise ValueError(f'No successful {WORKFLOW} run built installer/engine {tree}; push the commit and let it run')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    actions = parser.add_subparsers(dest='action', required=True)
    fetch = actions.add_parser('fetch-ci', help="download the CI programs of this checkout's installer/engine")
    fetch.add_argument('--output', type=Path, required=True)
    fetch.add_argument('--repo', help='OWNER/NAME (default: the checkout\'s GitHub remote)')
    make = actions.add_parser('build', help='build the Windows programs and assemble the host set')
    make.add_argument('--workspace', type=Path, required=True)
    make.add_argument('--ci', type=Path, required=True, help='the folder fetch-ci wrote')
    make.add_argument('--platform-tools', type=Path, required=True,
                      help='the folder holding the pinned platform-tools archives')
    verify = actions.add_parser('check', help='check a host set against this checkout')
    verify.add_argument('directory', type=Path)
    opts = parser.parse_args(argv)
    try:
        if opts.action == 'fetch-ci':
            print(f'run {fetch_ci(opts.output, repo=opts.repo)}: {opts.output}')
        elif opts.action == 'build':
            print(build(opts.workspace, opts.ci, opts.platform_tools))
        else:
            tree, _ = engine_identity()
            check(opts.directory, tree, pins())
            print(f'{opts.directory}: host set of installer/engine {tree}')
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'Fusion host set: {error}\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
