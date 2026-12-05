#!/usr/bin/env python3
"""Test vectors for the Go engine, decided by the Python implementation it replaces.

    python3 installer/engine/vectors/generate.py sig [--release-index DIR] [--extension-catalog DIR]
    python3 installer/engine/vectors/generate.py --check

`sig` makes installer/engine/internal/sig/testdata/vectors.json: signatures made with ssh-keygen (OpenSSH
on this host) over valid, tampered, expired and malformed inputs, plus real signed release files when
given, and the outcome installer/backend/fusion_signature.py gives each one. The Go tests must reach the
same outcome for every vector. `--check` needs no ssh-keygen: it asks the Python implementation again
for every stored vector and fails if any outcome changed (run by tests/test_engine_vectors.py).
"""
import argparse
import base64
from datetime import datetime, timezone
import json
import os
import shutil
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile

TOP = Path(__file__).resolve().parents[3]
SIGNATURE = runpy.run_path(str(TOP / 'installer/backend/fusion_signature.py'))
SIG_VECTORS = TOP / 'installer/engine/internal/sig/testdata/vectors.json'
NOW = '2026-12-02T00:00:00Z'

# messages fusion_signature raises itself: a Go port must give the same text. Others (binascii, strptime)
# only have to be errors.
OWN_MESSAGES = ('Truncated SSH signature', 'Trailing data in SSH signature', 'Only ssh-ed25519',
                'Invalid Ed25519 key', 'Not an SSH signature', 'Invalid SSH signature encoding',
                'Unsupported SSH signature version', 'Invalid validity time', 'allowed signers line',
                'Signature is for another purpose', 'Unsupported signature hash', 'The signing key',
                'Signature does not match')


def same(stored, fresh):
    """Outcomes agree; an error Python raises from outside the ported module (exact: false) is compared
    as an error only, because its text changes between Python versions."""
    def loose(o):
        return {'error': None, 'exact': False} if 'error' in o and not o.get('exact') else o
    return loose(stored) == loose(fresh)


def outcome(message, armored, signers, namespace, now):
    when = datetime.fromisoformat(now.replace('Z', '+00:00'))
    try:
        return {'principal': SIGNATURE['verify'](message, armored, signers, namespace, now=when)}
    except ValueError as error:
        text = str(error)
        return {'error': text, 'exact': text.startswith(OWN_MESSAGES)}


def keygen(directory, name):
    path = Path(directory) / name
    subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', name, '-f', str(path)], check=True)
    return path, path.with_suffix('.pub').read_text().split()[1]


def sign(key, namespace, message, directory, extra=()):
    data = Path(directory) / 'message'
    data.write_bytes(message)
    sig = data.with_name('message.sig')
    sig.unlink(missing_ok=True)
    subprocess.run(['ssh-keygen', '-q', '-Y', 'sign', '-f', str(key), '-n', namespace, *extra, str(data)],
                   check=True, capture_output=True)
    return sig.read_text()


def reencode(armored, change):
    lines = armored.strip().splitlines()
    blob = bytearray(base64.b64decode(''.join(lines[1:-1])))
    blob = change(blob)
    body = base64.b64encode(bytes(blob)).decode()
    return '\n'.join([lines[0]] + [body[i:i + 70] for i in range(0, len(body), 70)] + [lines[-1]]) + '\n'


def public_blob(key32):
    def s(b):
        return len(b).to_bytes(4, 'big') + b
    return s(b'ssh-ed25519') + s(key32)


def sig_vectors(release_index=None, extension_catalog=None):
    vectors = []

    def add(name, message, armored, signers, namespace='mu300-fusion-bundle', now=NOW):
        vectors.append({'name': name, 'message': base64.b64encode(message).decode(), 'armored': armored,
                        'signers': signers, 'namespace': namespace, 'now': now,
                        'expect': outcome(message, armored, signers, namespace, now)})

    with tempfile.TemporaryDirectory() as td:
        a, a_pub = keygen(td, 'release')
        b, b_pub = keygen(td, 'stranger')
        msg = b'{"format": 2, "version": "fusion-1.2.0"}\n'
        ok = sign(a, 'mu300-fusion-bundle', msg, td)
        idx = sign(a, 'mu300-fusion-index', msg, td)
        sha256 = sign(a, 'mu300-fusion-bundle', msg, td, ('-O', 'hashalg=sha256'))
        other = sign(b, 'mu300-fusion-bundle', msg, td)
        plain = f'mu300-fusion ssh-ed25519 {a_pub}\n'
        scoped = f'mu300-fusion namespaces="mu300-fusion-bundle,mu300-fusion-index" ssh-ed25519 {a_pub}\n'

        add('valid', msg, ok, plain)
        add('valid scoped', msg, ok, scoped)
        add('valid sha256 hash', msg, sha256, plain)
        add('index namespace', msg, idx, scoped, 'mu300-fusion-index')
        add('signature for another purpose', msg, idx, plain)
        add('namespace not allowed for the key', msg, ok,
            f'mu300-fusion namespaces="mu300-fusion-index" ssh-ed25519 {a_pub}\n')
        add('tampered message', msg + b' ', ok, plain)
        add('unknown key', msg, other, plain)
        add('two keys, second matches', msg, other, plain + f'other ssh-ed25519 {b_pub}\n')
        add('principal list', msg, ok, f'"first,second" ssh-ed25519 {a_pub}\n')
        add('comments and blank lines', msg, ok, f'# release key\n\n   \n{plain}')
        add('crlf file', msg, ok, plain.replace('\n', '\r\n'))
        add('valid-after passed', msg, ok, f'mu300-fusion valid-after="20261201" ssh-ed25519 {a_pub}\n')
        add('valid-after in the future', msg, ok, f'mu300-fusion valid-after="20261203" ssh-ed25519 {a_pub}\n')
        add('valid-after same day with time', msg, ok,
            f'mu300-fusion valid-after="202612020001" ssh-ed25519 {a_pub}\n')
        add('valid-before passed', msg, ok, f'mu300-fusion valid-before="20261201" ssh-ed25519 {a_pub}\n')
        add('valid-before end of day', msg, ok, f'mu300-fusion valid-before="20261202" ssh-ed25519 {a_pub}\n',
            now='2026-12-02T23:59:59Z')
        add('valid-before ten digits', msg, ok, f'mu300-fusion valid-before="2026120200" ssh-ed25519 {a_pub}\n',
            now='2026-12-02T00:00:01Z')
        add('valid-before seconds', msg, ok, f'mu300-fusion valid-before="20261202000000" ssh-ed25519 {a_pub}\n',
            now='2026-12-02T00:00:01Z')
        add('invalid validity text', msg, ok, f'mu300-fusion valid-after="2026-12-01" ssh-ed25519 {a_pub}\n')
        add('invalid calendar date', msg, ok, f'mu300-fusion valid-after="20261301" ssh-ed25519 {a_pub}\n')
        add('unquoted option values', msg, ok,
            f'mu300-fusion namespaces=mu300-fusion-bundle,valid-after=20261201 ssh-ed25519 {a_pub}\n')
        add('options with a space', msg, ok,
            f'mu300-fusion namespaces="mu300-fusion-bundle" valid-after="20261201" ssh-ed25519 {a_pub}\n')
        add('repeated option', msg, ok,
            f'mu300-fusion namespaces="a",namespaces="b" ssh-ed25519 {a_pub}\n')
        add('empty option name', msg, ok, f'mu300-fusion =x ssh-ed25519 {a_pub}\n')
        add('option not separated by a comma', msg, ok,
            f'mu300-fusion namespaces="mu300-fusion-bundle"x ssh-ed25519 {a_pub}\n')
        add('unterminated quote in a field', msg, ok, f'mu300-fusion namespaces="x ssh-ed25519 {a_pub}\n')
        add('rsa key', msg, ok, f'mu300-fusion ssh-rsa {a_pub}\n')
        add('missing key', msg, ok, 'mu300-fusion ssh-ed25519\n')
        add('bad key base64', msg, ok, 'mu300-fusion ssh-ed25519 AAAA@@\n')
        add('key blob of another type', msg, ok,
            'mu300-fusion ssh-ed25519 ' + base64.b64encode(
                (7).to_bytes(4, 'big') + b'ssh-rsa' + (32).to_bytes(4, 'big') + bytes(32)).decode() + '\n')
        add('short key', msg, ok, 'mu300-fusion ssh-ed25519 ' + base64.b64encode(
            (11).to_bytes(4, 'big') + b'ssh-ed25519' + (31).to_bytes(4, 'big') + bytes(31)).decode() + '\n')
        add('not armored', msg, 'garbage', plain)
        add('armor with nothing inside', msg, '-----BEGIN SSH SIGNATURE-----\n-----END SSH SIGNATURE-----\n', plain)
        add('bad base64 body', msg, '-----BEGIN SSH SIGNATURE-----\n@@@\n-----END SSH SIGNATURE-----\n', plain)
        add('wrong magic, short', msg, reencode(ok, lambda b: bytearray(b'XXXXXX')), plain)
        add('wrong magic', msg, reencode(ok, lambda b: bytearray(b'XSHSIG') + b[6:]), plain)
        add('wrong version', msg, reencode(ok, lambda b: b[:9] + bytearray([2]) + b[10:]), plain)
        add('truncated', msg, reencode(ok, lambda b: b[:-5]), plain)
        add('trailing data', msg, reencode(ok, lambda b: b + b'\0'), plain)
        add('flipped signature byte', msg, reencode(ok, lambda b: b[:-1] + bytearray([b[-1] ^ 1])), plain)
        add('signature s too large', msg, reencode(ok, lambda b: b[:-1] + bytearray([0xff])), plain)
        add('whitespace around armor', msg, '\n\n  ' + ok.replace('\n', '  \n') + '\n\n', plain)

        # crafted public keys: the signature names the key, the signers file allows it, verification must fail
        for label, key32 in (('non-canonical y', (2 ** 255 - 19 + 1).to_bytes(32, 'little')),
                             ('x zero with sign bit', (1 | 1 << 255).to_bytes(32, 'little')),
                             ('not on the curve', bytes([2]) + bytes(31))):
            blob = public_blob(key32)
            forged = reencode(ok, lambda b, blob=blob: b[:10] + bytearray(len(blob).to_bytes(4, 'big') + blob)
                              + b[10 + 4 + int.from_bytes(b[10:14], 'big'):])
            add('crafted key: ' + label, msg, forged,
                'mu300-fusion ssh-ed25519 ' + base64.b64encode(blob).decode() + '\n')

    signers = (TOP / 'installer/backend/fusion-signers').read_text(encoding='utf-8')
    for directory, file, namespace in ((release_index, 'fusion-index.json', 'mu300-fusion-index'),
                                       (extension_catalog, 'fusion-extensions.json', 'mu300-fusion-extensions')):
        if directory:
            data = (Path(directory) / file).read_bytes()
            armored = (Path(directory) / (file + '.sig')).read_text()
            add('release: ' + file, data, armored, signers, namespace)
            add('release: ' + file + ' as bundle', data, armored, signers, 'mu300-fusion-bundle')
            add('release: ' + file + ' tampered', data + b' ', armored, signers, namespace)
    return vectors


MODELS = runpy.run_path(str(TOP / 'installer/backend/model_compat.py'))
PROFILE_VECTORS = TOP / 'installer/engine/internal/profile/testdata/vectors.json'
PROFILE_MODELS = ['MU300', 'mu300', 'F50', 'F50 PRO', 'F50PRO', 'F50-Pro', 'F50 PRO X', 'MU3356', 'MU5358',
                  'MU5358D', 'MU5358E', 'MU5358F', 'U30PRO', 'U30 Pro', 'U30 Air', 'U30Air', 'u30_air', 'MU5352',
                  'M3', 'MU3351', 'V50', 'ZTE', '', '  MU5352 ', 'MU3351\nV50', 'U30\x1cAir']
PROFILE_BOARDS = ['', 'MU5352', 'V50', 'MU3351', 'U30Air', 'ums9620_2h10_feimao', 'MU3356', 'P720S11']
PROFILE_PLATFORMS = ['ums9620', 'ums9632', '', ' ums9620\x1f']
PROFILE_EXPECTED = ['mu300-family', 'u30pro', 'f50pro']


def product(model, board, platform):
    try:
        return {'product': MODELS['fusion_profile'](
            {'ro.product.model': model, 'ro.product.device': board, 'ro.board.platform': platform})}
    except ValueError as error:
        return {'error': str(error)}


def profile_vectors():
    android = [[m, b, p, e, *MODELS['mu300_android'](m, b, p, e)]
               for m in PROFILE_MODELS for b in PROFILE_BOARDS for p in PROFILE_PLATFORMS for e in PROFILE_EXPECTED]
    products = [[m, b, p, product(m, b, p)]
                for m in PROFILE_MODELS for b in PROFILE_BOARDS for p in PROFILE_PLATFORMS]
    return {'android': android, 'products': products}


