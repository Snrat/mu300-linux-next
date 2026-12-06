#!/usr/bin/env python3
"""Run conformance scenarios (README.md): the reference implementation to make baselines, or the Go
engine to compare with them.

    python3 installer/conformance/run.py --reference [SCENARIO...]   run Python, rewrite the baselines
    python3 installer/conformance/run.py --reference --compare ...   run Python, compare with the baselines
    python3 installer/conformance/run.py [SCENARIO...]               run Go, compare in both layers
    python3 installer/conformance/run.py --record-go [SCENARIO...]   run Go, rewrite its own baselines

A Go run is compared in two layers (compare.py): with the Python baselines (the device side exactly, the
host side by its conclusions) and with the Go engine's own baselines (everything exactly). Without names
every scenario in scenarios/ runs. Needs Linux with bubblewrap (the storage level), Go
(the fake adb is built from installer/engine) and, for --reference, Python's lz4 and paramiko where the
scenario uses them. A scenario whose Go side is not written yet is reported as pending.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import signal
import site
import struct
import subprocess
import sys
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
TOP = HERE.parents[1]
ENGINE = TOP / 'installer/engine'
SCENARIOS = HERE / 'scenarios'
BASELINES = HERE / 'baselines'
BASELINES_GO = HERE / 'baselines-go'
DIFFERENCES = HERE / 'differences.json'
sys.path.insert(0, str(HERE))
import compare  # noqa: E402
import device as fake_device  # noqa: E402
import make_bundle  # noqa: E402

# Values that change from run to run: numbered by first appearance, so the structure still compares.
RANDOM = [(re.compile(r'openwrt-read-[0-9a-f]{24}'), 'openwrt-read-<R{}>'),
          (re.compile(r'openwrt-backup-[0-9a-f]{24}'), 'openwrt-backup-<B{}>'),
          (re.compile(r'mu300-desktop-[0-9a-f]{12}'), 'mu300-desktop-<P{}>'),
          (re.compile(r'\.fusion-[a-z]+-[A-Za-z0-9_]{8}'), '.fusion-<T{}>'),
          # the hotspot password the plan generated (12 characters of hotspot-start's alphabet)
          (re.compile(r'(?m)^WIFI_KEY=[A-HJ-NP-Za-km-z2-9]{12}$'), 'WIFI_KEY=<K{}>'),
          # the installer's copy of the verified backups, named after the time and the CID
          (re.compile(r'legacy-backups/\d{8}-\d{6}-[0-9a-f]{8}'), 'legacy-backups/<L{}>')]
ROOT_NAME = 'mu300root'.encode('utf-16-le')
# with random_token: the uploaded boot images' chunks and the boot selections named after the images
RANDOM_BOOT = [(re.compile(r'("remote": "[^"]*/boot-desktop\.img\.upload-chunk", "serial": "[^"]*", "sha256": ")'
                           r'[0-9a-f]{64}'), r'\1<RANDOM-BOOT>'),
               (re.compile(r'boot-and-misc-[0-9a-f]{16}'), 'boot-and-misc-<RANDOM-BOOT>')]


def written_gpt(data):
    """DATA with the partition GUID of its mu300root entry and the CRCs that cover it zeroed: the root an
    installation adds to a partition table gets a random GUID in both implementations. None when DATA is
    not a partition table snapshot with such an entry."""
    if b'EFI PART' not in data or ROOT_NAME not in data:
        return None
    out = bytearray(data)
    at = out.find(ROOT_NAME)
    while at >= 0:
        if at >= 56:
            out[at - 40:at - 24] = bytes(16)  # bytes 16-31 of the entry that starts 56 bytes before its name
        at = out.find(ROOT_NAME, at + 1)
    at = out.find(b'EFI PART')
    while at >= 0:
        out[at + 16:at + 20] = bytes(4)  # header CRC
        out[at + 88:at + 92] = bytes(4)  # table CRC
        at = out.find(b'EFI PART', at + 1)
    return bytes(out)


def gpt_header(data):
    """DATA, a GPT header read without its entries (at most one sector), with its two CRCs zeroed; None
    otherwise."""
    if len(data) > 512 or not data.startswith(b'EFI PART'):
        return None
    out = bytearray(data)
    out[16:20] = bytes(4)
    out[88:92] = bytes(4)
    return bytes(out)


GENERATED_KEY = re.compile(r'[A-HJ-NP-Za-km-z2-9]{12}')
NONCE = re.compile(r'[A-Za-z0-9_-]{32}')
TIME_KEYS = {'created', 'updated', 'time', 'stage_started_at', 'stage_finished_at', 'confirmed_at', 'changed_at',
             'started_at', 'finished_at'}


DIAGNOSTICS = 'OpenWrt Installer diagnostics (redacted)' + chr(10)
# the command line's clock in its stage lines ("[15:04:05] …")
CLOCK = re.compile(r'\[\d{2}:\d{2}:\d{2}\]')


def created(folder):
    """When the record in FOLDER was created (0 when it has none to read)."""
    try:
        value = json.loads((folder / 'transaction.json').read_text(encoding='utf-8')).get('created')
    except (OSError, ValueError):
        return 0
    return value if isinstance(value, (int, float)) else 0


class Normalizer:
    def __init__(self, work, bundle, state):
        self.fixed = [(str(state), '<STATE>'), (str(bundle), '<BUNDLE>'), (str(work), '<WORK>')]
        transactions = state / 'transactions'
        # numbered in the order they were created (their IDs are random): a scenario that plans twice keeps
        # both records
        folders = sorted(transactions.iterdir(), key=lambda p: (created(p), p.name)) if transactions.is_dir() else []
        self.fixed += [(p.name, f'<TXN{i}>') for i, p in enumerate(folders, 1)]
        self.seen = {}

    def text(self, text):
        for value, placeholder in self.fixed:
            text = text.replace(value, placeholder)
        for pattern, template in RANDOM:
            def number(match, template=template):
                key = (template, match.group(0))
                if key not in self.seen:
                    self.seen[key] = template.format(sum(1 for t, _ in self.seen if t == template) + 1)
                return self.seen[key]
            text = pattern.sub(number, text)
        return text

    def value(self, value, key=None):
        if key in TIME_KEYS and isinstance(value, (int, float)):
            return '<TIME>'
        if key in ('password', 'wifi_key') and isinstance(value, str) and GENERATED_KEY.fullmatch(value):
            return '<GENERATED_KEY>'  # the hotspot password the plan generated, in a completed result
        if key in ('nonce', 'reset_token', 'systems_token', 'migrate_token') and isinstance(value, str) and (
                NONCE.fullmatch(value)):
            return '<NONCE>'  # a decision's or question's random confirmation token (secrets.token_urlsafe(24))
        if key == 'text' and isinstance(value, str) and value.startswith(DIAGNOSTICS):
            # a diagnostics text: its record summary as parsed JSON (key order is not compared, D24) and
            # which debug logs follow (each implementation writes its own log lines)
            head, *logs = re.split(r'\n\n(?=debug(?:\.previous)?\.ndjson\n|This older transaction)', value)
            return {'diagnostics': self.value(json.loads(head[len(DIAGNOSTICS):])),
                    'logs': [log.split(chr(10), 1)[0] for log in logs]}
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, list):
            return [self.value(item) for item in value]
        if isinstance(value, dict) and set(value) == {'record', 'bytes', 'files', 'running'}:
            # an entry of records: its size includes transaction.json, whose length follows from the paths
            # of this run and from the JSON writer (D24); the number of files is compared
            return {**{self.text(k): self.value(v, k) for k, v in value.items()}, 'bytes': '<BYTES>'}
        if isinstance(value, dict):
            return {self.text(k): self.value(v, k) for k, v in value.items()}
        return value


def build_go(work, program, tags=()):
    binary = work / 'bin' / program
    binary.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(['go', 'build', *(['-tags', ','.join(tags)] if tags else []), '-o', str(binary), './cmd/' + program],
                   cwd=ENGINE, check=True, env={**os.environ, 'GOTOOLCHAIN': 'local', 'CGO_ENABLED': '0'})
    return binary


# The harness's own signing key, derived from a fixed seed (Ed25519 signatures are deterministic, so a
# signed bundle and the uploads that carry its signature are the same in every run). It is never a release
# key: the Python reference trusts it through the bundle's fusion-signers, which a signed variant extends,
# the Go engine only in its conformance build (internal/sig/conformance.go) through FUSION_CONFORMANCE_SIGNERS.
CONFORMANCE_SEED = hashlib.sha256(b'fusion conformance signing key').digest()


def conformance_signer(directory=None):
    """The signer line of the harness's key; with DIRECTORY, also its private key file there."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    key = Ed25519PrivateKey.from_private_bytes(CONFORMANCE_SEED)
    public = key.public_key().public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH)
    line = f'conformance namespaces="mu300-fusion-bundle",valid-after="20200101" {public.decode()}\n'
    if directory is None:
        return line
    path = Path(directory) / 'conformance-key'
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                                       serialization.NoEncryption()))
    path.chmod(0o600)
    return line, path


