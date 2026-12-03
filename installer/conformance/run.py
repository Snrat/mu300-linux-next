#!/usr/bin/env python3
"""Run conformance scenarios (README.md): the reference implementation to make baselines, or the Go
engine to compare with them.

    python3 installer/conformance/run.py --reference [SCENARIO...]   run Python, rewrite the baselines
    python3 installer/conformance/run.py --reference --compare ...   run Python, compare with the baselines
    python3 installer/conformance/run.py [SCENARIO...]               run Go, compare with the baselines

Without names every scenario in scenarios/ runs. Needs Linux with bubblewrap (the storage level), Go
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
DIFFERENCES = HERE / 'differences.json'
sys.path.insert(0, str(HERE))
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
        if key in ('nonce', 'reset_token') and isinstance(value, str) and NONCE.fullmatch(value):
            return '<NONCE>'  # a decision's random confirmation nonce (secrets.token_urlsafe(24))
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


def extension_package(spec):
    """An unsigned extension package (docs/EXTENSIONS.zh-CN.md) for the test bundle's OpenWrt payload, every
    byte fixed: SPEC gives its id and optionally group, version and platforms."""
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
    with zipfile.ZipFile(raw, 'w') as z:
        for name, data in (('extension.json', json.dumps(manifest).encode()), (f'apk/{ident}-1.0-r1.apk', apk),
                           (f'LICENSES/{ident}.txt', b'MIT')):
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type, info.external_attr, info.create_system = zipfile.ZIP_DEFLATED, 0o100644 << 16, 3
            z.writestr(info, data)
    return raw.getvalue()


def image_extensions(device_dir, work, scenario, expected):
    """With EXPECTED (go.image_extensions, a list of ids), what differs in the extension packages the device
    scripts placed in the image's pending folder: exactly those packages, unchanged, named
    <id>-<version>.fusion-ext.zip (contract D29: the Python reference ignores the choice). None when they
    match."""
    if expected is None:
        return None
    specs = {spec['id']: spec for spec in scenario.get('extension_packages', [])}
    want = {f'{ident}-{specs[ident].get("version", "1.0-1")}.fusion-ext.zip':
            hashlib.sha256((work / 'extensions' / (ident + '.fusion-ext.zip')).read_bytes()).hexdigest() for ident in expected}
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


def run_one(name, scenario_path, root, bundle, fakeadb, reference, compare=False, engine=None, fakessh=None):
    scenario = json.loads(scenario_path.read_text(encoding='utf-8'))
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
    env = {'PATH': f'{work / "bin"}:/usr/local/bin:/usr/bin:/bin', 'HOME': str(home),
           'LOCALAPPDATA': str(home / 'appdata'), 'FUSION_FAKEADB_STATE': str(device_dir), 'LC_ALL': 'C.UTF-8',
           'PYTHONDONTWRITEBYTECODE': '1', 'TMPDIR': str(work),
           # HOME is the scenario's; the reference still needs the user's own paramiko and lz4
           'PYTHONUSERBASE': site.getuserbase(),
           # the Go engine's conformance build also trusts the harness's key (a signed bundle variant)
           'FUSION_CONFORMANCE_SIGNERS': conformance_signer()}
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
            # the scenario's own requests, sent to the Go engine's protocol server
            bounded(wrap + [sys.executable, str(HERE / 'reference.py'), str(scenario_path), str(bundle),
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
                # (with "setup_backend": "python", the Python backend leaves them: a record it made, which the
                # Go command line then resumes)
                server = {} if go.get('setup_backend') == 'python' else {'FUSION_PROTOCOL_SERVER': str(engine)}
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
            # with "text" compared, the output lines, as the reference records what its entry says
            text = [json.dumps({'kind': 'text', 'line': line.rstrip()}, ensure_ascii=False)
                    for line in result.stdout.splitlines()] if 'text' in go.get('compare', []) else []
            observed.write_text(''.join(line + chr(10) for line in text), encoding='utf-8')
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
        if token:
            normalizer.fixed.append((token, '<TOKEN>'))
    host = [settled(normalizer.value(json.loads(line))) for line in observed.read_text(encoding='utf-8').splitlines()]
    adb = trace(device_dir, normalizer, scenario.get('random_gpt', False), token)
    content = [boot_content(device_dir, p, token) for p in scenario.get('boot_content', [])]
    # partitions whose final bytes are compared whole (a misc selection, a boot that must stay unchanged)
    content += [{'kind': 'partition', 'partition': p, 'sha256': hashlib.sha256(
        (device_dir / 'root/dev/block/by-name' / p).read_bytes()).hexdigest()} for p in scenario.get('partition_hash', [])]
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
        if not compare:
            BASELINES.mkdir(exist_ok=True)
            baseline.write_text('\n'.join(lines) + '\n', encoding='utf-8')
            return 'recorded', f'{len(lines)} observations'
    if not baseline.is_file():
        return 'failed', 'no baseline: record it with --reference'
    expected = baseline.read_text(encoding='utf-8').splitlines()
    if not reference:
        # differences the contract registers (section 9): the baseline text the Go engine replaces (in the
        # lines that contain line_contains, when given), a pattern masked on both sides where the Go
        # value is not fixed (the boot-content observation then compares what the masked bytes hold),
        # baseline observations the Go engine does not make (absent: the lines a pattern finds), or Go
        # observations the reference does not make (extra; checked on their own, e.g. image_extensions)
        for rule in json.loads(DIFFERENCES.read_text(encoding='utf-8')).get(name, []):
            if not re.fullmatch(r'D\d+', rule.get('contract', '')):
                raise ValueError(f'{name}: a difference must name its contract entry')
            if 'absent' in rule:
                pattern = re.compile(rule['absent'])
                expected = [line for line in expected if not pattern.search(line)]
                continue
            if 'extra' in rule:
                # with preceding: also the line right before an extra one when it matches (an upload's mkdir
                # of a parent folder whose text does not name the extra file)
                pattern = re.compile(rule['extra'])
                before = re.compile(rule['preceding']) if 'preceding' in rule else None
                kept = []
                for line in lines:
                    if not pattern.search(line):
                        kept.append(line)
                    elif before is not None and kept and before.search(kept[-1]):
                        kept.pop()
                lines = kept
                continue
            if 'pattern' in rule:
                pattern = re.compile(rule['pattern'])
                expected = [pattern.sub(rule['replacement'], line) for line in expected]
                lines = [pattern.sub(rule['replacement'], line) for line in lines]
                continue
            only = rule.get('line_contains')
            expected = [line.replace(rule['baseline'], rule['go']) if only is None or only in line else line
                        for line in expected]
    if compared and not reference:
        # a command-line scenario: the device traffic and the files, not the reference's protocol answers
        host_kinds = ('response', 'event', 'result', 'error', 'file', 'exit')

        def keep(line):
            kind = json.loads(line).get('kind')
            # device trace lines carry the adb command's kind (shell, push, pull, devices, ...)
            return kind in compared or 'adb' in compared and kind not in host_kinds
        expected, lines = [l for l in expected if keep(l)], [l for l in lines if keep(l)]
    if lines == expected:
        return 'same', f'{len(lines)} observations'
    for i, (a, b) in enumerate(zip(expected + [''] * len(lines), lines + [''] * len(expected))):
        if a != b:
            side = 'python' if reference else 'go'
            return 'different', f'first difference at observation {i + 1}:\n  baseline {a}\n  {side:8} {b}'
    return 'different', 'lengths differ'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('scenarios', nargs='*')
    parser.add_argument('--reference', action='store_true', help='run the Python reference and rewrite baselines')
    parser.add_argument('--compare', action='store_true',
                        help='with --reference: compare with the baselines instead of rewriting them')
    parser.add_argument('--work', type=Path, help='keep the runs here (default: a temporary directory)')
    parser.add_argument('--bundle', type=Path, help='an extracted bundle of make_bundle.py to reuse')
    args = parser.parse_args(argv)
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
                                         args.compare, engine, fakessh)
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