def write_profile(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ['{"source": "installer/engine/vectors/generate.py",', ' "android": [']
    lines += ['  ' + json.dumps(v, ensure_ascii=False) + ',' for v in data['android']]
    lines[-1] = lines[-1].rstrip(',')
    lines += [' ],', ' "products": [']
    lines += ['  ' + json.dumps(v, ensure_ascii=False) + ',' for v in data['products']]
    lines[-1] = lines[-1].rstrip(',')
    lines += [' ]}']
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8', newline='\n')
    print(f'{path}: {len(data["android"])} android and {len(data["products"])} product vectors')


def check_profile():
    stored = json.loads(PROFILE_VECTORS.read_text(encoding='utf-8'))
    fresh = profile_vectors()
    changed = [v for kind in ('android', 'products') for v, w in zip(stored[kind], fresh[kind]) if v != w]
    if len(stored['android']) != len(fresh['android']) or len(stored['products']) != len(fresh['products']):
        changed.append('the vector inputs changed')
    for v in changed[:10]:
        print(f'changed: {v}', file=sys.stderr)
    print(f'{PROFILE_VECTORS.name}: {len(stored["android"]) + len(stored["products"])} vectors, {len(changed)} changed')
    return 1 if changed else 0


COMPONENTS = runpy.run_path(str(TOP / 'installer/backend/fusion_components.py'))
BUNDLE_DIR = TOP / 'installer/engine/internal/bundle/testdata'
BUNDLE_VECTORS = BUNDLE_DIR / 'vectors.json'


def synthetic_bundle(directory):
    """A small, deterministic format 2 bundle: shared, platform and product files and rootfs parts."""
    import hashlib
    import random
    rng = random.Random(20261202)
    components = {}

    def blob(size):
        data = bytes(rng.getrandbits(8) for _ in range(size))
        sha = hashlib.sha256(data).hexdigest()
        components[sha] = data
        return sha
    shared = [blob(n) for n in (0, 17, 300, 4096)]
    payloads = {}
    head, tail = blob(10), blob(18)
    for profile in ('mu300', 'u30pro', 'f50pro'):
        own = blob(129)
        part = blob(1000)
        files = [{'path': 'Fusion-Install.py', 'sha256': shared[1], 'mode': 0o755},
                 {'path': 'desktop/installer.py', 'sha256': shared[2], 'mode': 0o644},
                 {'path': 'tools/empty', 'sha256': shared[0], 'mode': 0o644},
                 {'path': 'desktop/manifest.json', 'sha256': own, 'mode': 0o644},
                 {'path': 'docs/données.txt', 'sha256': shared[3], 'mode': 0o644}]
        parts = [head, shared[3], part, tail]
        whole = b''.join(components[p] for p in parts)
        payloads[profile] = {'kernel_release': '6.18.54' + ('' if profile == 'mu300' else '-u30pro-p1'),
                             'image_version': f'{profile}-fusion-1.2.0-test', 'files': files,
                             'rootfs': {'sha256': hashlib.sha256(whole).hexdigest(), 'bytes': len(whole),
                                        'parts': parts}}
    catalog = {'format': 2, 'version': 'fusion-1.2.0-test', 'source_commit': 'ab' * 20,
               'components': {k: {'bytes': len(v)} for k, v in sorted(components.items())},
               'payloads': payloads}
    root = Path(directory)
    (root / 'components').mkdir(parents=True, exist_ok=True)
    for sha, data in components.items():
        (root / 'components' / sha).write_bytes(data)
    (root / 'fusion-bundle.json').write_text(json.dumps(catalog, indent=1) + '\n', encoding='utf-8', newline='\n')
    return catalog


def catalog_outcome(text):
    try:
        catalog = COMPONENTS['check_catalog'](json.loads(text))
        return {'identities': {p: COMPONENTS['identity'](catalog, p) for p in ('mu300', 'u30pro', 'f50pro')}}
    except Exception as error:  # noqa: BLE001 - the vector records what Python does, whatever it raises
        return {'error': str(error), 'exact': type(error) is ValueError}


def bundle_vectors():
    import copy
    base = synthetic_bundle(BUNDLE_DIR / 'bundle')
    G = 1 << 30
    cases = []

    def case(name, change=None, text=None):
        if text is None:
            c = copy.deepcopy(base)
            change(c)
            text = json.dumps(c)
        cases.append({'name': name, 'catalog': text, 'expect': catalog_outcome(text)})

    def files(c, profile='mu300'):
        return c['payloads'][profile]['files']

    def path(value, profile='mu300', index=0):
        return lambda c: files(c, profile)[index].update(path=value)

    def setp(*keys, value=None, remove=False):
        def change(c):
            o = c
            for k in keys[:-1]:
                o = o[k]
            if remove:
                o.pop(keys[-1])
            else:
                o[keys[-1]] = value
        return change

    case('valid', lambda c: None)
    case('format 2.0 is 2', setp('format', value=2.0))
    case('format 3', setp('format', value=3))
    case('format string', setp('format', value='2'))
    case('format true', setp('format', value=True))
    case('no format', setp('format', remove=True))
    case('version not a string', setp('version', value=12))
    case('short source commit', setp('source_commit', value='ab' * 19))
    case('upper-case source commit', setp('source_commit', value='AB' * 20))
    case('source commit not a string', setp('source_commit', value=5))
    case('no source commit', setp('source_commit', remove=True))
    case('components a list', setp('components', value=[]))
    case('component key upper case', lambda c: c['components'].update(
        {k.upper(): c['components'].pop(k) for k in list(c['components'])[:1]}))
    first = next(iter(base['components']))
    case('component bytes float', setp('components', first, 'bytes', value=float(base['components'][first]['bytes'])))
    case('component bytes negative', setp('components', first, 'bytes', value=-1))
    case('component bytes bool', setp('components', first, 'bytes', value=True))
    case('component bytes too big', setp('components', first, 'bytes', value=16 * G + 1))
    case('component value a list', setp('components', first, value=[1]))
    case('payloads missing a product', setp('payloads', 'f50pro', remove=True))
    case('payloads with an extra product', setp('payloads', 'v50', value={}))
    case('payloads a list', setp('payloads', value=['mu300', 'u30pro', 'f50pro']))
    case('product a list', setp('payloads', 'u30pro', value=[]))
    case('empty kernel release', setp('payloads', 'mu300', 'kernel_release', value=''))
    case('image version a number', setp('payloads', 'mu300', 'image_version', value=1))
    case('no files', setp('payloads', 'mu300', 'files', value=[]))
    case('files an object', setp('payloads', 'mu300', 'files', value={}))
    case('rootfs a list', setp('payloads', 'mu300', 'rootfs', value=[]))
    case('file entry a string', lambda c: files(c).append('x'))
    case('mode 0600', lambda c: files(c)[0].update(mode=0o600))
    case('mode as text', lambda c: files(c)[0].update(mode='420'))
    case('mode 420.0', lambda c: files(c)[1].update(mode=420.0))
    case('mode true', lambda c: files(c)[0].update(mode=True))
    case('no mode', lambda c: files(c)[0].pop('mode'))
    for value in ('/abs', 'a//b', 'a/', './a', 'a/./b', 'a/../b', '..', 'a\\b', 'a:b', 'a?b', 'a*b',
                  'CON', 'con.txt', 'nul ', 'com1', 'COM¹', 'lpt9.log', 'aux .txt', 'conin$', 'CONOUT$.x',
                  'com0', 'console', 'file.', 'file ', 'a\x01b', 'a\x1fb', '', 123, None, ['a'],
                  'docs/x y', 'ok/sub dir/file'):
        case(f'path {value!r}', path(value))
    case('path "." accepted by pathlib', path('.'))
    case('duplicate path', path('desktop/installer.py'))
    case('duplicate path by case', path('DESKTOP/INSTALLER.PY'))
    case('duplicate path by case folding', lambda c: (files(c)[0].update(path='straße'),
                                                       files(c)[1].update(path='STRASSE')))
    case('files list the rootfs archive', path('payload/mu300-openwrt.tar.gz'))
    case('files list the rootfs archive in capitals', path('PAYLOAD/MU300-OPENWRT.TAR.GZ'))
    case('unknown component', lambda c: files(c)[0].update(sha256='0' * 64))
    case('component sha a number', lambda c: files(c)[0].update(sha256=5))
    case('component sha a list', lambda c: files(c)[0].update(sha256=['x']))
    case('no rootfs sha', setp('payloads', 'mu300', 'rootfs', 'sha256', remove=True))
    case('rootfs sha upper case', lambda c: c['payloads']['mu300']['rootfs'].update(
        sha256=c['payloads']['mu300']['rootfs']['sha256'].upper()))
    case('rootfs sha a number', setp('payloads', 'mu300', 'rootfs', 'sha256', value=7))
    case('rootfs bytes float', lambda c: c['payloads']['mu300']['rootfs'].update(
        bytes=float(c['payloads']['mu300']['rootfs']['bytes'])))
    case('rootfs bytes off by one', lambda c: c['payloads']['mu300']['rootfs'].update(
        bytes=c['payloads']['mu300']['rootfs']['bytes'] + 1))
    case('rootfs parts empty', setp('payloads', 'mu300', 'rootfs', 'parts', value=[]))
    case('rootfs parts unknown', lambda c: c['payloads']['mu300']['rootfs']['parts'].append('1' * 64))
    case('rootfs part a number', lambda c: c['payloads']['mu300']['rootfs']['parts'].append(3))
    case('rootfs part a list', lambda c: c['payloads']['mu300']['rootfs']['parts'].append([3]))
    case('rootfs mode ignored', setp('payloads', 'mu300', 'rootfs', 'mode', value=0o600))
    case('rootfs path ignored', setp('payloads', 'mu300', 'rootfs', 'path', value='/etc/passwd'))

    def oversized(c):
        big = ['%064x' % i for i in range(1, 6)]
        for sha in big:
            c['components'][sha] = {'bytes': 16 * G}
        files(c).extend({'path': f'big/{i}', 'sha256': sha, 'mode': 0o644} for i, sha in enumerate(big))
    case('product over 64 GiB', oversized)
    case('extra keys are kept in the identity', lambda c: (files(c)[0].update(note='kept'),
                                                          c['payloads']['mu300']['rootfs'].update(extra=[1, 2.5])))

    def reorder(c):
        c['payloads'] = {k: c['payloads'][k] for k in ('f50pro', 'u30pro', 'mu300')}
        c['payloads']['u30pro']['image_version'] = ''
        c['payloads']['mu300']['kernel_release'] = ''
    case('first invalid product in document order', reorder)
    text = json.dumps(base)
    case('duplicate key: last value wins', text=text.replace('"format": 2', '"format": 2, "format": 3', 1))
    case('duplicate key: last valid value wins', text=text.replace('"format": 2', '"format": 3, "format": 2', 1))
    case('not an object', text='[]')
    tree = compose_tree(base)
    return {'cases': cases, 'compose': tree}


def compose_tree(catalog):
    import hashlib
    tree = {}
    for profile in ('mu300', 'u30pro', 'f50pro'):
        with tempfile.TemporaryDirectory() as td:
            def open_member(name, limit):
                path = BUNDLE_DIR / 'bundle' / name
                if path.stat().st_size > limit:
                    raise ValueError('too large')
                return path.open('rb')
            staging = Path(td) / 'out'
            staging.mkdir()
            COMPONENTS['compose'](open_member, COMPONENTS['check_catalog'](catalog), profile, staging)
            tree[profile] = sorted([p.relative_to(staging).as_posix(), hashlib.sha256(p.read_bytes()).hexdigest()]
                                   for p in staging.rglob('*') if p.is_file())
    return tree


def write_bundle(data):
    BUNDLE_VECTORS.write_text(json.dumps({'source': 'installer/engine/vectors/generate.py', **data}, indent=1,
                                         ensure_ascii=False) + '\n', encoding='utf-8', newline='\n')
    print(f'{BUNDLE_VECTORS}: {len(data["cases"])} catalog cases, compose trees for {len(data["compose"])} products')


def check_bundle():
    stored = json.loads(BUNDLE_VECTORS.read_text(encoding='utf-8'))
    changed = [c['name'] for c in stored['cases'] if not same(c['expect'], catalog_outcome(c['catalog']))]
    catalog = json.loads((BUNDLE_DIR / 'bundle' / 'fusion-bundle.json').read_text(encoding='utf-8'))
    if compose_tree(catalog) != stored['compose']:
        changed.append('compose trees')
    for name in changed:
        print(f'changed: {name}', file=sys.stderr)
    print(f'{BUNDLE_VECTORS.name}: {len(stored["cases"])} cases, {len(changed)} changed')
    return 1 if changed else 0


BOOT = runpy.run_path(str(TOP / 'installer/runtime/boot-codec/boot.py'))
BOOT_DIR = TOP / 'installer/engine/internal/boot/testdata'
BOOT_VECTORS = BOOT_DIR / 'vectors.json'


def xorshift(seed, size):
    """Deterministic test bytes; internal/boot's tests implement the same generator."""
    x = seed & 0xffffffff or 1
    out = bytearray(size)
    for i in range(size):
        x ^= (x << 13) & 0xffffffff
        x ^= x >> 17
        x ^= (x << 5) & 0xffffffff
        out[i] = x & 0xff
    return bytes(out)


def materialize(spec):
    if spec['kind'] == 'xorshift':
        return xorshift(spec['seed'], spec['size'])
    if spec['kind'] == 'repeat':
        return bytes.fromhex(spec['hex']) * spec['count']
    if spec['kind'] == 'hex':
        return bytes.fromhex(spec['hex'])
    raise ValueError(spec)


def boot_outcome(fn):
    import hashlib
    try:
        value = fn()
    except Exception as error:  # noqa: BLE001 - the vector records what Python does, whatever it raises
        return {'error': str(error), 'exact': type(error) is ValueError}
    if isinstance(value, (bytes, bytearray)):
        return {'sha256': hashlib.sha256(value).hexdigest(), 'bytes': len(value)}
    return {'value': value}


def lz4_vectors():
    import lz4.block
    vectors = []

    def add(name, block):
        vectors.append({'name': name, 'block': block.hex(),
                        'expect': boot_outcome(lambda: BOOT['block_decode_python'](block))})
    for seed, size in ((1, 0), (2, 1), (3, 14), (4, 15), (5, 16), (6, 270), (7, 4096), (8, 70000)):
        add(f'compressed random {size}', lz4.block.compress(xorshift(seed, size), store_size=False))
    for label, data in (('runs', b'a' * 300 + b'b' * 20 + b'a' * 300),
                        ('periodic', bytes(range(7)) * 1000), ('text', b'loglevel=5 console=ttyS1 ' * 64),
                        ('long match', b'x' * 70000), ('mixed', xorshift(9, 500) * 20 + b'\0' * 5000)):
        add('compressed ' + label, lz4.block.compress(data, store_size=False))
    add('empty', b'')
    add('literals only', bytes([0x30]) + b'abc')
    add('literal length 15', bytes([0xf0, 0x00]) + b'a' * 15)
    add('literal length 270', bytes([0xf0, 0xff, 0x00]) + b'a' * 270)
    add('literal length extension missing', bytes([0xf0]))
    add('literal length extension cut', bytes([0xf0, 0xff]))
    add('truncated literals', bytes([0x50]) + b'abc')
    add('zero offset', bytes([0x10]) + b'a' + bytes([0, 0]))
    add('offset beyond output', bytes([0x10]) + b'a' + bytes([2, 0]))
    add('overlapping match offset 1', bytes([0x1f]) + b'a' + bytes([1, 0, 200]))
    add('overlapping match offset 3', bytes([0x32]) + b'abc' + bytes([3, 0]))
    add('offset with one byte left', bytes([0x23]) + b'ab' + bytes([2]))
    add('match length extension missing', bytes([0x1f]) + b'a' + bytes([1, 0]))
    add('two sequences', bytes([0x21]) + b'ab' + bytes([2, 0]) + bytes([0x30]) + b'xyz')
    add('oversized output', bytes([0x1f]) + b'a' + bytes([1, 0]) + b'\xff' * 32900 + b'\x00')
    return vectors


def overlay_cases():
    return [
        {'name': 'empty overlay', 'files': []},
        {'name': 'one file', 'files': [{'name': 'init', 'data': {'kind': 'hex', 'hex': '23212f62696e2f73680a'},
                                        'mode': 0o100755}]},
        {'name': 'nested directories', 'files': [
            {'name': 'etc/mu300-model', 'data': {'kind': 'hex', 'hex': '75333070726f0a'}, 'mode': 0o100644},
            {'name': 'android/lib64/libc.so', 'data': {'kind': 'xorshift', 'seed': 11, 'size': 3001}, 'mode': 0o100644},
            {'name': 'a/b/c/d', 'data': {'kind': 'hex', 'hex': ''}, 'mode': 0o100600},
            {'name': 'android/bin/x', 'data': {'kind': 'xorshift', 'seed': 12, 'size': 14}, 'mode': 0o100755}]},
        {'name': 'unicode name and 15-byte record', 'files': [
            {'name': 'données/é', 'data': {'kind': 'xorshift', 'seed': 13, 'size': 15}, 'mode': 0o100644}]},
        {'name': 'over 8 MiB, two blocks', 'files': [
            {'name': 'big', 'data': {'kind': 'repeat', 'hex': xorshift(14, 251).hex(), 'count': 33424}, 'mode': 0o100644}]},
    ]


def overlay_input(case):
    return {f['name']: (materialize(f['data']), f['mode']) for f in case['files']}


def cpio_entries(data):
    import hashlib
    return [[name, hashlib.sha256(content).hexdigest(), mode] for name, content, mode in BOOT['entries'](data)]


def cpio_vectors():
    vectors = []

    def add(name, data):
        vectors.append({'name': name, 'data': data.hex(), 'expect': boot_outcome(lambda: cpio_entries(data))})
    raw = next(BOOT['archives'](BOOT['overlay'](overlay_input(overlay_cases()[2]))))
    add('overlay archive', raw)
    add('two archives with aligned NUL padding', raw + bytes(12) + raw)
    add('second archive not 4-byte aligned', raw + bytes(13) + raw)
    add('070702 magic', raw.replace(b'070701', b'070702', 1))
    add('empty stream', b'')
    add('only padding', b'\0' * 64)
    for label, field in (('spaces', b'  0001ed'), ('underscore', b'0000_1ed'), ('0x prefix', b'0x0041ed'),
                         ('plus sign', b'+00041ed'), ('upper case', b'000041ED'), ('bad digit', b'000041eg'),
                         ('double underscore', b'00__41ed'), ('trailing underscore', b'000041e_')):
        add('mode field ' + label, raw[:14] + field + raw[22:])
    add('bad magic', b'070703' + raw[6:])
    add('short header', raw[:100])
    namesize_at = 6 + 11 * 8
    add('name without NUL', raw[:namesize_at] + b'%08x' % 3 + raw[namesize_at + 8:])
    add('name size zero', raw[:namesize_at] + b'00000000' + raw[namesize_at + 8:])
    add('truncated file data', raw[:300])
    add('invalid utf-8 name', raw[:110] + b'\xff' + raw[111:])
    return vectors


def archive_vectors():
    import hashlib
    vectors = []

    def add(name, ram):
        def run():
            return [hashlib.sha256(a).hexdigest() for a in BOOT['archives'](ram)]
        vectors.append({'name': name, 'ram': ram.hex(), 'expect': boot_outcome(run)})
    one = BOOT['overlay'](overlay_input(overlay_cases()[1]))
    two = BOOT['overlay'](overlay_input(overlay_cases()[3]))
    add('one frame', one)
    add('two frames', one + two)
    add('zero block ends a frame', one + b'\0\0\0\0' + two)
    add('not lz4 legacy', b'\x1f\x8b\x08\x00')
    add('truncated block header', one + b'\x01\x00')
    add('block size beyond data', one[:4] + b'\xff\x00\x00\x00' + one[8:])
    add('block size over 9 MiB', one[:4] + (9 << 20 | 1).to_bytes(4, 'little'))
    add('empty frame', bytes(BOOT['MAGIC']))
    return vectors


def avb_tail(payload, size, avb):
    """payload, then the AVB metadata at the next 4 KiB boundary, zeros and the AVB footer: a partition."""
    import struct
    payload = payload + bytes(-len(payload) % 4096)
    end = len(payload)
    footer = b'AVBf' + struct.pack('>II', 1, 0) + struct.pack('>QQQ', end, end, len(avb))
    footer += bytes(64 - len(footer))
    return payload + avb + bytes(size - 64 - end - len(avb)) + footer


def android_v4(size, kernel, ram, cmdline=b'console=ttyS1 androidboot.hardware=ums9620', header_size=1584,
               version=4, signature=4096, avb_seed=21):
    import struct
    header = bytearray(4096)
    header[:8] = b'ANDROID!'
    struct.pack_into('<IIII', header, 8, len(kernel), len(ram), 0x16000000, header_size)
    struct.pack_into('<I', header, 40, version)
    header[44:44 + len(cmdline)] = cmdline
    struct.pack_into('<I', header, 1580, signature)
    body = bytes(header) + kernel + bytes(-len(kernel) % 4096) + ram
    return avb_tail(body, size, xorshift(avb_seed, 2112))


def vendor_v4(size, ram, cmdline=b'console=ttyS1 earlycon', dtb=None, config=b'androidboot.slot_suffix=_a\n',
              count=1, avb_seed=22):
    import struct
    dtb = dtb if dtb is not None else xorshift(23, 9000)
    header = bytearray(4096)
    header[:8] = b'VNDRBOOT'
    struct.pack_into('<II', header, 8, 4, 4096)
    struct.pack_into('<I', header, 24, len(ram))
    header[28:28 + len(cmdline)] = cmdline
    struct.pack_into('<I', header, 2100, len(dtb))
    struct.pack_into('<4I', header, 2112, 108, count, 108, len(config))
    table = struct.pack('<II', len(ram), 0) + struct.pack('<I', 1) + b'default'.ljust(32, b'\0') + bytes(64)
    body = (bytes(header) + ram + bytes(-len(ram) % 4096) + dtb + bytes(-len(dtb) % 4096) + table
            + bytes(-len(table) % 4096) + config)
    return avb_tail(body, size, xorshift(avb_seed, 1088))


def store_gz(name, data):
    import gzip
    path = BOOT_DIR / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(data, compresslevel=9, mtime=0))