def build_fakeadb(work):
    return build_go(work, 'fakeadb')


def bundle_variant(source, target, variant):
    """A copy of the bundle changed as a scenario asks: its signature replaced by garbage, by one from a
    key that is not a release key, or by one made for another purpose (namespace); or signed by the
    harness's own key (conformance), which its fusion-signers then lists."""
    shutil.copytree(source, target, symlinks=True)
    catalog = target / 'fusion-bundle.json'
    signature = target / 'fusion-bundle.json.sig'
    kind = variant.get('signature')
    if kind == 'garbage':
        signature.write_text('this is not a signature\n', encoding='ascii')
    elif kind in ('foreign', 'other-purpose'):
        with tempfile.TemporaryDirectory(prefix='fusion-conformance-key-') as keys:
            key = Path(keys) / 'key'
            subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', 'conformance', '-f', str(key)],
                           check=True)
            namespace = 'mu300-fusion-bundle' if kind == 'foreign' else 'file'
            subprocess.run(['ssh-keygen', '-q', '-Y', 'sign', '-f', str(key), '-n', namespace, str(catalog)],
                           check=True, stdin=subprocess.DEVNULL)
    elif kind == 'conformance':
        with tempfile.TemporaryDirectory(prefix='fusion-conformance-key-') as keys:
            line, key = conformance_signer(keys)
            signers = target / 'fusion-signers'
            signers.write_text(signers.read_text(encoding='utf-8') + line, encoding='utf-8', newline='\n')
            subprocess.run(['ssh-keygen', '-q', '-Y', 'sign', '-f', str(key), '-n', 'mu300-fusion-bundle', str(catalog)],
                           check=True, stdin=subprocess.DEVNULL)
    elif kind is not None:
        raise ValueError('unknown bundle variant ' + kind)
    return target


# The answer to start, resume and retry is the record when the worker starts; the backend makes it after
# starting its worker thread, which may already have saved the record again. These fields race; the
# transaction events that follow are compared in full.
RACING = ('installer_environment', 'revision', 'updated', 'stage', 'status', 'details', 'stage_started_at',
          'stage_finished_at')


def settled(item):
    if item.get('kind') == 'response' and item.get('command') in ('start', 'resume', 'retry'):
        result = (item.get('data') or {}).get('result')
        if isinstance(result, dict):
            for key in RACING:
                result.pop(key, None)
    return item


