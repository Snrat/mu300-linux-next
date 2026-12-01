"""Verify an SSH signature (ssh-keygen -Y sign) of a Fusion release, without dependencies.

The maintainer signs fusion-bundle.json with an Ed25519 key through ssh-agent:
    ssh-keygen -Y sign -f KEY.pub -n mu300-fusion-bundle fusion-bundle.json
The installer accepts the signature only from a key listed for that namespace in
its allowed-signers file (the format of ssh-keygen's ALLOWED SIGNERS: principals,
optional namespaces="..." and valid-after/valid-before="YYYYMMDD[HHMM[SS]]", then
the key). Ed25519 verification follows RFC 8032 (section 5.1.7) in plain Python, so
it works the same on every host and with any OpenSSH version, or none.

Standard library only and no package-relative imports: the installer backend
imports this module and each bundle ships the same file as fusion_signature.py.
"""
import base64
from datetime import datetime, timezone
import hashlib
import re

NAMESPACE = 'mu300-fusion-bundle'
ARMOR_BEGIN = '-----BEGIN SSH SIGNATURE-----'
ARMOR_END = '-----END SSH SIGNATURE-----'

# Ed25519 (RFC 8032)
P = 2 ** 255 - 19
L = 2 ** 252 + 27742317777372353535851937790883648493
D = -121665 * pow(121666, P - 2, P) % P
SQRT_M1 = pow(2, (P - 1) // 4, P)


def _add(a, b):
    x1, y1, z1, t1 = a
    x2, y2, z2, t2 = b
    A = (y1 - x1) * (y2 - x2) % P
    B = (y1 + x1) * (y2 + x2) % P
    C = 2 * t1 * t2 * D % P
    E = 2 * z1 * z2 % P
    e, f, g, h = B - A, E - C, E + C, B + A
    return (e * f % P, g * h % P, f * g % P, e * h % P)


def _multiply(scalar, point):
    result = (0, 1, 1, 0)
    while scalar:
        if scalar & 1:
            result = _add(result, point)
        point = _add(point, point)
        scalar >>= 1
    return result


def _equal(a, b):
    return (a[0] * b[2] - b[0] * a[2]) % P == 0 and (a[1] * b[2] - b[1] * a[2]) % P == 0


def _recover_x(y, sign):
    if y >= P:
        return None
    x2 = (y * y - 1) * pow(D * y * y + 1, P - 2, P) % P
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (P + 3) // 8, P)
    if (x * x - x2) % P:
        x = x * SQRT_M1 % P
    if (x * x - x2) % P:
        return None
    if x & 1 != sign:
        x = P - x
    return x


def _decompress(data):
    if len(data) != 32:
        return None
    y = int.from_bytes(data, 'little')
    sign, y = y >> 255, y & ((1 << 255) - 1)
    x = _recover_x(y, sign)
    return None if x is None else (x, y, 1, x * y % P)


_BY = 4 * pow(5, P - 2, P) % P
BASE = (_recover_x(_BY, 0), _BY, 1, _recover_x(_BY, 0) * _BY % P)


def ed25519_verify(public, message, signature):
    """True if SIGNATURE (64 bytes) is PUBLIC's (32 bytes) Ed25519 signature of MESSAGE."""
    if len(public) != 32 or len(signature) != 64:
        return False
    a = _decompress(public)
    r = _decompress(signature[:32])
    s = int.from_bytes(signature[32:], 'little')
    if a is None or r is None or s >= L:
        return False
    h = int.from_bytes(hashlib.sha512(signature[:32] + public + message).digest(), 'little') % L
    return _equal(_multiply(s, BASE), _add(r, _multiply(h, a)))


# SSH wire format (RFC 4251) and the SSHSIG blob (OpenSSH PROTOCOL.sshsig)
class _Reader:
    def __init__(self, data):
        self.data, self.at = data, 0

    def raw(self, size):
        if self.at + size > len(self.data):
            raise ValueError('Truncated SSH signature')
        piece = self.data[self.at:self.at + size]
        self.at += size
        return piece

    def uint32(self):
        return int.from_bytes(self.raw(4), 'big')

    def string(self):
        return self.raw(self.uint32())

    def done(self):
        if self.at != len(self.data):
            raise ValueError('Trailing data in SSH signature')


def _string(data):
    return len(data).to_bytes(4, 'big') + data


def ed25519_key(blob):
    reader = _Reader(blob)
    if reader.string() != b'ssh-ed25519':
        raise ValueError('Only ssh-ed25519 keys are accepted')
    key = reader.string()
    reader.done()
    if len(key) != 32:
        raise ValueError('Invalid Ed25519 key')
    return key


def parse_signature(armored):
    """(public key blob, namespace, hash algorithm, Ed25519 signature) of an armored SSH signature."""
    lines = [line.strip() for line in armored.strip().splitlines()]
    if len(lines) < 3 or lines[0] != ARMOR_BEGIN or lines[-1] != ARMOR_END:
        raise ValueError('Not an SSH signature')
    try:
        blob = base64.b64decode(''.join(lines[1:-1]), validate=True)
    except ValueError:
        raise ValueError('Invalid SSH signature encoding') from None
    reader = _Reader(blob)
    if reader.raw(6) != b'SSHSIG' or reader.uint32() != 1:
        raise ValueError('Unsupported SSH signature version')
    public, namespace = reader.string(), reader.string()
    reader.string()  # reserved
    algorithm, signature = reader.string(), reader.string()
    reader.done()
    inner = _Reader(signature)
    if inner.string() != b'ssh-ed25519':
        raise ValueError('Only ssh-ed25519 signatures are accepted')
    value = inner.string()
    inner.done()
    return public, namespace.decode('ascii', 'replace'), algorithm.decode('ascii', 'replace'), value


def _when(text, end):
    digits = re.fullmatch(r'(\d{8})(\d{4})?(\d{2})?', text)
    if not digits:
        raise ValueError('Invalid validity time in allowed signers: ' + text)
    stamp = datetime.strptime(digits.group(1) + (digits.group(2) or ('2359' if end else '0000'))
                              + (digits.group(3) or ('59' if end else '00')), '%Y%m%d%H%M%S')
    return stamp.replace(tzinfo=timezone.utc)


def _fields(line, number):
    """Whitespace-separated fields; a double-quoted part keeps its spaces and its quotes."""
    fields, current, quoted = [], '', False
    for char in line:
        if char == '"':
            quoted = not quoted
        if char.isspace() and not quoted:
            if current:
                fields.append(current)
                current = ''
        else:
            current += char
    if quoted:
        raise ValueError(f'allowed signers line {number}: unterminated quote')
    if current:
        fields.append(current)
    return fields


def _options(text, number):
    """The options field as ssh-keygen reads it: name[="value"] items separated by commas, no spaces."""
    options, at = {}, 0
    while at < len(text):
        end = at
        while end < len(text) and text[end] not in '=,':
            end += 1
        name, value, at = text[at:end].lower(), '', end
        if at < len(text) and text[at] == '=':
            if text[at + 1:at + 2] == '"':
                close = text.find('"', at + 2)
                value, at = text[at + 2:close], close + 1
            else:
                close = text.find(',', at + 1)
                close = len(text) if close < 0 else close
                value, at = text[at + 1:close], close
        if not name or name in options:
            raise ValueError(f'allowed signers line {number}: invalid or repeated option')
        options[name] = value
        if at < len(text):
            if text[at] != ',':
                raise ValueError(f'allowed signers line {number}: options are separated by commas')
            at += 1
    return options


def allowed_signers(text):
    """[(principal patterns, options, key blob)] from an allowed-signers file (ssh-ed25519 lines).

    The format is ssh-keygen's ALLOWED SIGNERS: principals, then one optional field of
    comma-separated options (namespaces="...",valid-after="..."), the key type and the key.
    A line ssh-keygen would not read is refused here too, so manual verification agrees.
    """
    entries = []
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        fields = _fields(line, number)
        if len(fields) < 3:
            raise ValueError(f'allowed signers line {number}: expected principals, key type and key')
        principals, rest = fields[0].strip('"'), fields[1:]
        options = {}
        if rest[0] != 'ssh-ed25519' and '=' in rest[0]:
            options = _options(rest.pop(0), number)
        if rest and '=' in rest[0]:
            raise ValueError(f'allowed signers line {number}: give the options as one comma-separated '
                             'field, as ssh-keygen reads them')
        if len(rest) < 2 or rest[0] != 'ssh-ed25519':
            raise ValueError(f'allowed signers line {number}: only ssh-ed25519 keys are accepted')
        key = base64.b64decode(rest[1], validate=True)
        ed25519_key(key)
        entries.append((principals.split(','), options, key))
    return entries


def verify(message, armored, signers, namespace=NAMESPACE, now=None):
    """Return the principal whose allowed key signed MESSAGE for NAMESPACE; raise ValueError otherwise."""
    public, signed_namespace, algorithm, value = parse_signature(armored)
    if signed_namespace != namespace:
        raise ValueError('Signature is for another purpose: ' + signed_namespace)
    hashes = {'sha512': hashlib.sha512, 'sha256': hashlib.sha256}
    if algorithm not in hashes:
        raise ValueError('Unsupported signature hash: ' + algorithm)
    now = now or datetime.now(timezone.utc)
    for principals, options, key in allowed_signers(signers):
        if key != public:
            continue
        if 'namespaces' in options and namespace not in options['namespaces'].split(','):
            continue
        if 'valid-after' in options and now < _when(options['valid-after'], False):
            raise ValueError('The signing key is not valid yet')
        if 'valid-before' in options and now > _when(options['valid-before'], True):
            raise ValueError('The signing key has expired')
        signed = (b'SSHSIG' + _string(namespace.encode()) + _string(b'') + _string(algorithm.encode())
                  + _string(hashes[algorithm](message).digest()))
        if not ed25519_verify(ed25519_key(public), signed, value):
            raise ValueError('Signature does not match the signed file')
        return principals[0]
    raise ValueError('The signing key is not an allowed Fusion release key')


SIGNATURE_MEMBER = 'fusion-bundle.json.sig'
SIGNERS_FILE = 'fusion-signers'


def check_bundle(catalog, armored, signers, allow_unsigned=False):
    """The principal that signed a bundle catalog (its exact bytes), or None for an unsigned bundle
    the caller explicitly allowed. A signature that does not verify is always refused."""
    if armored is None:
        if not allow_unsigned:
            raise ValueError('This Fusion bundle is not signed, so its origin cannot be verified; '
                             'only for a build you made yourself, add --allow-unsigned / '
                             '此通用包没有签名，无法验证来源；只有自己构建的包才可加 --allow-unsigned')
        return None
    return verify(catalog, armored, signers)