def load_gz(name):
    import gzip
    return gzip.decompress((BOOT_DIR / name).read_bytes())


def image_fixtures():
    """The stored templates (testdata/*.img.gz); written by `boot`, read back by --check."""
    old_ram = BOOT['overlay']({'init': (b'android init\n', 0o100755)})
    return {
        'generic-template.img.gz': android_v4(64 << 20, xorshift(31, 20000), old_ram),
        'generic-template-v3.img.gz': android_v4(64 << 20, xorshift(31, 20000), old_ram, version=3),
        'native-boot.img.gz': android_v4(4 << 20, xorshift(32, 30000), old_ram, cmdline=b'console=ttyS1'),
        'native-init-boot.img.gz': android_v4(1 << 20, b'', BOOT['overlay']({})),
        'native-init-boot-kernel.img.gz': android_v4(1 << 20, b'k' * 10, BOOT['overlay']({})),
        'native-vendor-boot.img.gz': vendor_v4(4 << 20, old_ram),
        'native-vendor-boot-owned.img.gz': vendor_v4(4 << 20, old_ram, cmdline=(
            b'console=ttyS1 u30pro_sim_mux.layout=old f50pro_external_power_only=1 earlycon')),
        'native-vendor-boot-two-tables.img.gz': vendor_v4(4 << 20, old_ram, count=2),
    }


def payload_spec(kernel_seed, kernel_size, files):
    return {'kernel': {'kind': 'xorshift', 'seed': kernel_seed, 'size': kernel_size}, 'files': files}


def generic_payload_of(spec):
    ram = BOOT['overlay']({f['name']: (materialize(f['data']), f['mode']) for f in spec['files']})
    return BOOT['generic_payload'](materialize(spec['kernel']), ram)


def image_vectors(templates):
    import hashlib
    android_files = [
        {'name': 'init', 'data': {'kind': 'hex', 'hex': '23212f62696e2f73680a'}, 'mode': 0o100755},
        {'name': 'android/lib64/libc.so', 'data': {'kind': 'xorshift', 'seed': 41, 'size': 5000}, 'mode': 0o100644},
        {'name': 'android/bin/linker64', 'data': {'kind': 'xorshift', 'seed': 42, 'size': 777}, 'mode': 0o100755}]
    marker = lambda text, mode=0o100644: {'name': 'etc/mu300-model', 'data': {'kind': 'hex', 'hex': text.encode().hex()},
                                          'mode': mode}
    payloads = {
        'plain': payload_spec(51, 60000, android_files),
        'u30pro marker': payload_spec(52, 60000, android_files + [marker('u30pro\n')]),
        'f50pro marker': payload_spec(53, 60000, android_files + [marker(' f50pro ')]),
        'bad marker': payload_spec(54, 60000, android_files + [marker('v50')]),
        'marker not a file': payload_spec(55, 60000, android_files + [marker('f50pro', 0o040755)]),
    }
    extra = BOOT['overlay']({'android/extra/runtime.so': (xorshift(61, 2000), 0o100644)})
    generic = []

    def wanted(name):
        return name.startswith('android/') or name == 'etc/mu300-model'

    def describe(image):
        found = BOOT['metadata'](image, 'mu300', wanted)
        return {k: [hashlib.sha256(v[0]).hexdigest(), v[1]] for k, v in sorted(found.items())}
    for label, spec in payloads.items():
        for with_extra in (False, True):
            def run(spec=spec, with_extra=with_extra):
                image = BOOT['generic_image'](templates['generic-template.img.gz'], generic_payload_of(spec),
                                              extra if with_extra else b'')
                return {'sha256': hashlib.sha256(image).hexdigest(), 'layout': list(BOOT['layout'](image, 'mu300')),
                        'metadata': describe(image)}
            generic.append({'name': label + (' + runtime segment' if with_extra else ''), 'payload': spec,
                            'extra': with_extra, 'template': 'generic-template.img.gz', 'expect': boot_outcome(run)})
    generic.append({'name': 'template not v4', 'payload': payloads['plain'], 'extra': False,
                    'template': 'generic-template-v3.img.gz',
                    'expect': boot_outcome(lambda: BOOT['generic_image'](templates['generic-template-v3.img.gz'],
                                                                         generic_payload_of(payloads['plain'])))})
    generic.append({'name': 'native template is not 64 MiB', 'payload': payloads['plain'], 'extra': False,
                    'template': 'native-boot.img.gz',
                    'expect': boot_outcome(lambda: BOOT['generic_image'](templates['native-boot.img.gz'],
                                                                         generic_payload_of(payloads['plain'])))})
    big = {'kernel': {'kind': 'repeat', 'hex': '5a', 'count': (48 << 20) - 7000}, 'files': android_files}
    generic.append({'name': 'too large for the space before diagnostics', 'payload': big, 'extra': False,
                    'template': 'generic-template.img.gz',
                    'expect': boot_outcome(lambda: BOOT['generic_image'](templates['generic-template.img.gz'],
                                                                         generic_payload_of(big)))})
    native = []
    sets = {'standard': {'boot': 'native-boot.img.gz', 'vendor_boot': 'native-vendor-boot.img.gz',
                         'init_boot': 'native-init-boot.img.gz'},
            'owned vendor tokens': {'boot': 'native-boot.img.gz', 'vendor_boot': 'native-vendor-boot-owned.img.gz',
                                    'init_boot': 'native-init-boot.img.gz'},
            'init_boot with a kernel': {'boot': 'native-boot.img.gz', 'vendor_boot': 'native-vendor-boot.img.gz',
                                        'init_boot': 'native-init-boot-kernel.img.gz'},
            'two vendor ramdisk tables': {'boot': 'native-boot.img.gz',
                                          'vendor_boot': 'native-vendor-boot-two-tables.img.gz',
                                          'init_boot': 'native-init-boot.img.gz'}}
    for set_name, names in sets.items():
        for label in ('plain', 'u30pro marker', 'f50pro marker', 'bad marker', 'marker not a file'):
            canonical = BOOT['generic_image'](templates['generic-template.img.gz'], generic_payload_of(payloads[label]))
            chosen = {k: templates[v] for k, v in names.items()}
            for container in ('boot', 'vendor_boot', 'init_boot'):
                native.append({'name': f'{set_name}, {label}: {container}', 'templates': names, 'payload': payloads[label],
                               'container': container,
                               'expect': boot_outcome(lambda c=container, t=chosen, i=canonical:
                                                      BOOT['native_image'](i, t, c))})
    return {'generic': generic, 'native': native}


def boot_vectors():
    templates = image_fixtures()
    for name, data in templates.items():
        store_gz(name, data)
    stored = {name: load_gz(name) for name in templates}
    cases = overlay_cases()
    import hashlib
    overlays = [{'name': c['name'], 'files': c['files'],
                 'expect': boot_outcome(lambda c=c: BOOT['overlay'](overlay_input(c)))} for c in cases]
    return {'lz4': lz4_vectors(), 'overlay': overlays, 'cpio': cpio_vectors(), 'archives': archive_vectors(),
            **image_vectors(stored)}


def write_boot(data):
    BOOT_VECTORS.write_text(json.dumps({'source': 'installer/engine/vectors/generate.py', **data}, indent=1,
                                       ensure_ascii=False) + '\n', encoding='utf-8', newline='\n')
    print(f'{BOOT_VECTORS}: ' + ', '.join(f'{len(v)} {k}' for k, v in data.items()))


def check_boot():
    stored = json.loads(BOOT_VECTORS.read_text(encoding='utf-8'))
    fixtures = image_fixtures()
    changed = [name for name, data in fixtures.items() if load_gz(name) != data]
    templates = {name: load_gz(name) for name in fixtures}
    fresh = {'lz4': lz4_vectors(), 'cpio': cpio_vectors(), 'archives': archive_vectors(),
             'overlay': [{'name': c['name'], 'files': c['files'],
                          'expect': boot_outcome(lambda c=c: BOOT['overlay'](overlay_input(c)))}
                         for c in overlay_cases()],
             **image_vectors(templates)}
    for kind, items in fresh.items():
        old = {v['name']: v['expect'] for v in stored.get(kind, [])}
        for v in items:
            if v['name'] not in old or not same(old[v['name']], v['expect']):
                changed.append(f'{kind}: {v["name"]}')
        if len(old) != len(items):
            changed.append(f'{kind}: the number of vectors changed')
    for name in changed[:20]:
        print(f'changed: {name}', file=sys.stderr)
    print(f'{BOOT_VECTORS.name}: {sum(len(v) for v in fresh.values())} vectors, {len(changed)} changed')
    return 1 if changed else 0


STORAGE_VECTORS = TOP / 'installer/engine/internal/storage/testdata/vectors.json'


# Python's own int() message, which the Go engine does not copy (contract D41): compared as an error only
PYTHON_INT = 'invalid literal for int() with base 10'


def value_outcome(fn):
    try:
        return {'value': fn()}
    except Exception as error:  # noqa: BLE001 - the vector records what Python does, whatever it raises
        return {'error': str(error), 'exact': type(error) is ValueError and not str(error).startswith(PYTHON_INT)}


def inventory_text(**values):
    """An inventory script's output: the eMMC U30 Air of installer/conformance, with VALUES changed."""
    lines = dict(FAMILY='mu300', NODE='mmcblk0p75', DISK='mmcblk0', STORAGE_KIND='emmc', IDENTITY_KIND='mmc-cid',
                 CID='0123456789abcdef0123456789abcdef', SECTOR_SIZE='512', START='12275712', SIZE='39747584',
                 DISK_SIZE='60424192', FREE='15060292', STATE='encrypted', TYPE='file', SOURCE='/dev/block/dm-45',
                 MAGIC='7e2250ae', EXT='7cd7')
    lines.update(values)
    return ''.join(f'{k}={v}\n' for k, v in lines.items() if v is not None)