def trace(device_dir, normalizer, random_gpt=False, token=None):
    """The fake adb's trace, normalised; pushed text files are hashed after normalising their text. With
    RANDOM_GPT, a partition table pushed or read with an added root is hashed without its random GUID (and a
    header read alone after that without its CRCs); with TOKEN, a small file pushed or read that holds the
    preparation token is hashed with <TOKEN> instead."""
    out = []
    root_written = False
    path = device_dir / 'trace.ndjson'
    lines = path.read_text(encoding='utf-8').splitlines() if path.is_file() else []
    for line in lines:
        entry = json.loads(line)
        entry.pop('seq', None)
        kept = device_dir / 'pushed' / entry.get('sha256', '-')
        if entry.get('by') == 'builtin:upload' and kept.is_file() and kept.read_bytes()[:4] == b'PK\x03\x04':
            # a ZIP uploaded over SSH (an update's model files): its members in order and what each holds;
            # the archive's own bytes (times, headers) differ between the implementations (contract D26)
            with zipfile.ZipFile(kept) as archive:
                members = [[name, hashlib.sha256(archive.read(name)).hexdigest()] for name in archive.namelist()]
            entry['sha256'] = 'zip:' + hashlib.sha256(json.dumps(members).encode()).hexdigest()
            entry['size'] = '<ZIP>'
            out.append({'kind': 'adb', **normalizer.value(entry)})
            continue
        table = written_gpt(kept.read_bytes()) if random_gpt and kept.is_file() else None
        if table is not None and entry.get('kind') in ('push', 'pull'):
            root_written = True
        elif random_gpt and root_written and kept.is_file() and entry.get('kind') in ('push', 'pull'):
            # a GPT header read on its own once the table holds the added root (a resume checks it again):
            # its CRCs cover the entries with the random GUID
            table = gpt_header(kept.read_bytes())
        marked = token is not None and kept.is_file() and token.encode() in kept.read_bytes()
        if table is not None and entry.get('kind') in ('push', 'pull'):
            entry['sha256'] = 'gpt:' + hashlib.sha256(table).hexdigest()
        elif marked and entry.get('kind') in ('push', 'pull'):
            entry['sha256'] = 'token:' + hashlib.sha256(kept.read_bytes().replace(token.encode(), b'<TOKEN>')).hexdigest()
        elif entry.get('kind') in ('push', 'pull') and kept.is_file():
            data, text = kept.read_bytes(), None
            if entry['kind'] == 'push':
                try:
                    text = data.decode('utf-8')
                except UnicodeDecodeError:
                    pass
            if text is not None:
                normalized = normalizer.text(text)
                if normalized != text:
                    entry['sha256'] = 'normalized:' + hashlib.sha256(normalized.encode()).hexdigest()
            elif any(raw in data for raw, _ in transaction_ids(normalizer)):
                # binary content holding a transaction ID (an image built around a record's scripts)
                entry['sha256'] = 'txn:' + hashlib.sha256(without_ids(data, normalizer)).hexdigest()
        out.append({'kind': 'adb', **normalizer.value(entry)})
    return out


EXTENSION_APK = b'conformance extension apk ' * 16


def extension_package(spec, sign=None):
    """An unsigned extension package (docs/EXTENSIONS.zh-CN.md) for the test bundle's OpenWrt payload, every
    byte fixed: SPEC gives its id and optionally group, version and platforms. With SIGN (NAMESPACE, DATA ->
    armored signature), the manifest is signed too (extension.json.sig)."""
    import io
    ident = spec['id']
    apk = EXTENSION_APK + ident.encode()
    manifest = {'format': 1, 'id': ident, 'name': ident.title(), 'version': spec.get('version', '1.0-1'),
                'description': 'conformance extension', 'openwrt': '25.12.6', 'arch': 'aarch64_generic',
                'platforms': spec.get('platforms', ['ums9620', 'ums9632']),
                'packages': [{'file': f'apk/{ident}-1.0-r1.apk', 'sha256': hashlib.sha256(apk).hexdigest(),
                              'bytes': len(apk)}],
                'world': [ident], 'sources': [{'name': ident, 'url': 'https://example.invalid/' + ident, 'license': 'MIT'}]}
    if spec.get('group'):
        manifest['group'] = spec['group']
    raw = io.BytesIO()
    members = [('extension.json', json.dumps(manifest).encode()), (f'apk/{ident}-1.0-r1.apk', apk),
               (f'LICENSES/{ident}.txt', b'MIT')]
    if sign is not None:
        members.append(('extension.json.sig', sign('mu300-fusion-extension', members[0][1])))
    with zipfile.ZipFile(raw, 'w') as z:
        for name, data in members:
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type, info.external_attr, info.create_system = zipfile.ZIP_DEFLATED, 0o100644 << 16, 3
            z.writestr(info, data)
    return raw.getvalue()


def conformance_extension_signer():
    """The signer line of the harness's key for the extension namespaces: FUSION_CONFORMANCE_EXTENSION_SIGNERS,
    which the Go engine's conformance build adds to the signers of extension packages and catalogs only."""
    return conformance_signer().replace('namespaces="mu300-fusion-bundle"',
                                        'namespaces="mu300-fusion-extensions,mu300-fusion-extension"')


def extension_bundle(work, spec):
    """The signed extension bundle SPEC describes, written to <EXTENSIONS>/NAME with installer/backend/
    fusion_extensions.py (the catalog's bytes and the bundle's layout as tools/fusion-release.py writes
    them): SPEC's packages, each signed, listed in a catalog published 2026-12-06 and signed by the harness's
    key (Ed25519 signatures are deterministic, so every run writes the same bytes). The packages stay in
    work/bundle-packages/NAME/ID.fusion-ext.zip for the image check."""
    import importlib.util
    import io
    module = importlib.util.spec_from_file_location('conformance_fusion_extensions', TOP / 'installer/backend/fusion_extensions.py')
    catalog_lib = importlib.util.module_from_spec(module)
    module.loader.exec_module(catalog_lib)
    keys = Path(tempfile.mkdtemp(prefix='fusion-conformance-key-', dir=work))
    _, key = conformance_signer(keys)

    def sign(namespace, data):
        message = Path(tempfile.mkdtemp(dir=keys)) / 'message'
        message.write_bytes(data)
        subprocess.run(['ssh-keygen', '-q', '-Y', 'sign', '-f', str(key), '-n', namespace, str(message)],
                       check=True, stdin=subprocess.DEVNULL, capture_output=True)
        return Path(str(message) + '.sig').read_bytes()

    staging = work / 'bundle-packages' / spec['name']
    staging.mkdir(parents=True)
    entries, packages = [], {}
    for package in spec['packages']:
        data = extension_package(package, sign)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            manifest = z.read('extension.json')
        ident, version = package['id'], package.get('version', '1.0-1')
        path = staging / (ident + '.fusion-ext.zip')
        path.write_bytes(data)
        entry = {'id': ident, 'name': ident.title(), 'version': version, 'openwrt': '25.12.6',
                 'arch': 'aarch64_generic', 'platforms': package.get('platforms', ['ums9620', 'ums9632']),
                 'file': catalog_lib.file_name(ident, version), 'bytes': len(data),
                 'payload_bytes': len(EXTENSION_APK) + len(ident), 'sha256': hashlib.sha256(data).hexdigest(),
                 'manifest_sha256': hashlib.sha256(manifest).hexdigest(),
                 'description': {'zh': '对照扩展', 'en': 'conformance extension'},
                 'sources': [{'name': ident, 'url': 'https://example.invalid/' + ident, 'license': 'MIT'}]}
        if package.get('group'):
            entry['group'] = package['group']
        entries.append(entry)
        packages[entry['file']] = path
    catalog = catalog_lib.build(entries, '2026-12-06')
    (work / 'extensions').mkdir(exist_ok=True)
    catalog_lib.write_bundle(work / 'extensions' / spec['name'], catalog,
                             sign('mu300-fusion-extensions', catalog).decode('ascii'), packages)
    shutil.rmtree(keys)


