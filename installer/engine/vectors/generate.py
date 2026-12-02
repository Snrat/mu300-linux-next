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
    return (1 if changed else 0) | check_profile() | check_bundle()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('kind', nargs='?', choices=('sig', 'profile', 'bundle'))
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
    ap.error('give a kind or --check')


if __name__ == '__main__':
    sys.exit(main())