def storage_vectors():
    storage = runpy.run_path(str(TOP / 'installer/backend/storage.py'))
    gpt = runpy.run_path(str(TOP / 'installer/backend/gpt.py'))
    device = runpy.run_path(str(TOP / 'installer/conformance/device.py'))
    import zlib

    parse = {
        'emmc': inventory_text(),
        'emmc with root': inventory_text(ROOT='mmcblk0p76'),
        'emmc with tf': inventory_text(TF='/dev/block/mmcblk1p1'),
        'ufs': inventory_text(NODE='sda12', DISK='sda', STORAGE_KIND='ufs', IDENTITY_KIND='ufs-sysfs-v1',
                              SECTOR_SIZE='4096', START='1048576', SIZE='8388608', DISK_SIZE='244277248'),
        'e5 ufs without descriptor': inventory_text(FAMILY='e5', NODE='sda12', DISK='sda', STORAGE_KIND='ufs',
                                                    IDENTITY_KIND='ufs-sysfs-v1', SECTOR_SIZE='4096', START='1048576',
                                                    SIZE='8388608', DISK_SIZE='244277248'),
        'no family line': inventory_text(FAMILY=None),
        'no storage kind': inventory_text(STORAGE_KIND=None),
        'no sector size': inventory_text(SECTOR_SIZE=None),
        'short cid': inventory_text(CID='0123'),
        'upper-case cid': inventory_text(CID='0123456789ABCDEF0123456789ABCDEF'),
        'other disk': inventory_text(DISK='mmcblk1'),
        'emmc kind on sda': inventory_text(NODE='sda12', DISK='sda'),
        'ufs kind on mmcblk': inventory_text(STORAGE_KIND='ufs'),
        'unknown kind': inventory_text(STORAGE_KIND='nvme'),
        'sector 1024': inventory_text(SECTOR_SIZE='1024'),
        'sector not a number': inventory_text(SECTOR_SIZE='big'),
        'negative start': inventory_text(START='-2048'),
        'start not a number': inventory_text(START='12x'),
        'start with spaces': inventory_text(START=' 12275712 '),
        'misaligned for 4096': inventory_text(SECTOR_SIZE='4096', START='12275713'),
        'empty userdata': inventory_text(SIZE='0'),
        'beyond the disk': inventory_text(SIZE='48148480'),
        'root on another disk': inventory_text(ROOT='mmcblk1p1'),
        'invalid root node': inventory_text(ROOT='dm-3'),
        'no free line': inventory_text(FREE=None),
        'no node line': inventory_text(NODE=None),
        'invalid node': inventory_text(NODE='dm-45'),
        'value with =': inventory_text(SOURCE='/dev/block/a=b'),
        'later line wins': inventory_text() + 'START=2048\n',
        'noise lines': 'mu300 storage\n' + inventory_text() + 'no assignment here\n\n',
        'crlf': inventory_text().replace('\n', '\r\n'),
    }
    nodes = ['mmcblk0p75', 'mmcblk0p1', 'mmcblk12p10', 'sda12', 'sdb3', 'mmcblk0', 'mmcblk0p0', 'mmcblk0p01',
             'sda0', 'dm-45', '', 'mmcblk0p75x', 'sdA1', 'sd1', 'loop0']
    infos = {'emmc 512': {'NODE': 'mmcblk0p75', 'DISK_SIZE': 60424192},
             'ufs 4096': {'NODE': 'sda12', 'DISK_SIZE': 244277248, 'SECTOR_SIZE': 4096},
             'emmc explicit 512': {'NODE': 'mmcblk0p3', 'DISK_SIZE': 30535680, 'SECTOR_SIZE': 512}}

    def snapshot(partitions):
        first, last = device['gpt'](partitions, 'VECTORS')
        return first, last

    def pack(data):
        return base64.b64encode(zlib.compress(data, 9)).decode()

    sectors = device['DISK_SECTORS']
    layouts = {name: device['U30AIR'] + rows for name, rows in device['LAYOUTS'].items()}
    gpts = {}
    for name, partitions in layouts.items():
        gpts[name] = snapshot(partitions)
    first, last = gpts['stock']
    broken = bytearray(first)
    broken[512 + 30] ^= 1
    gpts['primary header damaged'] = (bytes(broken), last)
    other = bytearray(last)
    other[56] ^= 1
    gpts['backup table differs'] = (first, bytes(other))
    gpts['first snapshot short'] = (first[:-512], last)
    gpts['no gpt'] = (bytes(len(first)), last)
    gpts['overlapping partitions'] = snapshot(device['U30AIR'] + [('userdata', 12275712, 39747584),
                                                                  ('mu300root', 52021248, 8388608)])
    gpts['partition beyond usable'] = snapshot(device['U30AIR'] + [('userdata', 12275712, 48148480)])
    gpts['unaligned gap'] = snapshot(device['U30AIR'] + [('userdata', 12275712, 39747585),
                                                         ('tail', 60000000, 100)])
    # gpt_add_root with its random partition GUID fixed (the Go test passes the same one)
    import hashlib
    import uuid
    fixed = uuid.UUID('12345678-1234-4abc-8def-0123456789ab')

    def add_root(name, offset, need):
        first, last = gpts[name]

        def run():
            saved = uuid.uuid4
            uuid.uuid4 = lambda: fixed
            try:
                return [hashlib.sha256(c).hexdigest() for c in gpt['gpt_add_root'](first, last, sectors, offset, need)]
            finally:
                uuid.uuid4 = saved
        return value_outcome(run)
    roots = [{'name': f'{layout}: {offset} + {need}', 'layout': layout, 'first': pack(gpts[layout][0]),
              'last': pack(gpts[layout][1]), 'sectors': sectors, 'offset': offset, 'need': need,
              'guid': fixed.bytes_le.hex(), 'expect': add_root(layout, offset, need)}
             for layout, offset, need in (('gap-4g', 52023296, 8388608), ('gap-4g', 52023296 + 2048, 4194304),
                                          ('installed', 52023296, 8388608), ('gap-4g', 52023297, 8388608),
                                          ('gap-4g', 52023296, 2097152), ('gap-4g', 52033536, 8388608),
                                          ('gap-4g', 52023296, 8388609), ('stock', 52023296, 8388608))]
    # online_shrink.candidate with uninstall's table helpers, run from their source with the backend's gpt and
    # storage functions (the backend imports them as a package); userdata is mmcblk0p75 in these layouts
    import struct
    import types

    class RecoveryRequired(RuntimeError):
        pass

    uninstall_source = (TOP / 'installer/backend/uninstall.py').read_text(encoding='utf-8')
    online_source = (TOP / 'installer/backend/online_shrink.py').read_text(encoding='utf-8')
    shrink = {'struct': struct, 'zlib': zlib, 'RecoveryRequired': RecoveryRequired,
              'gpt': types.SimpleNamespace(gpt_space=gpt['gpt_space'], sector_size=gpt['sector_size']),
              'storage': types.SimpleNamespace(disk_node=storage['disk_node'], part_node=storage['part_node'])}
    exec(uninstall_source[uninstall_source.index('def partition('):uninstall_source.index('def device_layout(')], shrink)
    exec(online_source[online_source.index('def candidate('):online_source.index('def helper_files(')], shrink)

    def candidate_outcome(layout, node, old, new):
        try:
            return {'value': [hashlib.sha256(c).hexdigest() for c in shrink['candidate'](gpts[layout], sectors, node, old, new)]}
        except Exception as error:  # noqa: BLE001 - the vector records what Python does, whatever it raises
            return {'error': str(error), 'exact': type(error) in (ValueError, RecoveryRequired)}

    userdata = {name: next(size for part, _, size in rows if part == 'userdata') for name, rows in device['LAYOUTS'].items()}
    stock = userdata['stock']
    candidates = [{'name': f'{layout}: {node} {old} -> {new}', 'first': pack(gpts[layout][0]), 'last': pack(gpts[layout][1]),
                   'sectors': sectors, 'node': node, 'old': old, 'new': new,
                   'expect': candidate_outcome(layout, node, old, new)}
                  for layout, node, old, new in (
                      ('stock', 'mmcblk0p75', stock, stock - 8388608), ('stock', 'mmcblk0p75', stock, 4194304),
                      ('gap-4g', 'mmcblk0p75', userdata['gap-4g'], userdata['gap-4g'] - 4194304),
                      ('installed', 'mmcblk0p75', userdata['installed'], userdata['installed'] - 2048),
                      ('stock', 'mmcblk0p75', stock, stock - 8388607), ('stock', 'mmcblk0p75', stock, stock),
                      ('stock', 'mmcblk0p75', stock, 0), ('stock', 'mmcblk0p75', stock, -2048),
                      ('stock', 'mmcblk0p75', stock - 2048, stock - 8388608), ('stock', 'mmcblk0p74', stock, stock - 8388608),
                      ('stock', 'sda12', stock, stock - 8388608), ('stock', 'userdata', stock, stock - 8388608),
                      ('primary header damaged', 'mmcblk0p75', stock, stock - 8388608),
                      ('overlapping partitions', 'mmcblk0p75', 39747584, 31358976))]
    return {
        'inventory': [{'name': 'mu300', 'expect': {'value': storage['inventory_script'](None, 'mu300')}}],
        'parse': [{'name': name, 'text': text, 'expect': value_outcome(lambda t=text: storage['parse_inventory'](t))}
                  for name, text in parse.items()],
        'disk_node': [{'name': node or '(empty)', 'node': node,
                       'expect': value_outcome(lambda n=node: storage['disk_node'](n))} for node in nodes],
        'header_commands': [{'name': name, 'info': info,
                             'expect': value_outcome(lambda i=info: list(storage['gpt_header_commands'](i)))}
                            for name, info in infos.items()],
        'gpt': [{'name': name, 'first': pack(f), 'last': pack(l), 'sectors': sectors,
                 'expect': value_outcome(lambda f=f, l=l: json.loads(json.dumps(gpt['gpt_space'](f, l, sectors))))}
                for name, (f, l) in gpts.items()],
        'add_root': roots,
        'online_candidate': candidates,
    }


TRANSPORT_VECTORS = TOP / 'installer/engine/internal/adb/testdata/vectors.json'


def transport_vectors():
    """adb_endpoint, wireless_serial, shlex.quote and diagnostics.redact, decided by the backend."""
    import shlex
    # transport.py imports its siblings relatively; only its two pure functions are needed here
    source = (TOP / 'installer/backend/transport.py').read_text(encoding='utf-8')
    namespace = {}
    exec('import ipaddress, re\n' + source[source.index('def adb_endpoint'):source.index('class Adb:')], namespace)
    redact = runpy.run_path(str(TOP / 'installer/backend/diagnostics.py'))['redact']
    endpoints = ['192.168.77.1', '192.168.77.1:5555', '192.168.77.1:40123', '192.168.077.1', '256.1.1.1',
                 '192.168.77.1:0', '192.168.77.1:65536', '192.168.77.1:-1', ' 10.0.0.2:5555 ', 'Phone.Local',
                 'phone-1.lan:7000', '-phone', 'a..b', 'a' * 64, '[fe80::1]', '[FE80::1]:5555', 'fe80::1',
                 '[::ffff:1.2.3.4]:5', '::1', '[::1', '', ':5555', 'host:port', '1.2.3.4:5555:6', '[fe80::1%eth0]',
                 'x' * 271, '10.0.0.1:05555', 'adb-ABC._adb-tls-connect._tcp']
    serials = ['192.168.77.1:5555', '192.168.77.1', 'FUSIONCONF01', 'emulator-5554', 'Phone.local:5555',
               'phone.local:5555', '[fe80::1]:5555', 'adb-R58M123ABC-xyz._adb-tls-connect._tcp',
               'adb-R58M123ABC-xyz._adb-tls-connect._tcp.', 'adb-._adb-tls-connect._tcp', '10.0.0.1:05555',
               '10.0.0.1:5555 ']
    quotes = ['', 'abc', 'a b', "it's", 'getprop ro.product.model', '/data/local/tmp/x', 'a=b,c:d@e%f+g',
              'mkdir -p /x; chown 2000:2000 /x', '$HOME', 'tab\there', 'naïve', "'", '-n']
    secrets = ['FUSIONCONF01', 'hunter2', '']
    texts = ['ADB -s FUSIONCONF01 shell id', 'password=hunter2 next', "WIFI_KEY='abc def' rest",
             'token: xyz;more', '密码=abc', 'cid 0123456789abcdef0123456789ABCDEF end', '\x1b[31mred\x1b[0m\x00x',
             'key = value, other', 'nothing secret', 'Ssid key:val', 'a_password = "q w" b']
    return {
        'endpoint': [{'name': repr(v), 'value': v, 'expect': value_outcome(lambda v=v: namespace['adb_endpoint'](v))}
                     for v in endpoints],
        'wireless': [{'name': repr(v), 'value': v, 'expect': {'value': namespace['wireless_serial'](v)}}
                     for v in serials],
        'quote': [{'name': repr(v), 'value': v, 'expect': {'value': shlex.quote(v)}} for v in quotes],
        'redact': [{'name': repr(v), 'value': v, 'secrets': secrets, 'expect': {'value': redact(v, secrets)}}
                   for v in texts],
    }


BUILDER = runpy.run_path(str(TOP / 'boot/build-boot-image.py'))
DESKTOP = runpy.run_path(str(TOP / 'desktop/boot_image.py'))
DEVICE_PAYLOAD = runpy.run_path(str(TOP / 'installer/backend/device_payload.py'))
DESKTOP_VECTORS = BOOT_DIR / 'desktop.json'
MU300_VECTORS = TOP / 'installer/engine/internal/service/testdata/device-vectors.json'


def desktop_assets():
    """The files of a package's desktop/files/boot the desktop segment takes, small and made up: an init
    with the stock TF markers (and CRLF lines, which Python reads as LF), the scripts, mu300-gpt and a
    repair tool manifest listed out of order. testdata/desktop-assets holds them; -native adds the U30
    Pro marker."""
    import hashlib
    init = ('#!/bin/busybox sh\r\n# stock TF init\r\nsetup_usb_gadget() { :; }\n'
            '# A TF-only image must never fall through to the internal root\n'
            'root_target=$(cat /etc/mu300-root-target 2>/dev/null)\nprobe_sd "$root_target"\n'
            'mkdir -p /newroot\nexec switch_root /newroot /sbin/init\n')
    files = {'original-init': init.encode()}
    for name in ('storage.sh', 'internal-ext4.sh', 'storage-lib.sh', 'part-prepare.sh', 'part-progress.sh',
                 'install-part.sh', 'ext4-geometry.sh'):
        files[name] = f'# {name}\necho {name}\n'.encode()
    files['mu300-gpt'] = xorshift(71, 500)
    tools = {'usr/sbin/e2fsck': xorshift(72, 3000), 'lib/ld-musl-aarch64.so.1': xorshift(73, 1500),
             'sbin/fsck.f2fs': xorshift(74, 70)}
    for name, data in tools.items():
        files['repair/' + name] = data
    files['repair/manifest.json'] = json.dumps(
        {'sha256': {name: hashlib.sha256(data).hexdigest() for name, data in tools.items()}}, indent=1).encode()
    return files


def write_assets(directory, files):
    for name, data in files.items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def live_control(slot, tries=0x2f):
    import struct
    import zlib
    bc = bytearray(32)
    bc[:4] = b'_' + slot.encode() + b'\0\0'
    bc[4:8] = b'BCAB'
    bc[8], bc[9] = 1, 2
    bc[10] = 0x5a  # an OEM byte the records keep
    bc[12], bc[14] = (0x9f, 0x1e) if slot == 'a' else (0x1e, 0x9f)
    bc[13] = tries
    bc[28:] = struct.pack('<I', zlib.crc32(bc[:28]))
    return bytes(bc)


def describe_boot(image):
    """What a boot holds once decoded (the conformance harness's boot-content view, contract D23)."""
    import hashlib
    import struct
    digest = lambda data: hashlib.sha256(data).hexdigest()
    kernel, ramdisk = struct.unpack_from('<II', image, 8)
    start = 4096 + ((kernel + 4095) & ~4095)
    header = bytearray(image[:4096])
    header[12:16] = bytes(4)
    _, avb, avb_size = struct.unpack_from('>QQQ', image, len(image) - 52)
    footer = bytearray(image[-64:])
    footer[12:36] = bytes(24)
    archives = [[[n, digest(d), m] for n, d, m in BOOT['entries'](a)] for a in BOOT['archives'](image[start:start + ramdisk])]
    return {'bytes': len(image), 'header': digest(header), 'kernel': digest(image[4096:4096 + kernel]),
            'archives': archives, 'avb': digest(image[avb:avb + avb_size]), 'footer': digest(footer),
            'padding_zero': not any(image[start + ramdisk:avb]) and not any(image[avb + avb_size:-64])}