def image_extensions(device_dir, work, scenario, expected):
    """With EXPECTED (go.image_extensions, a list of ids), what differs in the extension packages the device
    scripts placed in the image's pending folder: exactly those packages, unchanged, named
    <id>-<version>.fusion-ext.zip (contract D29: the Python reference ignores the choice). A package of a
    bundle (D66) is compared with the bytes the bundle holds. None when they match."""
    if expected is None:
        return None
    specs = {spec['id']: (spec, work / 'extensions' / (spec['id'] + '.fusion-ext.zip'))
             for spec in scenario.get('extension_packages', [])}
    for bundle in scenario.get('extension_bundles', []):
        for spec in bundle['packages']:
            specs.setdefault(spec['id'], (spec, work / 'bundle-packages' / bundle['name'] / (spec['id'] + '.fusion-ext.zip')))
    want = {f'{ident}-{specs[ident][0].get("version", "1.0-1")}.fusion-ext.zip':
            hashlib.sha256(specs[ident][1].read_bytes()).hexdigest() for ident in expected}
    pending = device_dir / 'root/data/local/tmp/conformance-image/etc/mu300/extensions/pending'
    got = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in pending.iterdir()} if pending.is_dir() else {}
    if got != want:
        return f'the image holds the extension packages {sorted(got)}, not {sorted(want)} (or other bytes)'
    return None


def leaked(secrets, result, state):
    """Where a secret the scenario's answers gave (a hotspot password) shows after a Go run: its output, or a
    file the state folder keeps (records, logs, backups). None when nowhere."""
    for secret in secrets:
        if secret in result.stdout or secret in result.stderr:
            return f'the output shows the secret {secret[:2]}...'
        for path in sorted(state.rglob('*')):
            if path.is_file() and secret.encode() in path.read_bytes():
                return f'{path.relative_to(state)} keeps the secret {secret[:2]}...'
    return None


def pushed_settings(device_dir, expected):
    """With EXPECTED (go.settings), what differs in the device settings the Go engine pushed: every upload of
    desktop-settings.env must set each named variable to its value (contract D28: the Python reference
    ignores the answers, so the settings upload is masked in the comparison). None when they match."""
    if not expected:
        return None
    import shlex
    path = device_dir / 'trace.ndjson'
    uploads = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()] if path.is_file() else []
    uploads = [entry for entry in uploads if entry.get('kind') == 'push' and
               entry.get('remote', '').endswith('/desktop-settings.env.upload-chunk')]
    if not uploads:
        return 'no device settings were pushed'
    for entry in uploads:
        values = {}
        for line in (device_dir / 'pushed' / entry['sha256']).read_text(encoding='utf-8').splitlines():
            name, _, value = line.partition('=')
            values[name] = ''.join(shlex.split(value)) if value else ''
        wrong = {name: values.get(name) for name, value in expected.items() if values.get(name) != value}
        if wrong:
            shown = {name: '******' if name == 'WIFI_KEY' else value for name, value in wrong.items()}
            return 'the pushed device settings differ: ' + json.dumps(shown, ensure_ascii=False)
    return None


def transaction_ids(normalizer):
    return [(raw.encode(), label.encode()) for raw, label in normalizer.fixed if label.startswith('<TXN')]


def without_ids(data, normalizer):
    for raw, label in transaction_ids(normalizer):
        data = data.replace(raw, label)
    return data


def files(state, normalizer):
    """The records' files (backups and their checks), not logs, records or composed products."""
    out = []
    for path in sorted((state / 'transactions').rglob('*')) if (state / 'transactions').is_dir() else []:
        if not path.is_file() or path.name.startswith(('debug', '.checkpoint-')) or path.name == 'transaction.json':
            continue
        data = path.read_bytes()
        if path.name == 'boot-uninstall.img' or (path.parent.name == 'native-final' and path.suffix == '.img'
                                                  and data[:8] in (b'ANDROID!', b'VNDRBOOT')):
            # a removal's maintenance boot, or a native container restoration's copy of one (the Linux slot's
            # maintenance vendor_boot): what it holds once decoded (its LZ4 bytes differ, contract D23)
            digest = 'boot:' + hashlib.sha256(json.dumps(boot_content(None, None, None, path), sort_keys=True)
                                              .encode()).hexdigest()
        elif path.name == 'native-before.json':
            # the native boot writer's receipt: the digests of the canonical boot and of the containers built
            # from it follow from their LZ4 bytes (D23); the rest (device, backups, progress) is compared as is
            record = normalizer.value(json.loads(data))
            if 'canonical_sha256' in record:
                record['canonical_sha256'] = '<D23>'
            planned = record.get('planned') or {}
            for name in ('boot', 'vendor_boot', 'init_boot'):
                if name in planned:
                    planned[name] = '<D23>'
            digest = 'native:' + hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()
        elif path.name in ('identity.json', 'checksums.json', '.record-import-owner.json', 'restore.json'):
            value = normalizer.value(json.loads(data))
            if path.name == 'checksums.json' and 'native-before.json' in value:
                value['native-before.json'] = '<NATIVE-RECEIPT>'  # compared above, by its content
            digest = 'json:' + hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
        elif any(raw in data for raw, _ in transaction_ids(normalizer)):
            digest = 'txn:' + hashlib.sha256(without_ids(data, normalizer)).hexdigest()
        else:
            digest = hashlib.sha256(data).hexdigest()
        out.append({'kind': 'file', 'path': normalizer.text(str(path)), 'bytes': len(data), 'sha256': digest})
    return out


# Log scopes layer 2 leaves out: the transport's calls are the device trace; a transfer's rate and the
# attempts to reach a restarting OpenWrt (with their port numbers) depend on timing.
TIMED_LOG_SCOPES = frozenset({'transport', 'transfer', 'reconnect'})


