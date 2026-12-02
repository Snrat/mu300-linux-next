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
        if got != v['expect']:
            changed.append((v['name'], v['expect'], got))
    for name, want, got in changed:
        print(f'{name}: stored {want}, Python now {got}', file=sys.stderr)
    print(f'{SIG_VECTORS.name}: {len(data["vectors"])} vectors, {len(changed)} changed')
    return 1 if changed else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('kind', nargs='?', choices=('sig',))
    ap.add_argument('--check', action='store_true')
    ap.add_argument('--release-index', help='directory with a signed fusion-index.json')
    ap.add_argument('--extension-catalog', help='directory with a signed fusion-extensions.json')
    args = ap.parse_args(argv)
    if args.check:
        return check()
    if args.kind == 'sig':
        write(SIG_VECTORS, sig_vectors(args.release_index, args.extension_catalog))
        return 0
    ap.error('give a kind or --check')


if __name__ == '__main__':
    sys.exit(main())