def desktop_vectors():
    import hashlib
    assets = desktop_assets()
    for name, native in (('desktop-assets', False), ('desktop-assets-native', True)):
        write_assets(BOOT_DIR / name, {**assets, **({'native-u30pro': b''} if native else {})})
    cpio = []
    for name, dirs, files in (
            ('files only', [], [{'name': 'init', 'data': {'kind': 'hex', 'hex': '23210a'}, 'mode': 0o100755}]),
            ('nested, given directories', ['etc', 'usr/lib/ucode', 'android'],
             [{'name': 'android/vendor/bin/modem_control', 'data': {'kind': 'xorshift', 'seed': 81, 'size': 999}, 'mode': 0o100755},
              {'name': 'lib/libc.so', 'data': {'kind': 'hex', 'hex': b'ld-musl-aarch64.so.1'.hex()}, 'mode': 0o120777},
              {'name': 'etc/a', 'data': {'kind': 'hex', 'hex': ''}, 'mode': 0o100644}]),
            ('unicode and odd sizes', ['données'], [{'name': 'données/é', 'data': {'kind': 'xorshift', 'seed': 82, 'size': 13}, 'mode': 0o100600}]),
            ('nothing', [], [])):
        cpio.append({'name': name, 'dirs': dirs, 'files': files, 'expect': boot_outcome(
            lambda dirs=dirs, files=files: BUILDER['cpio_archive'](set(dirs), {f['name']: (materialize(f['data']), f['mode']) for f in files}))})

    def control(head):
        def run():
            try:
                return [r.hex() for r in BUILDER['bootloader_control'](head)]
            except SystemExit as error:
                raise ValueError(str(error)) from None
        return boot_outcome(run)
    bootloader = [{'name': n, 'misc': h.hex(), 'expect': control(h)} for n, h in (
        ('slot a', bytes(2048) + live_control('a')), ('slot b', bytes(2048) + live_control('b')),
        ('no magic', bytes(2048 + 32)), ('bad crc', bytes(2048) + live_control('a')[:28] + b'\0\0\0\0'))]
    boot_control = [{'name': n, 'live': live.hex(), 'slot': slot,
                     'expect': boot_outcome(lambda live=live, slot=slot: DESKTOP['boot_control'](live, slot))}
                    for n, live, slot in (('android a', live_control('a'), 'a'), ('android b', live_control('b'), 'b'),
                                          ('unknown slot', live_control('a'), 'c'), ('short', live_control('a')[:31], 'a'),
                                          ('not successful bits', live_control('a')[:9] + b'\x03' + live_control('a')[10:], 'a'))]
    inits = [{'name': n, 'text': t, 'expect': boot_outcome(lambda t=t: DESKTOP['desktop_init'](t))} for n, t in (
        ('stock markers', assets['original-init'].decode().replace('\r\n', '\n')),
        ('u30 pro bootstrap', '#!/bin/sh\n# U30PRO-MU300 storage bootstrap\nexec /sbin/init\n'),
        ('no start marker', '#!/bin/sh\nmkdir -p /newroot\n'),
        ('no end marker', '# A TF-only image must never fall through\n'))]
    template = load_gz('generic-template.img.gz')
    files = [{'name': 'init', 'data': {'kind': 'hex', 'hex': '23212f62696e2f73680a'}, 'mode': 0o100755},
             {'name': 'android/lib64/libc.so', 'data': {'kind': 'xorshift', 'seed': 41, 'size': 5000}, 'mode': 0o100644}]
    payload = payload_spec(51, 60000, files)
    base = BOOT['generic_image'](template, generic_payload_of(payload))
    append = [{'name': n, 'payload': payload, 'segment': s,
               'expect': boot_outcome(lambda s=s: DESKTOP['append_segment'](base, materialize(s)))}
              for n, s in (('small segment', {'kind': 'xorshift', 'seed': 83, 'size': 1000}),
                           ('segment past the persistent log', {'kind': 'xorshift', 'seed': 84, 'size': 48 << 20}))]

    def build(assets_dir, mode, slot, prepare, identity):
        def run():
            if mode not in DESKTOP['MODES']:
                raise ValueError('unsupported desktop target')
            dirs, entries = DESKTOP['desktop_files'](BOOT_DIR / assets_dir, mode, slot, prepare, identity)
            from types import SimpleNamespace
            entries.update(DESKTOP['control_files'](SimpleNamespace(**BUILDER), live_control(slot)))
            image = DESKTOP['append_segment'](base, BUILDER['lz4_legacy'](BUILDER['cpio_archive'](dirs, entries)))
            return describe_boot(image)
        return boot_outcome(run)
    builds = [{'name': f'{d} {m} slot {s}' + (' prepare' if p else '') + (' identity' if i else ''), 'assets': d,
               'payload': payload, 'mode': m, 'slot': s, 'prepare': p, 'identity': i, 'live': live_control(s).hex(),
               'expect': build(d, m, s, p, i)}
              for d, m, s, p, i in (('desktop-assets', 'part', 'a', '', ''), ('desktop-assets', 'part', 'b', '', ''),
                                    ('desktop-assets', 'prepare', 'a', 'token:cid:1:2', ''),
                                    ('desktop-assets', 'install-part', 'b', '', 'cid:node:1:2:3'),
                                    ('desktop-assets-native', 'sd', 'a', '', ''),
                                    ('desktop-assets', 'boot-only', 'a', '', ''))]
    return {'cpio': cpio, 'bootloader_control': bootloader, 'boot_control': boot_control, 'desktop_init': inits,
            'append_segment': append, 'build': builds, **installed_vectors()}


def blob(data):
    """Bytes a fake device read returns: their hex without trailing zeros, and their length."""
    return {'hex': data.rstrip(b'\0').hex(), 'size': len(data)}


def installed_vectors():
    """What a temporary boot reads of the opposite slot: backend/boot_image.py's inspect_linux_boot and
    trial_control, and backend/boot_recovery.py's boot_files, as Python decides them. Each read command is
    recorded with what the fake device answered."""
    import hashlib
    import struct
    import zlib
    if str(TOP / 'installer') not in sys.path:
        sys.path.insert(0, str(TOP / 'installer'))
    from backend import boot_image, boot_recovery
    size = 64 << 20

    def linux(cmdline=b'console=ttyS1 loglevel=5 androidboot.hardware=ums9620', kernel=7000, ramdisk=3000,
              header_size=1584, version=4, magic=b'ANDROID!', footer=None):
        header = bytearray(4096)
        header[:8] = magic
        struct.pack_into('<IIII', header, 8, kernel, ramdisk, 0x16000000, header_size)
        struct.pack_into('<I', header, 40, version)
        header[44:44 + len(cmdline)] = cmdline
        end = 4096 + (kernel + 4095) // 4096 * 4096 + (ramdisk + 4095) // 4096 * 4096
        original, offset, length, tag = footer(end) if footer else (end, end, 2112, b'AVBf')
        tail = bytearray(512)
        tail[448:452] = tag
        struct.pack_into('>IIQQQ', tail, 452, 1, 0, original, offset, length)
        return bytes(header), bytes(tail)

    def reader(header, tail, ram=b''):
        commands = []

        def read(command):
            commands.append(command)
            return ram if ' bs=4096 ' in command else header if ' count=8 ' in command else tail
        return read, commands

    h, t = linux()
    inspect = [
        ('mu300 slot b', (h, t), size, 'mu300', 'b', False), ('mu300 slot a', (h, t), size, 'mu300', 'a', False),
        ('mu300 at its 48 MiB limit', (h, t), 48 << 20, 'mu300', 'b', False),
        ('e5', linux(b'console=ttyS1 e5.part_v=2'), size, 'e5', 'b', False),
        ('e5 below its 56 MiB limit', linux(b'e5.part_v=2'), 48 << 20, 'e5', 'b', False),
        ('not a Linux boot', linux(b'console=ttyS1 androidboot.hardware=ums9620'), size, 'mu300', 'b', False),
        ('e5 parameter on mu300', linux(b'loglevel=5 e5.part_v=2'), size, 'mu300', 'b', False),
        ('partition preparation', linux(b'e5.part_v=2 e5.part_prepare=abc'), size, 'e5', 'b', False),
        ('uninstall pending', linux(b'loglevel=5 openwrt.uninstall=1'), size, 'mu300', 'b', False),
        ('uninstall allowed', linux(b'loglevel=5 openwrt.uninstall=1'), size, 'mu300', 'b', True),
        ('file separator splits', linux(b'loglevel=5\x1copenwrt.uninstall=1'), size, 'mu300', 'b', False),
        ('vertical tab splits', linux(b'console=ttyS1\x0bloglevel=5'), size, 'mu300', 'b', False),
        ('no magic', linux(magic=b'ANDROIX!'), size, 'mu300', 'b', False),
        ('short header', (h[:4000], t), size, 'mu300', 'b', False),
        ('short tail', (h, t[:500]), size, 'mu300', 'b', False),
        ('version 3', linux(version=3), size, 'mu300', 'b', False),
        ('header size', linux(header_size=1660), size, 'mu300', 'b', False),
        ('no kernel', linux(kernel=0), size, 'mu300', 'b', False),
        ('no ramdisk', linux(ramdisk=0), size, 'mu300', 'b', False),
        ('unterminated command line', linux(b'a' * 1536), size, 'mu300', 'b', False),
        ('non-ascii command line', linux(b'loglevel=5 caf\xc3\xa9'), size, 'mu300', 'b', False),
        ('footer magic', linux(footer=lambda e: (e, e, 2112, b'AVBx')), size, 'mu300', 'b', False),
        ('footer original', linux(footer=lambda e: (e + 4096, e, 2112, b'AVBf')), size, 'mu300', 'b', False),
        ('footer offset', linux(footer=lambda e: (e, e + 4096, 2112, b'AVBf')), size, 'mu300', 'b', False),
        ('empty avb', linux(footer=lambda e: (e, e, 0, b'AVBf')), size, 'mu300', 'b', False),
        ('avb past the limit', linux(footer=lambda e: (e, e, (48 << 20) - e + 1, b'AVBf')), size, 'mu300', 'b', False),
        ('avb into the footer', linux(footer=lambda e: (e, e, (48 << 20) - 64 - e + 1, b'AVBf')), 48 << 20, 'mu300',
         'b', False),
        ('huge avb', linux(footer=lambda e: (e, e, (1 << 64) - 1, b'AVBf')), size, 'mu300', 'b', False),
        ('small partition', (h, t), 40 << 20, 'mu300', 'b', False),
        ('odd partition size', (h, t), size + 1, 'mu300', 'b', False),
        ('unknown family', (h, t), size, 'f50', 'b', False), ('unknown slot', (h, t), size, 'mu300', 'c', False)]

    def inspected(parts, size, family, slot, allow):
        read, commands = reader(*parts)
        out = boot_outcome(lambda: boot_image.inspect_linux_boot(read, size, family, slot, allow_uninstall=allow))
        return {**out, 'commands': commands}
    inspect_linux = [{'name': n, 'header': blob(p[0]), 'tail': blob(p[1]), 'size': s, 'family': f, 'slot': sl,
                      'allow_uninstall': a, 'expect': inspected(p, s, f, sl, a)} for n, p, s, f, sl, a in inspect]

    def fixed(slot, **changes):
        bc = bytearray(live_control(slot, 0))
        for at, value in changes.items():
            bc[int(at[1:])] = value
        bc[28:] = struct.pack('<I', zlib.crc32(bc[:28]))
        return bytes(bc)
    controls = [('android a', fixed('a'), 'a'), ('android b', fixed('b'), 'b'),
                ('other tries bits kept', fixed('a', b13=0x2e), 'a'), ('unknown slot', fixed('a'), 'c'),
                ('short', fixed('a')[:31], 'a'), ('no magic', fixed('a', b7=0x41), 'a'),
                ('version 2', fixed('a', b8=2), 'a'), ('three slots', fixed('a', b9=3), 'a'),
                ('bad crc', fixed('a')[:28] + bytes(4), 'a'), ('current unsuccessful', fixed('a', b12=0x1f), 'a'),
                ('current priority zero', fixed('b', b14=0x90), 'b'), ('verity a', fixed('a', b13=1), 'a'),
                ('verity b', fixed('a', b15=1), 'a'), ('other slot higher', fixed('a', b12=0x9e, b14=0x1f), 'a'),
                ('equal priority', fixed('a', b14=0x1f), 'a')]
    trial = [{'name': n, 'live': live.hex(), 'slot': s,
              'expect': boot_outcome(lambda live=live, s=s: boot_image.trial_control(live, s).hex())}
             for n, live, s in controls]

    overlay, literal = BOOT['overlay'], BUILDER['lz4_literal']
    desktop = {'init': (b'#!/bin/sh\n. /etc/mu300-desktop-storage.sh\n', 0o100755),
               'etc/mu300-desktop-root-mode': (b'part\n', 0o100644),
               'etc/mu300-desktop-storage.sh': (b'#!/bin/sh\n', 0o100755), 'etc/fstab': (b'none\n', 0o100644),
               'etc/e5/linux-slot': (b'b\n', 0o100644), 'etc/mu300-link': (b'init', 0o120777)}
    android = overlay({'init': (b'android init\n', 0o100755)})

    def cpio(files, trailer=True):
        from backend.uninstall_boot import record
        data = b''.join(record(n, d, m, i) for i, (n, (d, m)) in enumerate(files.items(), 1))
        return data + (record('TRAILER!!!', b'', 0, 0) if trailer else b'')
    ramdisks = [
        ('desktop archive', overlay(desktop)), ('later archive wins', android + overlay(desktop)),
        ('android only', android), ('dot-slash names', literal(cpio({'./init': (b'dot\n', 0o100755)}))),
        ('records after the trailer', literal(cpio(desktop) + cpio({'etc/mu300-root-target': (b'auto\n', 0o100644)}))),
        ('zeros after the trailer', literal(cpio(desktop) + bytes(64))),
        ('zeros between records', literal(cpio({'init': (b'a\n', 0o100755)}, False) + bytes(4) + cpio({}))),
        ('no trailer', literal(cpio(desktop, False))),
        ('unsupported compression', b'\x1f\x8b\x08\x00' + bytes(60)),
        ('corrupt block', bytes.fromhex('02214c18') + struct.pack('<I', 3) + b'\x1f\x00\x00'),
        ('invalid cpio', literal(b'070707' + bytes(200))),
        ('bad hex field', literal(b'070701' + b'zz' + bytes(102) + b'init\0\0')),
        ('non-utf8 name', literal(cpio({'etc/mu300-Z': (b'x', 0o100644)}).replace(b'mu300-Z', b'mu300-\xff'))),
        ('truncated file', literal(cpio({'init': (b'#!/bin/sh\n' * 4, 0o100755)})[:150]))]
    files = []
    for name, ram in ramdisks:
        h, t = linux(ramdisk=len(ram))
        raw = ram + bytes(-len(ram) % 4096)
        files.append((name, h, t, raw))
    h, t = linux(ramdisk=len(android))
    files.append(('incomplete ramdisk read', h, t, android))
    h, t = linux(b'console=ttyS1', ramdisk=len(android))
    files.append(('not a Linux boot', h, t, android + bytes(-len(android) % 4096)))

    def extracted(h, t, raw):
        read, commands = reader(h, t, raw)
        try:
            value = boot_recovery.boot_files(read, size, 'mu300', 'b')
        except Exception as error:  # noqa: BLE001 - the vector records what Python does
            cause = error.__cause__
            exact = type(error) is ValueError and (cause is None or type(cause) is ValueError)
            return {'error': str(error), 'exact': exact, 'commands': commands}
        return {'value': {n: hashlib.sha256(d).hexdigest() for n, d in value.items()}, 'commands': commands}
    installed = [{'name': n, 'header': blob(h), 'tail': blob(t), 'ram': blob(raw), 'expect': extracted(h, t, raw)}
                 for n, h, t, raw in files]
    return {'inspect_linux': inspect_linux, 'trial_control': trial, 'installed_files': installed}


def vendor_tar(entries, fmt):
    """A tar of ENTRIES (name, kind, data or link, mode) as the device's tar might write it."""
    import io
    import tarfile
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode='w', format=fmt) as archive:
        for name, kind, value, mode in entries:
            info = tarfile.TarInfo(name)
            info.mode, info.mtime = mode, 1796127328
            if kind == 'dir':
                info.type = tarfile.DIRTYPE
                archive.addfile(info)
            elif kind == 'file':
                info.size = len(value)
                archive.addfile(info, io.BytesIO(value))
            else:
                info.type = {'sym': tarfile.SYMTYPE, 'link': tarfile.LNKTYPE, 'char': tarfile.CHRTYPE}[kind]
                info.linkname = value
                archive.addfile(info)
    # without tarfile's 10 KiB record padding: the entries, then the two zero blocks that end an archive
    data = out.getvalue().rstrip(b'\0')
    return data + bytes(-len(data) % 512 + 1024)