RANDOM_EFFECT = re.compile(r'boot-and-misc-[0-9a-f]{16}')


def random_effects(value):
    """A record (with random_token) whose boot writes are named after images that hold the random preparation
    token: each such name becomes boot-and-misc-<RANDOM-BOOT-N>, numbered in the order the record completed them.
    Masked alike, two of them would be one key of `effects` whose value depends on the random names' order."""
    effects = value.get('effects') if isinstance(value.get('effects'), dict) else {}
    done = [n for n in value.get('completed') or [] if isinstance(n, str)]
    names = [n for n in done + sorted(effects) if RANDOM_EFFECT.fullmatch(n)]
    labels = {}
    for name in names:
        labels.setdefault(name, f'boot-and-misc-<RANDOM-BOOT-{len(labels) + 1}>')
    if not labels:
        return value
    if effects:
        value['effects'] = {labels.get(k, k): v for k, v in effects.items()}
    if isinstance(value.get('completed'), list):
        value['completed'] = [labels.get(n, n) if isinstance(n, str) else n for n in value['completed']]
    return value


def records_and_logs(state, normalizer, random_token=False):
    """Layer 2's view of the records (Go only): each record as it was left, and its logs without times and
    without the scopes that repeat the device trace or depend on timing (TIMED_LOG_SCOPES)."""
    out = []
    folders = sorted((state / 'transactions').iterdir()) if (state / 'transactions').is_dir() else []
    for folder in sorted(folders, key=lambda p: normalizer.text(str(p))):
        record = folder / 'transaction.json'
        if record.is_file():
            value = normalizer.value(json.loads(record.read_text(encoding='utf-8')))
            secrets = value.get('secrets')
            if isinstance(secrets, dict) and isinstance(secrets.get('wifi_key_fingerprint'), str):
                # the fingerprint of the hotspot password left once it is wiped: a generated one is random
                secrets['wifi_key_fingerprint'] = '<FINGERPRINT>'
            if random_token:
                value = random_effects(value)
            out.append({'kind': 'record', 'path': normalizer.text(str(record)), 'record': value})
        for log in ('debug.previous.ndjson', 'debug.ndjson'):
            path = folder / log
            if not path.is_file():
                continue
            for line in path.read_text(encoding='utf-8').splitlines():
                entry = json.loads(line)
                if entry.get('scope') in TIMED_LOG_SCOPES:
                    continue
                out.append({'kind': 'log', 'path': normalizer.text(str(path)),
                            **{k: normalizer.value(v, k) for k, v in entry.items() if k != 'time'}})
    return out


def cli_observations(result, normalizer):
    """Layer 2's view of a command-line run (Go only): its output lines with the clock masked, its JSON
    events (a transfer's are left out: how many there are depends on timing; hello's build identity
    changes with every commit), and its exit code."""
    out = []
    for stream, text in (('stdout', result.stdout), ('stderr', result.stderr)):
        for line in text.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                event = None
            if isinstance(event, dict) and 'event' in event:
                if event['event'] == 'transfer':
                    continue
                if event['event'] == 'hello':
                    event = {**event, 'version': '<VERSION>', 'engine_commit': '<COMMIT>'}
                out.append({'kind': stream, 'event': normalizer.value(event)})
            else:
                out.append({'kind': stream, 'line': CLOCK.sub('[<CLOCK>]', normalizer.text(line.rstrip()))})
    out.append({'kind': 'exit-code', 'status': result.returncode})
    return out


def boot_content(device_dir, partition, token=None, path=None):
    """What a boot partition (or the image at PATH) holds once its LZ4 segments are decoded (contract D23):
    the header without its ramdisk size, the kernel, every ramdisk archive as its files (TOKEN, the random
    preparation token, as <TOKEN>), the AVB data and footer without the sizes that follow from the
    compressed length, and whether everything else is zero."""
    image = (path or device_dir / 'root/dev/block/by-name' / partition).read_bytes()
    codec = runpy.run_path(str(TOP / 'installer/runtime/boot-codec/boot.py'))

    def digest(data):
        return hashlib.sha256(data.replace(token.encode(), b'<TOKEN>') if token else data).hexdigest()

    def decoded(ram):
        out = []
        for archive in codec['archives'](ram):
            files = [[name, digest(data), mode] for name, data, mode in codec['entries'](archive)]
            out.append({'files': len(files), 'sha256': digest(json.dumps(files).encode())})
        return out
    _, avb, avb_size = struct.unpack_from('>QQQ', image, len(image) - 52)
    footer = bytearray(image[-64:])
    footer[12:36] = bytes(24)
    if image[:8] == b'VNDRBOOT':
        # a U30 Pro / F50 Pro vendor_boot v4: its ramdisk (sized in the header and the ramdisk table), the
        # DTB, the ramdisk table and the bootconfig at offsets that follow from the ramdisk's length
        ramdisk, dtb = struct.unpack_from('<I', image, 24)[0], struct.unpack_from('<I', image, 2100)[0]
        table_size, _, _, config = struct.unpack_from('<4I', image, 2112)
        at = 4096 + ((ramdisk + 4095) & ~4095)
        table_at = at + ((dtb + 4095) & ~4095)
        header = bytearray(image[:4096])
        header[24:28] = bytes(4)
        table = bytearray(image[table_at:table_at + table_size])
        table[0:4] = bytes(4)
        end = table_at + 4096 + config
        return {'kind': 'vendor-boot-content', 'partition': partition, 'bytes': len(image), 'header': digest(header),
                'archives': decoded(image[4096:4096 + ramdisk]), 'dtb': digest(image[at:at + dtb]),
                'table': digest(table), 'bootconfig': digest(image[table_at + 4096:end]),
                'avb': digest(image[avb:avb + avb_size]), 'footer': digest(footer),
                'padding_zero': not any(image[4096 + ramdisk:at]) and not any(image[at + dtb:table_at])
                and not any(image[table_at + table_size:table_at + 4096]) and not any(image[end:avb])
                and not any(image[avb + avb_size:-64])}
    kernel, ramdisk = struct.unpack_from('<II', image, 8)
    start = 4096 + ((kernel + 4095) & ~4095)
    header = bytearray(image[:4096])
    header[12:16] = bytes(4)
    archives = decoded(image[start:start + ramdisk])
    zero = not any(image[start + ramdisk:avb]) and not any(image[avb + avb_size:-64])
    return {'kind': 'boot-content', 'partition': partition, 'bytes': len(image), 'header': digest(header),
            'kernel': digest(image[4096:4096 + kernel]), 'archives': archives,
            'avb': digest(image[avb:avb + avb_size]), 'footer': digest(footer), 'padding_zero': zero}