def mu300_vectors():
    import hashlib
    a = 'opt/mu300/android/'
    runtime = [('./', 'dir', None, 0o755), ('./opt/', 'dir', None, 0o755), ('./opt/mu300/', 'dir', None, 0o755),
               ('./' + a, 'dir', None, 0o755), ('./' + a + 'vendor/bin/', 'dir', None, 0o755),
               ('./' + a + 'vendor/bin/modem_control', 'file', xorshift(91, 600), 0o755),
               ('./' + a + 'apex/com.android.runtime/bin/linker64', 'file', xorshift(92, 300), 0o100755),
               ('./' + a + 'linkerconfig/ld.config.txt', 'file', b'', 0o644),
               ('./' + a + 'dev-properties/', 'dir', None, 0o711),
               ('./' + a + 'dev-properties/u:object_r:radio_prop:s0', 'file', bytes(128), 0o444),
               ('./' + a + 'system/bin/linker64', 'sym', '/apex/com.android.runtime/bin/linker64', 0o777),
               ('./' + a + 'vendor/bin/modem_control.copy', 'link', './' + a + 'vendor/bin/modem_control', 0o755),
               ('./lib/firmware/wcnmodem.bin', 'file', xorshift(93, 100), 0o644),
               ('./' + a + 'system/lib64/' + 'l' * 120 + '.so', 'file', xorshift(94, 50), 0o644)]
    cases = [('runtime, GNU tar', runtime, 'gnu'), ('runtime, PAX tar', runtime, 'pax'),
             ('runtime, ustar without the long name', runtime[:-1], 'ustar'),
             ('absolute path', runtime + [('/etc/passwd', 'file', b'x', 0o644)], 'gnu'),
             ('parent directory', runtime + [('./' + a + '../x', 'file', b'x', 0o644)], 'gnu'),
             ('the same name twice', runtime + [('./' + a + 'linkerconfig/ld.config.txt', 'file', b'y', 0o644)], 'gnu'),
             ('device node', runtime + [('./' + a + 'dev/null', 'char', '', 0o666)], 'gnu'),
             ('another link', runtime + [('./' + a + 'vendor/bin/sh', 'sym', '/system/bin/sh', 0o777)], 'gnu'),
             ('hardlink outside the runtime', runtime + [('./' + a + 'vendor/bin/fw', 'link', './lib/firmware/wcnmodem.bin', 0o644)], 'gnu'),
             ('no linker configuration', [e for e in runtime if 'ld.config' not in e[0]], 'gnu'),
             ('no property snapshot', [e for e in runtime if 'dev-properties' not in e[0]], 'gnu')]
    formats = {'gnu': 'GNU_FORMAT', 'pax': 'PAX_FORMAT', 'ustar': 'USTAR_FORMAT'}
    import tarfile
    vectors = []
    for name, entries, fmt in cases:
        data = vendor_tar(entries, getattr(tarfile, formats[fmt]))

        def run(data=data):
            dirs, files = DEVICE_PAYLOAD['checked_archive'](data)
            return {'dirs': sorted(dirs), 'files': [[n, hashlib.sha256(v[0]).hexdigest(), v[1]] for n, v in files.items()]}
        vectors.append({'name': name, 'tar': data.hex(), 'expect': value_outcome(run)})
    installer = runpy.run_path(str(TOP / 'desktop/installer.py'))
    sizes = [{'name': f'{text} of {maximum} MiB', 'text': text, 'maximum': maximum,
              'expect': value_outcome(lambda t=text, m=maximum: installer['image_size'](t, m))}
             for text, maximum in (('4.0', 8196), ('2', 4096), ('1.99', 8196), ('4.004', 8196), ('8.01', 8196),
                                   ('3.3', 8196), ('8.00390625', 8196), ('2.5', 2560))]
    ranges = [{'name': name, 'empty': empty, 'safe_gaps': gaps, 'need': need,
               'expect': {'value': installer['free_root_range']({'empty': empty, 'gaps': [], 'safe_gaps': gaps}, need)}}
              for name, empty, gaps, need in (
                  ('one gap', [75], [[52023296, 8396800]], 8388608), ('too small', [75], [[52023296, 8396800]], 8398848),
                  ('largest wins', [75], [[2048, 4194304], [52023296, 8396800]], 4194304),
                  ('equal size, later start', [75], [[2048, 4194304], [9000960, 4194304]], 4194304),
                  ('no empty entry', [], [[52023296, 8396800]], 8388608), ('no gaps', [75], [], 4194304))]
    quoted = [{'name': repr(values), 'values': values, 'expect': {'value': installer['env_args'](values)}}
              for values in (['/dev/block/mmcblk0', 'abc', 60424192, 52023296], ["it's", '', 'a b', '$x'])]
    return {'checked_archive': vectors, 'image_size': sizes, 'free_root_range': ranges, 'env_args': quoted}


def check_kind(path, fresh):
    stored = json.loads(path.read_text(encoding='utf-8'))['vectors']
    changed = []
    for kind, items in fresh.items():
        old = {v['name']: v['expect'] for v in stored.get(kind, [])}
        for v in items:
            if v['name'] not in old or not same(old[v['name']], v['expect']):
                changed.append(f'{kind}: {v["name"]}')
        if len(old) != len(items):
            changed.append(f'{kind}: the number of vectors changed')
    for name in changed[:20]:
        print(f'changed: {name}', file=sys.stderr)
    print(f'{path.name}: {sum(len(v) for v in fresh.values())} vectors, {len(changed)} changed')
    return 1 if changed else 0


EVIDENCE_DIR = TOP / 'installer/engine/internal/evidence/testdata'
EVIDENCE_VECTORS = EVIDENCE_DIR / 'vectors.json'
# mke2fs options of each stored ext4 image (made once; --check reads the stored images)
EXT4_IMAGES = {
    'ext4-4k.img.gz': ['-t', 'ext4', '-b', '4096'],
    'ext4-1k.img.gz': ['-t', 'ext4', '-b', '1024'],
    'ext3-blockmap.img.gz': ['-t', 'ext3', '-b', '4096'],
    'ext4-64bit.img.gz': ['-t', 'ext4', '-b', '4096', '-O', '64bit'],
    'ext4-inline.img.gz': ['-t', 'ext4', '-b', '4096', '-O', 'inline_data'],
}


def ext4_tree(directory):
    """The installed system's markers, a directory spanning blocks, and files the reader refuses."""
    files = {
        'openwrt/etc/mu300/desktop-mode': b'part\n',
        '.mu300/boot-os': b'openwrt\n',
        'openwrt/etc/openwrt_release': b"DISTRIB_ID='OpenWrt'\nDISTRIB_RELEASE='25.12.6'\n",
        'openwrt/lib/modules/6.18.54/extra/sipc-core.ko': b'\x7fELF' + bytes(60) + b'\0vermagic=6.18.54 SMP preempt mod_unload aarch64\0',
        'openwrt/big.bin': xorshift(91, 60000),
        'openwrt/four-k.txt': b'x' * 4096,
        'openwrt/over-four-k.txt': b'y' * 4097,
        '.mu300/empty': b'',
    }
    files.update({f'openwrt/many/entry-{i:03d}': f'{i}\n'.encode() for i in range(300)})
    for name, data in files.items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    (directory / 'openwrt/etc/link').symlink_to('mu300/desktop-mode')
    for path in sorted(directory.rglob('*'), reverse=True) + [directory]:
        os.utime(path, (EPOCH_EXT4, EPOCH_EXT4), follow_symlinks=False)


EPOCH_EXT4 = 1796169600


def ext4_images():
    import gzip
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    stored = {}
    for name, options in EXT4_IMAGES.items():
        path = EVIDENCE_DIR / name
        if not path.is_file():
            with tempfile.TemporaryDirectory() as temp:
                tree, image = Path(temp) / 'tree', Path(temp) / 'image'
                tree.mkdir()
                ext4_tree(tree)
                mke2fs = shutil.which('mke2fs') or shutil.which('mke2fs', path='/usr/sbin:/sbin') or 'mke2fs'
                subprocess.run([mke2fs, '-q', '-F', *options, '-U', '01234567-89ab-cdef-0123-456789abcdef',
                                '-E', 'hash_seed=00112233-4455-6677-8899-aabbccddeeff,root_owner=0:0',
                                '-L', 'mu300root', '-d', str(tree), str(image), '8M'], check=True,
                               env={**os.environ, 'E2FSPROGS_FAKE_TIME': str(EPOCH_EXT4)})
                path.write_bytes(gzip.compress(image.read_bytes(), compresslevel=9, mtime=0))
        stored[name] = gzip.decompress(path.read_bytes())
    return stored


def evidence_vectors():
    """backend/install_evidence.py's Ext4Evidence on stored ext4 images, some with a patched superblock."""
    import hashlib
    import struct
    if str(TOP / 'installer') not in sys.path:
        sys.path.insert(0, str(TOP / 'installer'))
    from backend.install_evidence import Ext4Evidence
    images = ext4_images()
    ops = [['super'], ['file', 'openwrt/etc/mu300/desktop-mode', 4096], ['file', '.mu300/boot-os', 4096],
           ['file', 'openwrt/etc/openwrt_release', 4096], ['directory', 'openwrt/lib/modules'],
           ['file', 'openwrt/lib/modules/6.18.54/extra/sipc-core.ko', 2 << 20], ['file', 'openwrt/big.bin', 2 << 20],
           ['file', 'openwrt/four-k.txt', 4096], ['file', 'openwrt/over-four-k.txt', 4096], ['file', '.mu300/empty', 4096],
           ['file', 'openwrt/etc/link', 4096], ['file', 'openwrt/etc/missing', 4096], ['directory', 'openwrt/many'],
           ['file', 'openwrt/many/entry-299', 4096], ['file', 'openwrt/etc', 4096], ['directory', '.mu300/boot-os']]

    def patched(image, patches):
        data = bytearray(image)
        for at, value in patches:
            data[at:at + len(bytes.fromhex(value))] = bytes.fromhex(value)
        return bytes(data)

    def incompat(image, extra):
        value = struct.unpack_from('<I', image, 1024 + 96)[0] | extra
        return [[1024 + 96, struct.pack('<I', value).hex()]]

    def outcome(image, capacity, pending, ops):
        def read(offset, length):
            return image[offset:offset + length]
        try:
            fs = Ext4Evidence(read, capacity, pending_journal=pending)
        except Exception as error:  # noqa: BLE001 - the vector records what Python does
            return {'init': {'error': str(error), 'exact': type(error) is ValueError}}
        results = []
        for op in ops:
            try:
                if op[0] == 'super':
                    value = {'sha256': hashlib.sha256(fs.super).hexdigest(), 'needs_recovery': fs.needs_recovery,
                             'limit': fs.filesystem_limit}
                elif op[0] == 'file':
                    data = fs.file(op[1], limit=op[2])
                    value = {'sha256': hashlib.sha256(data).hexdigest(), 'bytes': len(data)}
                else:
                    value = {'names': sorted(fs.directory(op[1]))}
                results.append({'value': value})
            except Exception as error:  # noqa: BLE001
                results.append({'error': str(error), 'exact': type(error) is ValueError})
        return {'init': {'value': 'ok'}, 'results': results}
    vectors = []
    for name, image in images.items():
        vectors.append({'name': name, 'image': name, 'patches': [], 'capacity': len(image), 'pending_journal': False,
                        'ops': ops, 'expect': outcome(image, len(image), False, ops)})
    base = images['ext4-4k.img.gz']
    sizes = {'capacity below the filesystem': (len(base) - 4096, False, []),
             'journal needs recovery': (len(base), False, incompat(base, 4)),
             'journal recovery allowed': (len(base), True, incompat(base, 4)),
             'filesystem errors': (len(base), False, [[1024 + 58, '0200']]),
             'zero identity': (len(base), False, [[1024 + 104, '00' * 16]]),
             'no ext4 magic': (len(base), False, [[1024 + 56, '0000']]),
             'unsupported incompat': (len(base), False, incompat(base, 0x10000)),
             'block size 8k': (len(base), False, [[1024 + 24, '03000000']]),
             'odd inode size': (len(base), False, [[1024 + 88, '8100']])}
    for label, (capacity, pending, patches) in sizes.items():
        image = patched(base, patches)
        vectors.append({'name': 'ext4-4k: ' + label, 'image': 'ext4-4k.img.gz', 'patches': patches,
                        'capacity': capacity, 'pending_journal': pending, 'ops': ops[:3],
                        'expect': outcome(image, capacity, pending, ops[:3])})
    return {'ext4': vectors}

REMOVAL_DIR = TOP / 'installer/engine/internal/removal'
REMOVAL_VECTORS = REMOVAL_DIR / 'testdata/vectors.json'


def removal_worker():
    """backend/uninstall_worker.py's WORKER (the growth functions included): the device worker the Go engine
    embeds as internal/removal/worker.sh."""
    if str(TOP / 'installer') not in sys.path:
        sys.path.insert(0, str(TOP / 'installer'))
    from backend.uninstall_worker import WORKER
    return WORKER


def removal_vectors():
    """backend/uninstall_boot.py's build: the one-shot maintenance boot of a removal, described once decoded
    (its LZ4 bytes differ, contract D23)."""
    if str(TOP / 'installer') not in sys.path:
        sys.path.insert(0, str(TOP / 'installer'))
    from backend.uninstall_boot import build
    template = load_gz('generic-template.img.gz')
    nl = chr(10)
    standard = nl.join(['#!/bin/sh', 'persist() {', '    echo "$1" >> /persist.log', '}', 'log() { :; }',
                        'setup_usb_gadget() { :; }', 'mount_basics', 'ROOT_OFFSET=$(find_root_offset)', 'mount_root',
                        'exec switch_root /newroot /sbin/init', ''])
    native = nl.join(['#!/bin/sh', '# U30PRO-MU300 storage bootstrap', 'log() { :; }', 'prepare_storage',
                      "log 'stage=storage-ready'", 'mount_root', ''])
    inits = {'standard': standard, 'crlf': standard.replace(nl, chr(13) + nl), 'native': native,
             'anchor twice': standard + 'ROOT_OFFSET=1' + nl, 'no anchor': standard.replace(nl + 'ROOT_OFFSET=', nl + 'OFFSET='),
             'no persist': standard.replace('persist() {', 'persisted() {'), 'not a script': standard[2:]}
    tools = [{'name': 'openwrt-uninstall/tools/sbin/resize.f2fs', 'data': {'kind': 'xorshift', 'seed': 95, 'size': 3000}},
             {'name': 'openwrt-uninstall/request', 'data': {'kind': 'hex', 'hex': b'cid:mmcblk0\n'.hex()}}]
    cases = [('standard', 'standard', [], 'a'), ('standard with files', 'standard', tools, 'b'),
             ('crlf init', 'crlf', [], 'a'), ('native slot a', 'native', tools, 'a'), ('native without slot', 'native', [], ''),
             ('anchor twice', 'anchor twice', [], 'a'), ('no anchor', 'no anchor', [], 'a'),
             ('no persist', 'no persist', [], 'a'), ('init not a script', 'not a script', [], 'a')]
    vectors = []
    for name, init, files, slot in cases:
        payload = payload_spec(97, 9000, [{'name': 'init', 'data': {'kind': 'hex', 'hex': inits[init].encode().hex()},
                                           'mode': 0o100755}])
        def run(payload=payload, files=files, slot=slot):
            base = BOOT['generic_image'](template, generic_payload_of(payload))
            return describe_boot(build(base, 'mu300', {f['name']: materialize(f['data']) for f in files},
                                       android_slot=slot or None))
        vectors.append({'name': name, 'payload': payload, 'files': files, 'slot': slot, 'expect': boot_outcome(run)})
    from backend.uninstall import device_layout
    from backend.uninstall_growth import eligible, android_eligible, raw_android_shape
    import hashlib
    fake = runpy.run_path(str(TOP / 'installer/conformance/device.py'))
    start = fake['USERDATA_START']
    layouts = {
        'adjacent root': [('userdata', start, 39747584), ('mu300root', 52023296, 8388608)],
        'root after a gap': [('userdata', start, 39747584 - 2097152), ('mu300root', 52023296, 8388608)],
        'small root': [('userdata', start, 39747584), ('mu300root', 52023296, 4194304 - 2048)],
        'misaligned root': [('userdata', start, 39747584), ('mu300root', 52023296 + 8, 8388608 - 2048)],
        'no root': [('userdata', start, 39747584)],
        'two roots': [('userdata', start, 39747584), ('mu300root', 52023296, 4194304),
                      ('mu300root', 56217600, 4194304)]}
    gpt_vectors = []
    for name, parts in layouts.items():
        first, last = fake['gpt'](fake['U30AIR'] + parts, 'FUSIONCONF01')
        def run(first=first, last=last):
            (a, b), target, root, expands = device_layout((first, last), fake['DISK_SECTORS'], 'mu300root')
            return {'first': hashlib.sha256(a).hexdigest(), 'last': hashlib.sha256(b).hexdigest(),
                    'target': target, 'root': root, 'expands': expands}
        gpt_vectors.append({'name': name, 'first': base64.b64encode(zlib_pack(first)).decode(),
                            'last': base64.b64encode(zlib_pack(last)).decode(), 'sectors': fake['DISK_SECTORS'],
                            'expect': boot_outcome(run)})
    plain = {'encrypted': False, 'encryption_state': 'unencrypted', 'encryption_type': '', 'userdata_bytes': 20350763008,
             'storage': {'NODE': 'mmcblk0p75'}}
    fbe = {'encrypted': True, 'encryption_state': 'encrypted', 'encryption_type': 'file', 'userdata_bytes': 20350763008,
           'storage': {'NODE': 'mmcblk0p75'}}
    direct = {'source': '/dev/block/mmcblk0p75', 'mapped_bytes': 20350763008, 'filesystem_bytes': 20350763008,
              'filesystem': 'f2fs', 'uuid': 'ab' * 16, 'mapping_overhead': 0}
    proof = {'version': 1, 'slave': 'mmcblk0p75', 'manager': '/system/lib64/libfs_mgr.so', 'manager_sha256': 'cd' * 32,
             'resizer_sha256': 'ef' * 32}
    mapped = dict(direct, source='/dev/block/dm-45', android_growth=proof)
    checks = [
        ('eligible', 'plain f2fs', plain, direct), ('eligible', 'plain ext4', plain, dict(direct, filesystem='ext4')),
        ('eligible', 'encrypted', fbe, direct), ('eligible', 'unconfirmed encryption', dict(plain, encrypted=None), direct),
        ('eligible', 'mapped', plain, dict(direct, source='/dev/block/dm-45')),
        ('eligible', 'overhead', plain, dict(direct, mapping_overhead=4096)),
        ('eligible', 'zero uuid', plain, dict(direct, uuid='0' * 32)), ('eligible', 'btrfs', plain, dict(direct, filesystem='btrfs')),
        ('android', 'fbe dm', fbe, mapped), ('android', 'vold manager', fbe, dict(mapped, android_growth=dict(proof, manager='/system/bin/vold'))),
        ('android', 'raw mapping', fbe, dict(direct, android_growth=dict(proof, mapping_kind='raw'))),
        ('android', 'raw on /dev', fbe, dict(direct, source='/dev/mmcblk0p75', android_growth=dict(proof, mapping_kind='raw'))),
        ('android', 'raw on block encryption', dict(fbe, encryption_type='block'), dict(direct, android_growth=dict(proof, mapping_kind='raw'))),
        ('android', 'unknown mapping', fbe, dict(mapped, android_growth=dict(proof, mapping_kind='loop'))),
        ('android', 'other manager', fbe, dict(mapped, android_growth=dict(proof, manager='/system/bin/init'))),
        ('android', 'no resizer hash', fbe, dict(mapped, android_growth={k: v for k, v in proof.items() if k != 'resizer_sha256'})),
        ('android', 'other slave', fbe, dict(mapped, android_growth=dict(proof, slave='mmcblk0p74'))),
        ('android', 'version 2', fbe, dict(mapped, android_growth=dict(proof, version=2))),
        ('android', 'no proof', fbe, dict(mapped, android_growth=None)),
        ('android', 'unencrypted dm', plain, mapped), ('android', 'short mapping', fbe, dict(mapped, mapped_bytes=20350763008 - 4096)),
        ('android', 'ext4 dm', fbe, dict(mapped, filesystem='ext4'))]
    eligibility = []
    for kind, name, dev, volume in checks:
        volume = {k: v for k, v in volume.items() if v is not None}
        function = eligible if kind == 'eligible' else android_eligible
        eligibility.append({'name': name, 'check': kind, 'device': dev, 'volume': volume,
                            'expect': boot_outcome(lambda f=function, d=dev, v=volume: f(d, v))})
    return {'build': vectors, 'device_layout': gpt_vectors, 'eligibility': eligibility}


def zlib_pack(data):
    import zlib
    return zlib.compress(data, 9)

def check_storage():
    stored = json.loads(STORAGE_VECTORS.read_text(encoding='utf-8'))['vectors']
    fresh = storage_vectors()
    changed = []
    for kind, items in fresh.items():
        old = {v['name']: v['expect'] for v in stored.get(kind, [])}
        for v in items:
            if v['name'] not in old or not same(old[v['name']], v['expect']):
                changed.append(f'{kind}: {v["name"]}')
        if len(old) != len(items):
            changed.append(f'{kind}: the number of vectors changed')
    for name in changed[:20]:
        print(f'changed: {name}', file=sys.stderr)
    print(f'{STORAGE_VECTORS.name}: {sum(len(v) for v in fresh.values())} vectors, {len(changed)} changed')
    return 1 if changed else 0


EXTENSION_DIR = TOP / 'installer/engine/internal/extension/testdata'
EXTENSION_VECTORS = EXTENSION_DIR / 'vectors.json'
EXT_APK = b'synthetic apk payload ' * 20
EXT_TIME = (2026, 1, 1, 0, 0, 0)
# fixed test keys (Ed25519 signatures are deterministic, so the signed vectors are the same in every run);
# never release keys
EXT_SEEDS = {'release': b'fusion extension vector release key', 'stranger': b'fusion extension vector stranger key'}


def ext_module():
    if str(TOP / 'installer') not in sys.path:
        sys.path.insert(0, str(TOP / 'installer'))
    from backend import extension
    return extension


def ext_manifest(ident='alpha', group='proxy', **over):
    import hashlib
    data = {'format': 1, 'id': ident, 'name': ident.title(), 'version': '1.0-1', 'description': 'test extension',
            'group': group, 'openwrt': '25.12.6', 'arch': 'aarch64_generic', 'platforms': ['ums9620', 'ums9632'],
            'packages': [{'file': 'apk/%s-1.0-r1.apk' % ident, 'sha256': hashlib.sha256(EXT_APK).hexdigest(),
                          'bytes': len(EXT_APK)}],
            'world': [ident],
            'sources': [{'name': ident, 'url': 'https://example.invalid/%s' % ident, 'commit': 'a' * 40, 'license': 'MIT'}]}
    data.update(over)
    return data


def ext_members(ident='alpha', manifest=None, apk=EXT_APK, license=True, extra=(), drop=()):
    members = [('extension.json', json.dumps(manifest if manifest is not None else ext_manifest(ident)).encode()),
               ('apk/%s-1.0-r1.apk' % ident, apk)]
    if license:
        members.append(('LICENSES/%s.txt' % ident, b'MIT'))
    members += list(extra)
    return [(n, d) for n, d in members if n not in drop]


def ext_zip(members, method=None, mode=None):
    """A ZIP of (name, bytes) members, every byte fixed: deflated unless METHOD names another method for a
    member, regular files 0644 unless MODE gives other external attributes."""
    import io
    import warnings
    import zipfile
    method, mode = method or {}, mode or {}
    raw = io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')  # a duplicate name is a vector of its own
        with zipfile.ZipFile(raw, 'w') as z:
            for name, data in members:
                info = zipfile.ZipInfo(name, date_time=EXT_TIME)
                info.compress_type = method.get(name, zipfile.ZIP_DEFLATED)
                info.external_attr = mode.get(name, (0o40755 if name.endswith('/') else 0o100644) << 16)
                info.create_system = 3
                z.writestr(info, data)
    return raw.getvalue()


def zip_patch(data, old, new, local=True, central=True, flags=None):
    """DATA with the member name OLD replaced by NEW (same length) in its local and/or central header, and
    FLAGS (set, clear) applied to the general purpose flags of the headers changed."""
    out = bytearray(data)
    old_b, new_b = old.encode('latin-1'), new.encode('latin-1')
    # (signature, where the name starts, where its length is, where the flags are) of a local and a central header
    for signature, name_at, length_at, flags_at, wanted in ((b'PK\x03\x04', 30, 26, 6, local),
                                                            (b'PK\x01\x02', 46, 28, 8, central)):
        at = out.find(signature)
        while at >= 0:
            length = int.from_bytes(out[at + length_at:at + length_at + 2], 'little')
            if wanted and bytes(out[at + name_at:at + name_at + length]) == old_b:
                out[at + name_at:at + name_at + length] = new_b
                if flags:
                    value = int.from_bytes(out[at + flags_at:at + flags_at + 2], 'little')
                    value = (value | flags[0]) & ~flags[1]
                    out[at + flags_at:at + flags_at + 2] = value.to_bytes(2, 'little')
            at = out.find(signature, at + 4)
    return bytes(out)


def sshsig_sign(seed_name, namespace, message):
    """An armored SSH signature (ssh-keygen -Y sign, sha512) with the fixed test key SEED_NAME, and that key's
    allowed-signers public part."""
    import hashlib
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    key = Ed25519PrivateKey.from_private_bytes(hashlib.sha256(EXT_SEEDS[seed_name]).digest())
    public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)

    def s(b):
        return len(b).to_bytes(4, 'big') + b
    blob = s(b'ssh-ed25519') + s(public)
    signed = b'SSHSIG' + s(namespace.encode()) + s(b'') + s(b'sha512') + s(hashlib.sha512(message).digest())
    body = (b'SSHSIG' + (1).to_bytes(4, 'big') + s(blob) + s(namespace.encode()) + s(b'') + s(b'sha512') +
            s(s(b'ssh-ed25519') + s(key.sign(signed))))
    text = base64.b64encode(body).decode()
    armored = ('-----BEGIN SSH SIGNATURE-----\n' + '\n'.join(text[i:i + 70] for i in range(0, len(text), 70)) +
               '\n-----END SSH SIGNATURE-----\n')
    return armored, 'ssh-ed25519 ' + base64.b64encode(blob).decode()


def ext_outcome(fn):
    """{'value': ...} or an error: an ExtensionError's code and text (exact unless it quotes a Python
    exception), any other exception as an error whose text is not compared."""
    ext = ext_module()
    try:
        return {'value': fn()}
    except ext.ExtensionError as error:
        text = str(error)
        quoted = text.startswith(('Not a readable extension package', 'The manifest is not valid JSON'))
        return {'error': text, 'code': error.code, 'exact': not quoted}
    except Exception as error:  # noqa: BLE001 - zipfile, zlib, codecs: refused, text not compared
        return {'error': f'{type(error).__name__}: {error}', 'code': None, 'exact': False}


def ext_value(e):
    return {'id': e.id, 'name': e.name, 'version': e.version, 'description': e.description, 'group': e.group,
            'openwrt': e.openwrt, 'arch': e.arch, 'platforms': list(e.platforms),
            'packages': [[p.file, p.sha256, p.bytes] for p in e.packages], 'world': list(e.world),
            'sources': list(e.sources), 'licenses': list(e.licenses), 'signature': e.signature,
            'manifest_sha256': e.manifest_sha256, 'payload_bytes': e.payload_bytes, 'record': e.record()}


def ext_load(data):
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / 'x.fusion-ext.zip'
        path.write_bytes(data)
        return ext_outcome(lambda: ext_value(ext_module().load_extension(path)))


def extension_load_cases():
    import zipfile
    m = ext_manifest
    cases = [('good', ext_zip(ext_members())),
             ('stored, no license', ext_zip(ext_members(license=False), method={'extension.json': zipfile.ZIP_STORED,
                                                                                   'apk/alpha-1.0-r1.apk': zipfile.ZIP_STORED})),
             ('license directories', ext_zip(ext_members(extra=[('LICENSES/', b''), ('LICENSES/sub/', b''),
                                                                ('LICENSES/sub/b.txt', b'B')]))),
             ('a signature member', ext_zip(ext_members(extra=[('extension.json.sig', b'not checked here\n')]))),
             ('no group, no commit, a source digest',
              ext_zip(ext_members(manifest={k: v for k, v in m(sources=[{'name': 'a', 'url': 'u', 'license': 'MIT',
                                                                           'sha256': 'f' * 64}, {'name': 'b', 'url': 'v', 'license': 'GPL', 'commit': None,
                                                                                                 'sha256': 5}]).items() if k != 'group'}))),
             ('a null group', ext_zip(ext_members(manifest=m(group=None)))),
             ('not a zip', b'not a zip'),
             ('empty file', b''),
             ('tampered apk', ext_zip(ext_members(apk=EXT_APK[:-1] + b'X'))),
             ('wrong size', ext_zip(ext_members(apk=EXT_APK + b'x'))),
             ('missing apk', ext_zip(ext_members(drop=('apk/alpha-1.0-r1.apk',)))),
             ('unlisted apk', ext_zip(ext_members(extra=[('apk/other.apk', b'x')]))),
             ('unlisted script', ext_zip(ext_members(extra=[('install.sh', b'#!/bin/sh')]))),
             ('no manifest', ext_zip(ext_members(drop=('extension.json',)))),
             ('manifest not JSON', ext_zip([('extension.json', b'{')] + ext_members()[1:])),
             ('manifest not UTF-8', ext_zip([('extension.json', b'{"format": 1, "id": "\xff"}')] + ext_members()[1:])),
             ('manifest a list', ext_zip([('extension.json', b'[1]')] + ext_members()[1:])),
             ('manifest with a BOM', ext_zip([('extension.json', b'\xef\xbb\xbf' + json.dumps(m()).encode())] + ext_members()[1:])),
             ('manifest too large', ext_zip([('extension.json', b' ' * (1 << 20) + b'{}')] + ext_members()[1:])),
             ('manifest keys twice', ext_zip([('extension.json', json.dumps(m()).encode()[:-1] + b', "id": "Bad Id"}')] +
                                             ext_members()[1:])),
             ('signature too large', ext_zip(ext_members(extra=[('extension.json.sig', b'x' * (64 << 10) + b'x')]))),
             ('license too large', ext_zip(ext_members(extra=[('LICENSES/big.txt', b'\0' * (8 << 20) + b'x')]))),
             ('bzip2 member', ext_zip(ext_members(), method={'LICENSES/alpha.txt': zipfile.ZIP_BZIP2})),
             ('lzma member', ext_zip(ext_members(), method={'LICENSES/alpha.txt': zipfile.ZIP_LZMA})),
             ('symlink member', ext_zip(ext_members(extra=[('LICENSES/link', b'/etc/passwd')]), mode={'LICENSES/link': 0o120777 << 16})),
             ('device member', ext_zip(ext_members(extra=[('LICENSES/dev', b'')]), mode={'LICENSES/dev': 0o020644 << 16})),
             ('fifo member', ext_zip(ext_members(extra=[('LICENSES/fifo', b'')]), mode={'LICENSES/fifo': 0o010644 << 16})),
             ('no mode bits', ext_zip(ext_members(), mode={'LICENSES/alpha.txt': 0})),
             ('a directory outside LICENSES', ext_zip(ext_members(extra=[('apk/', b'')]))),
             ('duplicate member', ext_zip(ext_members(extra=[('apk/alpha-1.0-r1.apk', b'other')]))),
             ('duplicate in another case', ext_zip(ext_members(extra=[('LICENSES/ALPHA.txt', b'x')]))),
             ('a file and a directory of one name', ext_zip(ext_members(extra=[('LICENSES/a', b'x'), ('LICENSES/a/', b'')])))]
    for name in ('../evil.apk', 'apk/../../evil', '/etc/passwd', 'C:/evil.apk', 'c:evil', 'LICENSES/../x', 'apk//x.apk',
                 'LICENSES/./x', 'LICENSES/a\\b', 'LICENSES/\x01x', 'LICENSES/\x7fx'):
        cases.append(('unsafe member ' + repr(name), ext_zip(ext_members(extra=[(name, b'x')]))))
    for name in ('apk/../x.apk', '../x.apk', 'x.apk', 'apk/sub/x.apk', 'apk/x.txt', 'apk/.x.apk', None, 5):
        cases.append(('listed file ' + repr(name), ext_zip(ext_members(
            manifest=m(packages=[{'file': name, 'sha256': 'a' * 64, 'bytes': 1}])))))
    problems = {
        'format 2': {'format': 2}, 'format true': {'format': True}, 'format text': {'format': '1'},
        'format float': {'format': 1.0}, 'format null': {'format': None}, 'format big': {'format': 10 ** 30},
        'format 1.5e20': {'format': 1.5e20}, 'format list': {'format': [1, 'a', None]},
        'id with a space': {'id': 'Bad Id'}, 'id 33 long': {'id': 'a' * 33}, 'id null': {'id': None},
        'group with a slash': {'group': 'A/B'}, 'group empty': {'group': ''}, 'group blank': {'group': '  '},
        'packages empty': {'packages': []}, 'packages not a list': {'packages': {'a': 1}},
        'package not an object': {'packages': ['apk/alpha-1.0-r1.apk']},
        'package sha256 upper': {'packages': [{'file': 'apk/alpha-1.0-r1.apk', 'sha256': 'A' * 64, 'bytes': 440}]},
        'package bytes 0': {'packages': [{'file': 'apk/alpha-1.0-r1.apk', 'sha256': 'a' * 64, 'bytes': 0}]},
        'package bytes true': {'packages': [{'file': 'apk/alpha-1.0-r1.apk', 'sha256': 'a' * 64, 'bytes': True}]},
        'package bytes float': {'packages': [{'file': 'apk/alpha-1.0-r1.apk', 'sha256': 'a' * 64, 'bytes': 440.0}]},
        'package too large': {'packages': [{'file': 'apk/alpha-1.0-r1.apk', 'sha256': 'a' * 64, 'bytes': (512 << 20) + 1}]},
        'packages listed twice': {'packages': [{'file': 'apk/a.apk', 'sha256': 'a' * 64, 'bytes': 1},
                                               {'file': 'apk/A.apk', 'sha256': 'a' * 64, 'bytes': 1}]},
        'packages too large in all': {'packages': [{'file': f'apk/p{i}.apk', 'sha256': 'a' * 64, 'bytes': 512 << 20}
                                                   for i in range(3)]},
        'sources empty': {'sources': []}, 'sources not a list': {'sources': 'x'},
        'source not an object': {'sources': ['x']}, 'source without a url': {'sources': [{'name': 'a', 'license': 'MIT'}]},
        'source commit empty': {'sources': [{'name': 'a', 'url': 'u', 'license': 'MIT', 'commit': ''}]},
        'platforms empty': {'platforms': []}, 'platforms twice': {'platforms': ['a', 'a']},
        'platforms not text': {'platforms': [1]}, 'platforms 33': {'platforms': [f'p{i}' for i in range(33)]},
        'world empty': {'world': []}, 'world twice': {'world': ['a', 'a']}, 'world bad name': {'world': ['-a']},
        'version empty': {'version': ''}, 'version blank': {'version': '   '}, 'version bad token': {'version': '1 0'},
        'name 65 long': {'name': 'n' * 65}, 'name with NUL': {'name': 'a\0b'}, 'name 64 wide': {'name': 'é' * 64},
        'description too long': {'description': 'd' * 1025}, 'openwrt bad': {'openwrt': '25.12/6'},
        'arch missing': {'arch': None}, 'bad name and bad platforms': {'name': '', 'platforms': []},
        'bad version and bad world': {'version': '', 'world': []},
    }
    for label, over in problems.items():
        cases.append(('manifest ' + label, ext_zip(ext_members(manifest=m(**over)))))
    # the way zipfile reads names: CP437 without the UTF-8 flag, cut at a NUL byte, the local header's name
    # must be the central directory's
    good = ext_zip(ext_members(extra=[('LICENSES/_.txt', b'x')]))
    cases.append(('a CP437 name', zip_patch(good, 'LICENSES/_.txt', 'LICENSES/\x82.txt', flags=(0, 0x800))))
    cases.append(('a name cut at NUL', zip_patch(good, 'LICENSES/_.txt', 'LICENSES/\x00.txt')))
    cases.append(('invalid UTF-8 with the flag', zip_patch(good, 'LICENSES/_.txt', 'LICENSES/\xff.txt', flags=(0x800, 0))))
    cases.append(('local header names another member',
                  zip_patch(ext_zip(ext_members()), 'extension.json', 'extension.jsoX', central=False)))
    cases.append(('encrypted member', zip_patch(ext_zip(ext_members()), 'LICENSES/alpha.txt', 'LICENSES/alpha.txt', flags=(1, 0))))
    return cases