def bounded(command, *, timeout, check=False, input=None, capture=False, **kwargs):
    """subprocess.run in a process group of its own: a timeout ends the whole group (the reference's backend
    and the fake SSH too), so nothing is left behind holding the harness's pipes."""
    stdio = {'stdout': subprocess.PIPE, 'stderr': subprocess.PIPE} if capture else {}
    text = capture or input is not None
    with subprocess.Popen(command, start_new_session=True, stdin=subprocess.PIPE if input is not None else None,
                          text=text, **stdio, **kwargs) as proc:
        try:
            out, err = proc.communicate(input, timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.communicate()
            raise
    result = subprocess.CompletedProcess(command, proc.returncode, out, err)
    if check:
        result.check_returncode()
    return result


def run_one(name, scenario_path, root, bundle, fakeadb, reference, check=False, engine=None, fakessh=None,
            record_go=False):
    scenario = json.loads(scenario_path.read_text(encoding='utf-8'))
    cli_result = None
    # a scenario of behaviour the reference does not have (a new Go feature, e.g. migration's questions) names
    # its contract entry; it has no Python baseline, and only layer 2 compares it
    go_only = scenario.get('go_only')
    if go_only is not None:
        if not (isinstance(go_only, dict) and re.fullmatch(r'D\d+', go_only.get('contract', '')) and
                go_only.get('reason')):
            return 'failed', 'a Go-only scenario names its contract entry and reason'
        if reference:
            return 'skipped', 'Go only (' + go_only['contract'] + '): the reference has no such behaviour'
    work = root / name
    if work.exists():
        shutil.rmtree(work)
    device_dir, state, home = work / 'device', work / 'state', work / 'home'
    for directory in (device_dir, state, home, work / 'bin'):
        directory.mkdir(parents=True)
    if scenario.get('bundle'):
        bundle = bundle_variant(bundle, work / 'bundle', scenario['bundle'])
    fake_device.build(device_dir, scenario['device'])
    (work / 'bin/adb').symlink_to(fakeadb)
    for file_name, text in scenario.get('extension_files', {}).items():
        # extension packages a scenario gives to an update (<EXTENSIONS>/NAME)
        (work / 'extensions').mkdir(exist_ok=True)
        (work / 'extensions' / file_name).write_text(text, encoding='utf-8')
    for spec in scenario.get('extension_packages', []):
        # valid unsigned extension packages for the test bundle's payload (<EXTENSIONS>/ID.fusion-ext.zip)
        (work / 'extensions').mkdir(exist_ok=True)
        (work / 'extensions' / (spec['id'] + '.fusion-ext.zip')).write_bytes(extension_package(spec))
    for spec in scenario.get('extension_bundles', []):
        # signed extension bundles for the test bundle's payload (<EXTENSIONS>/NAME, D66)
        extension_bundle(work, spec)
    env = {'PATH': f'{work / "bin"}:/usr/local/bin:/usr/bin:/bin', 'HOME': str(home),
           'LOCALAPPDATA': str(home / 'appdata'), 'FUSION_FAKEADB_STATE': str(device_dir), 'LC_ALL': 'C.UTF-8',
           'PYTHONDONTWRITEBYTECODE': '1', 'TMPDIR': str(work),
           # HOME is the scenario's; the reference still needs the user's own paramiko and lz4
           'PYTHONUSERBASE': site.getuserbase(),
           # the Go engine's conformance build also trusts the harness's key (a signed bundle variant)
           'FUSION_CONFORMANCE_SIGNERS': conformance_signer()}
    if scenario.get('extension_bundles'):
        # and, for extension packages and catalogs only, the same key for their namespaces
        env['FUSION_CONFORMANCE_EXTENSION_SIGNERS'] = conformance_extension_signer()
    if scenario.get('crash'):
        # where the implementation ends itself, EFFECT:POINT (crash_backend.py, the Go engine's conformance
        # build); the request marked "crashes" observes the end and reference.py starts it again
        env['FUSION_CONFORMANCE_CRASH'] = scenario['crash']
    observed = work / 'observations.ndjson'
    # a scenario whose device runs OpenWrt over SSH runs in a private network namespace (netns.sh)
    wrap = (['unshare', '--user', '--map-root-user', '--net', '--', 'bash', str(HERE / 'netns.sh'), str(fakessh)]
            if 'openwrt' in scenario['device'] else [])
    if reference:
        bounded(wrap + [sys.executable, str(HERE / 'reference.py'), str(scenario_path), str(bundle), str(state),
                        str(observed)], env=env, check=True, timeout=scenario.get('timeout', 600))
    else:
        go = scenario.get('go')
        if go is None:
            return 'pending', 'the Go engine has no ' + scenario.get('mode', name) + ' yet'
        if go['kind'] == 'protocol':
            # the scenario's own requests, sent to the Go engine's protocol server; "requests" in the go section
            # replaces them where the Go engine deliberately behaves otherwise (a restart it asks for itself
            # instead of the harness's, D55), with a registered difference for what that changes
            path = scenario_path
            if go.get('requests'):
                path = work / 'go-scenario.json'
                path.write_text(json.dumps({**scenario, 'reference': {**scenario['reference'], 'requests': go['requests']}}),
                                encoding='utf-8')
            bounded(wrap + [sys.executable, str(HERE / 'reference.py'), str(path), str(bundle),
                            str(state), str(observed)], env={**env, 'FUSION_PROTOCOL_SERVER': str(engine)},
                    check=True, timeout=scenario.get('timeout', 600))
        else:
            serial = scenario['device'].get('serial', 'FUSIONCONF01')
            args = [a.replace('<BUNDLE>', str(bundle)).replace('<STATE>', str(state)).replace('<SERIAL>', serial)
                    .replace('<EXTENSIONS>', str(work / 'extensions')) for a in go['args']]
            if go.get('setup'):
                # the protocol requests that leave the records the command line then works on (a paused
                # operation to resume), sent to the Go engine's protocol server as the reference sends them
                setup = work / 'go-setup.json'
                setup.write_text(json.dumps({**scenario, 'reference': {'kind': 'protocol', 'requests': go['setup']}}),
                                 encoding='utf-8')
                server = {'FUSION_PROTOCOL_SERVER': str(engine)}
                bounded(wrap + [sys.executable, str(HERE / 'reference.py'), str(setup), str(bundle), str(state),
                                str(work / 'go-setup.ndjson')], env={**env, **server},
                        check=True, timeout=scenario.get('timeout', 600))
            # the answers typed in turn (interactive mode, from a pipe), or given as variables (answers mode)
            typed = ''.join(answer + chr(10) for answer in go.get('stdin', []))
            calm = {k: v for k, v in env.items() if k != 'FUSION_CONFORMANCE_CRASH'}  # the crash is the setup's
            result = bounded(wrap + [str(engine), *args], env={**calm, **go.get('env', {})}, capture=True, input=typed,
                             timeout=scenario.get('timeout', 600))
            (work / 'go-stdout.txt').write_text(result.stdout, encoding='utf-8')
            (work / 'go-stderr.txt').write_text(result.stderr, encoding='utf-8')
            if result.returncode != go.get('exit', 0):
                return 'different', (f'exit {result.returncode}, expected {go.get("exit", 0)}\n'
                                     + (result.stderr or result.stdout)[-1500:])
            problem = (leaked(go.get('secrets', []), result, state) or pushed_settings(device_dir, go.get('settings')) or
                       image_extensions(device_dir, work, scenario, go.get('image_extensions')))
            if problem:
                return 'different', problem
            # the command line's output and exit code are layer 2's (cli_observations); layer 1 compares the
            # device traffic and the files, and the reference's entry text only by its conclusions
            cli_result = result
            observed.write_text('', encoding='utf-8')
    normalizer = Normalizer(work, bundle, state)
    # a record deleted during the scenario is no longer in the state folder: its ID comes from the plan's answer
    for line in observed.read_text(encoding='utf-8').splitlines():
        item = json.loads(line)
        result = (item.get('data') or {}).get('result') if item.get('kind') == 'response' else None
        if item.get('command') == 'plan' and isinstance(result, dict) and isinstance(result.get('id'), str):
            if all(result['id'] != known for known, _ in normalizer.fixed):
                count = sum(1 for _, label in normalizer.fixed if label.startswith('<TXN'))
                normalizer.fixed.append((result['id'], f'<TXN{count + 1}>'))
    if scenario.get('boot_hash'):
        # the installed boot image's own SHA-256, which the uploads name (boot-linux.sha256, payload.sha256):
        # its compressed bytes differ between the implementations (contract D23), what it holds is compared
        # by boot_content
        image = (device_dir / 'root/dev/block/by-name' / scenario['boot_hash']).read_bytes()
        normalizer.fixed.append((hashlib.sha256(image).hexdigest(), '<BOOT-SHA256>'))
    for staged_name in scenario.get('staged_hash', []):
        # an image the installer staged on the device and left there (a native TF installation's boot, which the
        # TF worker checks but the computer then rewrites as native containers): its own SHA-256, which the
        # uploads name, follows from its compressed bytes (D23)
        for staged in sorted(device_dir.glob('root/data/local/tmp/mu300-desktop-*/' + staged_name)):
            normalizer.fixed.append((hashlib.sha256(staged.read_bytes()).hexdigest(), '<BOOT-SHA256>'))
    for image_name in scenario.get('image_hash', []):
        # an image the installer built and staged (a removal's maintenance boot): its own SHA-256, which the
        # uploads, scripts and record name, follows from its compressed bytes (D23); files() compares its content
        for image in sorted(state.glob('transactions/*/' + image_name)):
            normalizer.fixed.append((hashlib.sha256(image.read_bytes()).hexdigest(), '<IMAGE-SHA256>'))
    token = None
    if scenario.get('random_token'):
        # the preparation token of an erase-data installation, from the transaction the installer saved for
        # its resume: random in both implementations
        saved = sorted(state.glob('transactions/*/legacy-backups/*/transaction.json'))
        token = json.loads(saved[0].read_text(encoding='utf-8'))['token'] if saved else None
        for record in ([] if token else sorted(state.glob('transactions/*/transaction.json'))):
            # the Go engine keeps the preparation in the record itself (contract D35)
            prepared = json.loads(record.read_text(encoding='utf-8')).get('prepared') or {}
            if prepared.get('token'):
                token = prepared['token']
                break
        if token:
            normalizer.fixed.append((token, '<TOKEN>'))
    host = [settled(normalizer.value(json.loads(line))) for line in observed.read_text(encoding='utf-8').splitlines()]
    adb = trace(device_dir, normalizer, scenario.get('random_gpt', False), token)
    content = [boot_content(device_dir, p, token) for p in scenario.get('boot_content', [])]
    # partitions whose final bytes are compared whole (a misc selection, a boot that must stay unchanged)
    content += [{'kind': 'partition', 'partition': p, 'sha256': hashlib.sha256(
        (device_dir / 'root/dev/block/by-name' / p).read_bytes()).hexdigest()} for p in scenario.get('partition_hash', [])]
    # block nodes whose first 64 MiB are compared (a TF card kept as it was, or erased; G9c-3)
    for node in scenario.get('block_head_hash', []):
        with (device_dir / 'root/dev/block' / node).open('rb') as stream:
            head = stream.read(64 << 20)
        content.append({'kind': 'block-head', 'node': node, 'sha256': hashlib.sha256(head).hexdigest()})
    # device paths whose presence afterwards is compared (an earlier installer's leftovers, G9c-1)
    content += [{'kind': 'device-path', 'path': p, 'exists': os.path.lexists(device_dir / 'root' / p.lstrip('/'))}
                for p in scenario.get('device_paths', [])]
    if token:
        # the boots the installation staged (the prepare boot holds the token), decoded
        for staged in sorted(device_dir.glob('root/data/local/tmp/mu300-desktop-*/boot-desktop.img'),
                             key=lambda p: normalizer.text(str(p))):
            content.append({**boot_content(device_dir, None, token, staged), 'partition': None,
                            'staged': normalizer.text(str(staged.relative_to(device_dir / 'root')))})
    lines = [json.dumps(item, ensure_ascii=False, sort_keys=True) for item in adb + host + files(state, normalizer) + content]
    if token:
        # their compressed bytes, and the boot selection named after them, follow from the token
        for pattern, replacement in RANDOM_BOOT:
            lines = [pattern.sub(replacement, line) for line in lines]
    (work / 'normalized.ndjson').write_text(''.join(line + chr(10) for line in lines), encoding='utf-8')
    compared = (scenario.get('go') or {}).get('compare')
    baseline = BASELINES / (name + '.ndjson')
    if reference:
        errors = [item for item in host if item.get('kind') == 'error' or
                  item.get('kind') == 'response' and not (item.get('data') or {}).get('ok')]
        final = [item['data'].get('status') for item in host if item.get('kind') == 'event' and
                 item.get('type') == 'transaction' and isinstance(item.get('data'), dict)]
        if scenario.get('expect_final') and (not final or final[-1] != scenario['expect_final']):
            return 'failed', f'the reference ended {final[-1] if final else "without a transaction"}, '                              f'not {scenario["expect_final"]}'
        broken = [item for item in host if item.get('kind') == 'event' and
                  ((item.get('data') or {}).get('error') or {}).get('code') == 'host_runtime_unavailable']
        if broken:
            return 'failed', 'the reference could not load its SSH runtime (paramiko): ' + json.dumps(broken[0])[:300]
        if errors and not scenario.get('expect_error'):
            return 'failed', 'the reference failed: ' + json.dumps(errors[0], ensure_ascii=False)
        said = [item['line'] for item in host if item.get('kind') == 'text']
        if scenario.get('expect_text') and not any(scenario['expect_text'] in line for line in said):
            return 'failed', 'the reference did not say ' + json.dumps(scenario['expect_text'], ensure_ascii=False) + \
                ': ' + json.dumps(said[-3:], ensure_ascii=False)
        unknown = [line for line in lines if '"by": "unknown"' in line]
        if unknown:
            return 'failed', 'the scenario lacks rules for: ' + unknown[0]
        if not check:
            BASELINES.mkdir(exist_ok=True)
            baseline.write_text('\n'.join(lines) + '\n', encoding='utf-8')
            return 'recorded', f'{len(lines)} observations'
    if go_only is not None:
        expected = None
    elif not baseline.is_file():
        return 'failed', 'no baseline: record it with --reference'
    else:
        expected = baseline.read_text(encoding='utf-8').splitlines()
    if reference:
        # the reference against its own baselines: everything exactly
        problem = compare.first_difference(expected, lines, 'python')
        return ('same', f'{len(lines)} observations') if problem is None else ('different', problem)
    # layer 1: the Python baseline, the device side exactly and the host side by its conclusions
    if go_only is not None:
        status, detail = 'same', 'Go only (' + go_only['contract'] + ')'
    else:
        status, detail = compare.layer_one(name, json.loads(DIFFERENCES.read_text(encoding='utf-8')), expected,
                                           lines, compared)
    if status != 'same':
        return status, detail
    # layer 2: the Go engine's own baseline, everything exactly (the records and their logs, and a command
    # line's output, added)
    extra = (records_and_logs(state, normalizer, bool(scenario.get('random_token'))) +
             (cli_observations(cli_result, normalizer) if cli_result else []))
    full = lines + [compare.dumps(item) for item in extra]
    if token:
        for pattern, replacement in RANDOM_BOOT:
            full = [pattern.sub(replacement, line) for line in full]
    (work / 'normalized-go.ndjson').write_text(''.join(line + chr(10) for line in full), encoding='utf-8')
    golden = BASELINES_GO / (name + '.ndjson')
    if record_go:
        BASELINES_GO.mkdir(exist_ok=True)
        golden.write_text('\n'.join(full) + '\n', encoding='utf-8')
        return 'recorded', f'layer 1 {detail}; layer 2 {len(full)} observations'
    if not golden.is_file():
        return 'failed', 'no Go baseline: record it with --record-go'
    status, second = compare.layer_two(golden.read_text(encoding='utf-8').splitlines(), full)
    return status, (f'layer 1 {detail}; layer 2 {second}' if status == 'same' else second)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('scenarios', nargs='*')
    parser.add_argument('--reference', action='store_true', help='run the Python reference and rewrite baselines')
    parser.add_argument('--compare', action='store_true',
                        help='with --reference: compare with the baselines instead of rewriting them')
    parser.add_argument('--record-go', action='store_true',
                        help='run Go and rewrite its own baselines (layer 2) where layer 1 is the same; check the '
                             'change with golden_diff.py')
    parser.add_argument('--work', type=Path, help='keep the runs here (default: a temporary directory)')
    parser.add_argument('--bundle', type=Path, help='an extracted bundle of make_bundle.py to reuse')
    args = parser.parse_args(argv)
    if args.record_go and args.reference:
        parser.error('--record-go runs the Go engine; it does not go with --reference')
    names = args.scenarios or sorted(p.stem for p in SCENARIOS.glob('*.json'))
    temporary = None
    if args.work:
        root = args.work.absolute()
        root.mkdir(parents=True, exist_ok=True)
    else:
        temporary = tempfile.TemporaryDirectory(prefix='fusion-conformance-')
        root = Path(temporary.name)
    try:
        fakeadb = build_fakeadb(root)
        fakessh = build_go(root, 'fakessh')
        engine = None if args.reference else build_go(root, 'fusion-install', tags=('conformance',))
        bundle = args.bundle.absolute() if args.bundle else make_bundle.build(root / 'bundle-build')[1]
        results = {}
        for name in names:
            try:
                status, detail = run_one(name, SCENARIOS / (name + '.json'), root, bundle, fakeadb, args.reference,
                                         args.compare, engine, fakessh, args.record_go)
            except subprocess.TimeoutExpired as error:
                # one scenario that does not end (bounded() has ended its process group) fails alone; the
                # others still run
                status, detail = 'failed', f'timed out after {error.timeout:.0f} s: {" ".join(map(str, error.cmd))[-300:]}'
            results[name] = status
            print(f'{status:9} {name}: {detail}', flush=True)
        bad = [n for n, s in results.items() if s in ('failed', 'different')]
        return 1 if bad else 0
    finally:
        if temporary is not None:
            temporary.cleanup()


if __name__ == '__main__':
    sys.exit(main())