def ext_compatibility_vectors():
    ext = ext_module()
    out = []
    with tempfile.TemporaryDirectory() as td:
        both = Path(td) / 'both.fusion-ext.zip'
        both.write_bytes(ext_zip(ext_members()))
        one = Path(td) / 'one.fusion-ext.zip'
        one.write_bytes(ext_zip(ext_members(manifest=ext_manifest(platforms=['ums9620']))))
        for name, path, target in (('matching', both, ['25.12.6', 'aarch64_generic', 'ums9620']),
                                   ('matching the other platform', both, ['25.12.6', 'aarch64_generic', 'ums9632']),
                                   ('another OpenWrt', both, ['25.12.7', 'aarch64_generic', 'ums9620']),
                                   ('another architecture', both, ['25.12.6', 'aarch64_cortex-a53', 'ums9620']),
                                   ('all differ', both, ['24.10.0', 'x86_64', 'x']),
                                   ('another platform', one, ['25.12.6', 'aarch64_generic', 'ums9632'])):
            loaded = ext.load_extension(path)
            out.append({'name': name, 'zip': base64.b64encode(path.read_bytes()).decode(), 'target': target,
                        'expect': ext_outcome(lambda: ext.check_compatibility(loaded, *target))})
    return out


def ext_group_vectors():
    ext = ext_module()
    out = []
    specs = {'one of a group': [('a', 'proxy')], 'two of different groups': [('a', 'proxy'), ('b', 'vpn')],
             'ungrouped and grouped': [('a', None), ('b', 'proxy'), ('c', None)],
             'two of one group': [('a', 'proxy'), ('b', 'proxy')],
             'three of one group': [('c', 'proxy'), ('a', 'vpn'), ('b', 'proxy'), ('d', 'proxy')],
             'one twice': [('a', 'proxy'), ('a', 'proxy')], 'nothing': []}
    with tempfile.TemporaryDirectory() as td:
        for name, members in specs.items():
            loaded = []
            for i, (ident, group) in enumerate(members):
                path = Path(td) / f'{name}-{i}.fusion-ext.zip'
                path.write_bytes(ext_zip(ext_members(ident, manifest=ext_manifest(ident, group))))
                loaded.append(ext.load_extension(path))
            out.append({'name': name, 'extensions': [[ident, group] for ident, group in members],
                        'choices': [[g, [e.id for e in items]] for g, items in ext.group_choices(loaded).items()],
                        'expect': ext_outcome(lambda: ext.check_groups(loaded))})
    return out


def ext_origin_vectors():
    import dataclasses
    ext = ext_module()
    verify = SIGNATURE['verify']
    manifest = json.dumps(ext_manifest()).encode()
    release_sig, release_key = sshsig_sign('release', 'mu300-fusion-extension', manifest)
    stranger_sig, _ = sshsig_sign('stranger', 'mu300-fusion-extension', manifest)
    bundle_sig, _ = sshsig_sign('release', 'mu300-fusion-bundle', manifest)
    signers = f'release namespaces="mu300-fusion-extension" {release_key}\n'
    bundle_only = f'release namespaces="mu300-fusion-bundle" {release_key}\n'

    def signed(text):
        return ext_zip([('extension.json', manifest)] + ext_members()[1:] + [('extension.json.sig', text.encode())])
    other = ext_zip([('extension.json', json.dumps(ext_manifest(description='changed')).encode())] + ext_members()[1:])
    cases = [('unsigned', ext_zip(ext_members()), signers, False, None),
             ('unsigned, allowed', ext_zip(ext_members()), signers, True, None),
             ('signed by the release key', signed(release_sig), signers, False, None),
             ('signed, unsigned also allowed', signed(release_sig), signers, True, None),
             ('signed by another key', signed(stranger_sig), signers, False, None),
             ('signed for another purpose', signed(bundle_sig), signers, False, None),
             ('a key allowed for another purpose', signed(release_sig), bundle_only, False, None),
             ('garbage signature', signed('this is not a signature\n'), signers, False, None),
             ('changed after loading', signed(release_sig), signers, False, other)]
    out = []
    with tempfile.TemporaryDirectory() as td:
        for name, data, allowed, allow_unsigned, replacement in cases:
            path = Path(td) / 'x.fusion-ext.zip'
            path.write_bytes(data)
            loaded = ext.load_extension(path)
            later = None
            if replacement is not None:
                later = Path(td) / 'later.fusion-ext.zip'
                later.write_bytes(replacement)
                loaded = dataclasses.replace(loaded, path=str(later))
            outcome = ext_outcome(lambda: ext.check_origin(loaded, allowed, verify, allow_unsigned,
                                                           flag='--allow-unsigned-extension'))
            out.append({'name': name, 'zip': base64.b64encode(data).decode(), 'signers': allowed,
                        'allow_unsigned': allow_unsigned,
                        'replacement': base64.b64encode(replacement).decode() if replacement is not None else None,
                        'expect': outcome})
    assert out[2]['expect'] == {'value': 'release'}, out[2]
    return out


def ext_target_vectors():
    import gzip
    import io
    import tarfile
    spec = importlib_spec_installer()

    def archive(files, prefix='./', dirs=()):
        raw = io.BytesIO()
        with tarfile.open(fileobj=raw, mode='w', format=tarfile.GNU_FORMAT) as tar:
            for name in dirs:
                info = tarfile.TarInfo(prefix + name)
                info.type, info.mtime = tarfile.DIRTYPE, 0
                tar.addfile(info)
            for name, text in files:
                data = text.encode() if isinstance(text, str) else text
                info = tarfile.TarInfo(prefix + name)
                info.size, info.mtime = len(data), 0
                tar.addfile(info, io.BytesIO(data))
        packed = io.BytesIO()
        with gzip.GzipFile(fileobj=packed, mode='wb', mtime=0) as stream:
            stream.write(raw.getvalue())
        return packed.getvalue()
    release = ('etc/openwrt_release', "DISTRIB_ID='OpenWrt'\nDISTRIB_RELEASE='25.12.6'\n")
    arch = ('etc/apk/arch', 'aarch64_generic\n')
    cases = [('an MU300 payload', archive([release, arch, ('bin/busybox', 'B')])),
             ('a U30 Pro payload', archive([release, arch, ('etc/mu300/platform', 'u30pro\n')])),
             ('without ./', archive([release, arch], prefix='')),
             ('an unknown platform', archive([release, arch, ('etc/mu300/platform', ' other \n')])),
             ('an empty platform marker', archive([release, arch, ('etc/mu300/platform', '')])),
             ('no architecture', archive([release])),
             ('a blank architecture line', archive([release, ('etc/apk/arch', '\n aarch64\n')])),
             ('architecture with spaces and CRLF', archive([release, ('etc/apk/arch', '  aarch64_generic \r\nx\n')])),
             ('no release', archive([arch])),
             ('an empty release', archive([("etc/openwrt_release", "DISTRIB_RELEASE=''\n"), arch])),
             ('release on a later line', archive([("etc/openwrt_release", "A=1\nDISTRIB_RELEASE='24.10.2'\nB=2\n"), arch])),
             ('release indented', archive([("etc/openwrt_release", "  DISTRIB_RELEASE='24.10.2'\n"), arch])),
             ('a file too large to read', archive([release, ('etc/apk/arch', 'a' * 65536)])),
             ('a directory of the name', archive([release], dirs=('etc/apk/arch',))),
             ('the later copy counts', archive([release, arch, ('etc/apk/arch', 'x86_64\n')])),
             ('invalid UTF-8 in the release', archive([("etc/openwrt_release", b"DISTRIB_RELEASE='25\xff'\n"), arch]))]
    out = []
    with tempfile.TemporaryDirectory() as td:
        for name, data in cases:
            (Path(td) / 'mu300-openwrt.tar.gz').write_bytes(data)
            outcome = value_outcome(lambda: list(spec.payload_target(Path(td))))
            out.append({'name': name, 'tar_gz': base64.b64encode(data).decode(), 'expect': outcome})
    return out


def importlib_spec_installer():
    import importlib.util
    spec = importlib.util.spec_from_file_location('desktop_installer_vectors', TOP / 'desktop/installer.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def extension_vectors():
    load = [{'name': name, 'zip': base64.b64encode(data).decode(), 'expect': ext_load(data)}
            for name, data in extension_load_cases()]
    return {'load': load, 'compatibility': ext_compatibility_vectors(), 'groups': ext_group_vectors(),
            'origin': ext_origin_vectors(), 'payload_target': ext_target_vectors()}


def write(path, vectors):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'source': 'installer/engine/vectors/generate.py', 'vectors': vectors},
                               indent=1, ensure_ascii=False) + '\n', encoding='utf-8', newline='\n')
    print(f'{path}: {len(vectors)} vectors')


def check():
    data = json.loads(SIG_VECTORS.read_text(encoding='utf-8'))
    changed = []
    for v in data['vectors']:
        got = outcome(base64.b64decode(v['message']), v['armored'], v['signers'], v['namespace'], v['now'])
        if not same(v['expect'], got):
            changed.append((v['name'], v['expect'], got))
    for name, want, got in changed:
        print(f'{name}: stored {want}, Python now {got}', file=sys.stderr)
    print(f'{SIG_VECTORS.name}: {len(data["vectors"])} vectors, {len(changed)} changed')
    return ((1 if changed else 0) | check_profile() | check_bundle() | check_boot() | check_storage() |
            check_kind(TRANSPORT_VECTORS, transport_vectors()) | check_kind(DESKTOP_VECTORS, desktop_vectors()) |
            check_kind(MU300_VECTORS, mu300_vectors()) | check_kind(EVIDENCE_VECTORS, evidence_vectors()) |
            check_kind(REMOVAL_VECTORS, removal_vectors()) | check_kind(EXTENSION_VECTORS, extension_vectors()) |
            check_worker())


def growth_templates():
    """backend/android_growth_boot.py's device templates, which the Go engine embeds as internal/removal/growth/."""
    if str(TOP / 'installer') not in sys.path:
        sys.path.insert(0, str(TOP / 'installer'))
    from backend import android_growth_boot
    return {'wrapper.sh': android_growth_boot.WRAPPER, 'setup.sh': android_growth_boot.SETUP,
            'finish.sh': android_growth_boot.FINISH}


def check_worker():
    stored = (REMOVAL_DIR / 'worker.sh').read_bytes()
    same_worker = stored == removal_worker().encode()
    print(f'worker.sh: {"same as" if same_worker else "DIFFERS from"} backend/uninstall_worker.py WORKER')
    changed = [name for name, text in growth_templates().items()
               if (REMOVAL_DIR / 'growth' / name).read_bytes() != text.encode()]
    print(f'growth/: {"same as" if not changed else "DIFFERS from"} backend/android_growth_boot.py templates {changed or ""}')
    return 0 if same_worker and not changed else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('kind', nargs='?', choices=('sig', 'profile', 'bundle', 'boot', 'storage', 'transport', 'desktop',
                                                'mu300', 'evidence', 'removal', 'extension'))
    ap.add_argument('--check', action='store_true')
    ap.add_argument('--release-index', help='directory with a signed fusion-index.json')
    ap.add_argument('--extension-catalog', help='directory with a signed fusion-extensions.json')
    args = ap.parse_args(argv)
    if args.check:
        return check()
    if args.kind == 'sig':
        write(SIG_VECTORS, sig_vectors(args.release_index, args.extension_catalog))
        return 0
    if args.kind == 'profile':
        write_profile(PROFILE_VECTORS, profile_vectors())
        return 0
    if args.kind == 'bundle':
        write_bundle(bundle_vectors())
        return 0
    if args.kind == 'boot':
        write_boot(boot_vectors())
        return 0
    if args.kind == 'storage':
        write(STORAGE_VECTORS, storage_vectors())
        return 0
    if args.kind == 'transport':
        write(TRANSPORT_VECTORS, transport_vectors())
        return 0
    if args.kind == 'desktop':
        write(DESKTOP_VECTORS, desktop_vectors())
        return 0
    if args.kind == 'mu300':
        write(MU300_VECTORS, mu300_vectors())
        return 0
    if args.kind == 'evidence':
        write(EVIDENCE_VECTORS, evidence_vectors())
        return 0
    if args.kind == 'removal':
        (REMOVAL_DIR / 'worker.sh').write_bytes(removal_worker().encode())
        (REMOVAL_DIR / 'growth').mkdir(exist_ok=True)
        for name, text in growth_templates().items():
            (REMOVAL_DIR / 'growth' / name).write_bytes(text.encode())
        write(REMOVAL_VECTORS, removal_vectors())
        return 0
    if args.kind == 'extension':
        write(EXTENSION_VECTORS, extension_vectors())
        return 0
    ap.error('give a kind or --check')


if __name__ == '__main__':
    sys.exit(main())
