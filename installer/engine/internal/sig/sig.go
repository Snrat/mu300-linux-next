// Package sig verifies the SSH signatures (ssh-keygen -Y sign) of Fusion releases: bundle catalogs,
// release indexes, extension manifests and extension catalogs.
//
// It is a port of installer/backend/fusion_signature.py and must decide every input the same way:
// the same allowed-signers format (ssh-keygen's ALLOWED SIGNERS, ssh-ed25519 keys only), the same
// order of checks and the same refusals. The vectors in testdata/ are produced by that Python module
// (installer/engine/vectors/generate.py) and the tests here must agree with every one of them.
package sig

import (
	"bytes"
	"crypto/ed25519"
	"crypto/sha256"
	"crypto/sha512"
	"encoding/base64"
	"encoding/binary"
	"errors"
	"fmt"
	"math/big"
	"regexp"
	"strings"
	"time"
	"unicode"
)

// Namespaces of the release key (installer/backend/fusion-signers lists the ones each key may sign).
const (
	NamespaceBundle     = "mu300-fusion-bundle"
	NamespaceIndex      = "mu300-fusion-index"
	NamespaceExtension  = "mu300-fusion-extension"
	NamespaceExtensions = "mu300-fusion-extensions"

	armorBegin = "-----BEGIN SSH SIGNATURE-----"
	armorEnd   = "-----END SSH SIGNATURE-----"
)

// Error is every refusal of this package; Message is the text the Python module raises.
type Error struct{ Message string }

func (e *Error) Error() string { return e.Message }

func fail(format string, args ...any) error { return &Error{Message: fmt.Sprintf(format, args...)} }

var errTruncated = fail("Truncated SSH signature")

type reader struct {
	data []byte
	at   int
}

func (r *reader) raw(size int) ([]byte, error) {
	if size < 0 || r.at+size > len(r.data) {
		return nil, errTruncated
	}
	piece := r.data[r.at : r.at+size]
	r.at += size
	return piece, nil
}

func (r *reader) uint32() (uint32, error) {
	b, err := r.raw(4)
	if err != nil {
		return 0, err
	}
	return binary.BigEndian.Uint32(b), nil
}

func (r *reader) str() ([]byte, error) {
	n, err := r.uint32()
	if err != nil {
		return nil, err
	}
	if uint64(n) > uint64(len(r.data)) {
		return nil, errTruncated
	}
	return r.raw(int(n))
}

func (r *reader) done() error {
	if r.at != len(r.data) {
		return fail("Trailing data in SSH signature")
	}
	return nil
}

func wire(data []byte) []byte {
	out := make([]byte, 4+len(data))
	binary.BigEndian.PutUint32(out, uint32(len(data)))
	copy(out[4:], data)
	return out
}

// strictBase64 decodes like Python's base64.b64decode(validate=True): any character outside the
// alphabet (newlines included, which Go's decoder would skip) is an error.
func strictBase64(text string) ([]byte, error) {
	for _, c := range text {
		if !(c >= 'A' && c <= 'Z' || c >= 'a' && c <= 'z' || c >= '0' && c <= '9' || c == '+' || c == '/' || c == '=') {
			return nil, errors.New("non-base64 character")
		}
	}
	return base64.StdEncoding.Strict().DecodeString(text)
}

// Ed25519Key returns the 32-byte key of an ssh-ed25519 public key blob.
func Ed25519Key(blob []byte) ([]byte, error) {
	r := &reader{data: blob}
	kind, err := r.str()
	if err != nil {
		return nil, err
	}
	if string(kind) != "ssh-ed25519" {
		return nil, fail("Only ssh-ed25519 keys are accepted")
	}
	key, err := r.str()
	if err != nil {
		return nil, err
	}
	if err := r.done(); err != nil {
		return nil, err
	}
	if len(key) != 32 {
		return nil, fail("Invalid Ed25519 key")
	}
	return key, nil
}

// Signature is a parsed armored SSH signature.
type Signature struct {
	Public    []byte // the signer's public key blob
	Namespace string
	Algorithm string // the message hash: sha512 or sha256
	Value     []byte // the 64-byte Ed25519 signature
}

// ParseSignature parses an armored SSH signature (OpenSSH PROTOCOL.sshsig, version 1, ssh-ed25519).
func ParseSignature(armored string) (*Signature, error) {
	var lines []string
	for _, line := range splitLines(strings.TrimFunc(armored, unicode.IsSpace)) {
		lines = append(lines, strings.TrimFunc(line, unicode.IsSpace))
	}
	if len(lines) < 3 || lines[0] != armorBegin || lines[len(lines)-1] != armorEnd {
		return nil, fail("Not an SSH signature")
	}
	blob, err := strictBase64(strings.Join(lines[1:len(lines)-1], ""))
	if err != nil {
		return nil, fail("Invalid SSH signature encoding")
	}
	r := &reader{data: blob}
	magic, err := r.raw(6)
	if err != nil {
		return nil, err
	}
	if string(magic) != "SSHSIG" { // checked before the version is read, as Python's `or` short-circuits
		return nil, fail("Unsupported SSH signature version")
	}
	version, err := r.uint32()
	if err != nil {
		return nil, err
	}
	if version != 1 {
		return nil, fail("Unsupported SSH signature version")
	}
	var parts [5][]byte
	for i := range parts {
		if parts[i], err = r.str(); err != nil {
			return nil, err
		}
	}
	if err := r.done(); err != nil {
		return nil, err
	}
	inner := &reader{data: parts[4]}
	kind, err := inner.str()
	if err != nil {
		return nil, err
	}
	if string(kind) != "ssh-ed25519" {
		return nil, fail("Only ssh-ed25519 signatures are accepted")
	}
	value, err := inner.str()
	if err != nil {
		return nil, err
	}
	if err := inner.done(); err != nil {
		return nil, err
	}
	return &Signature{Public: parts[0], Namespace: asciiReplace(parts[1]), Algorithm: asciiReplace(parts[3]), Value: value}, nil
}

// asciiReplace decodes like Python's bytes.decode('ascii', 'replace').
func asciiReplace(b []byte) string {
	var s strings.Builder
	for _, c := range b {
		if c < 0x80 {
			s.WriteByte(c)
		} else {
			s.WriteRune('�')
		}
	}
	return s.String()
}

// splitLines splits like Python's str.splitlines(): \n, \r, \r\n, \v, \f, \x1c-\x1e, \x85, U+2028, U+2029.
func splitLines(text string) []string {
	var lines []string
	runes := []rune(text)
	start := 0
	for i := 0; i < len(runes); i++ {
		switch runes[i] {
		case '\n', '\v', '\f', 0x1c, 0x1d, 0x1e, 0x85, 0x2028, 0x2029:
			lines = append(lines, string(runes[start:i]))
			start = i + 1
		case '\r':
			lines = append(lines, string(runes[start:i]))
			if i+1 < len(runes) && runes[i+1] == '\n' {
				i++
			}
			start = i + 1
		}
	}
	if start < len(runes) {
		lines = append(lines, string(runes[start:]))
	}
	return lines
}

var p25519 = new(big.Int).Sub(new(big.Int).Lsh(big.NewInt(1), 255), big.NewInt(19))

// Ed25519Verify reports whether signature is public's Ed25519 signature of message (RFC 8032, the
// cofactorless equation, as the Python module and crypto/ed25519 both check it). Like the Python
// implementation it refuses the public key encodings crypto/ed25519 alone would accept: a y coordinate
// not below p, and x = 0 with the sign bit set (y = 1 or y = p - 1).
func Ed25519Verify(public, message, signature []byte) bool {
	if len(public) != 32 || len(signature) != 64 {
		return false
	}
	y := make([]byte, 32)
	for i, b := range public {
		y[31-i] = b
	}
	sign := y[0]>>7 == 1
	y[0] &= 0x7f
	value := new(big.Int).SetBytes(y)
	if value.Cmp(p25519) >= 0 {
		return false
	}
	if sign && (value.Cmp(big.NewInt(1)) == 0 || value.Cmp(new(big.Int).Sub(p25519, big.NewInt(1))) == 0) {
		return false
	}
	return ed25519.Verify(ed25519.PublicKey(public), message, signature)
}

var whenRE = regexp.MustCompile(`^(\d{8})(\d{4})?(\d{2})?$`)

// when reads a valid-after / valid-before time exactly as the Python module does (UTC).
func when(text string, end bool) (time.Time, error) {
	m := whenRE.FindStringSubmatch(text)
	if m == nil {
		return time.Time{}, fail("Invalid validity time in allowed signers: %s", text)
	}
	hm, sec := m[2], m[3]
	if hm == "" {
		hm = "0000"
		if end {
			hm = "2359"
		}
	}
	if sec == "" {
		sec = "00"
		if end {
			sec = "59"
		}
	}
	stamp, err := time.Parse("20060102150405", m[1]+hm+sec)
	if err != nil {
		return time.Time{}, fail("time data %q does not match format '%%Y%%m%%d%%H%%M%%S'", m[1]+hm+sec)
	}
	return stamp, nil
}

// fields splits on whitespace; a double-quoted part keeps its spaces and its quotes.
func fields(line string, number int) ([]string, error) {
	var out []string
	var current strings.Builder
	quoted := false
	for _, c := range line {
		if c == '"' {
			quoted = !quoted
		}
		if unicode.IsSpace(c) && !quoted {
			if current.Len() > 0 {
				out = append(out, current.String())
				current.Reset()
			}
		} else {
			current.WriteRune(c)
		}
	}
	if quoted {
		return nil, fail("allowed signers line %d: unterminated quote", number)
	}
	if current.Len() > 0 {
		out = append(out, current.String())
	}
	return out, nil
}

// options reads the options field as ssh-keygen does: name[="value"] items separated by commas.
func options(text string, number int) (map[string]string, error) {
	opts := map[string]string{}
	invalid := fail("allowed signers line %d: invalid or repeated option", number)
	at := 0
	for at < len(text) {
		end := at
		for end < len(text) && text[end] != '=' && text[end] != ',' {
			end++
		}
		name, value := strings.ToLower(text[at:end]), ""
		at = end
		if at < len(text) && text[at] == '=' {
			if at+1 < len(text) && text[at+1] == '"' {
				close := strings.IndexByte(text[at+2:], '"')
				if close < 0 {
					// Python: find() returns -1, so the value is text[at+2:-1] and parsing goes on from
					// index 0, where the next check refuses the field (it does not start with a comma).
					if at+2 < len(text)-1 {
						value = text[at+2 : len(text)-1]
					}
					at = 0
				} else {
					value, at = text[at+2:at+2+close], at+2+close+1
				}
			} else {
				close := strings.IndexByte(text[at+1:], ',')
				if close < 0 {
					value, at = text[at+1:], len(text)
				} else {
					value, at = text[at+1:at+1+close], at+1+close
				}
			}
		}
		if _, seen := opts[name]; name == "" || seen {
			return nil, invalid
		}
		opts[name] = value
		if at < len(text) {
			if text[at] != ',' {
				return nil, fail("allowed signers line %d: options are separated by commas", number)
			}
			at++
		}
	}
	return opts, nil
}

// Signer is one line of an allowed-signers file.
type Signer struct {
	Principals []string
	Options    map[string]string
	Key        []byte // the public key blob
}

// AllowedSigners parses an allowed-signers file. A line ssh-keygen would not read is refused.
func AllowedSigners(text string) ([]Signer, error) {
	var entries []Signer
	for i, line := range splitLines(text) {
		number := i + 1
		line = strings.TrimFunc(line, unicode.IsSpace)
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		fs, err := fields(line, number)
		if err != nil {
			return nil, err
		}
		if len(fs) < 3 {
			return nil, fail("allowed signers line %d: expected principals, key type and key", number)
		}
		principals, rest := strings.Trim(fs[0], `"`), fs[1:]
		opts := map[string]string{}
		if rest[0] != "ssh-ed25519" && strings.Contains(rest[0], "=") {
			if opts, err = options(rest[0], number); err != nil {
				return nil, err
			}
			rest = rest[1:]
		}
		if len(rest) > 0 && strings.Contains(rest[0], "=") {
			return nil, fail("allowed signers line %d: give the options as one comma-separated field, as ssh-keygen reads them", number)
		}
		if len(rest) < 2 || rest[0] != "ssh-ed25519" {
			return nil, fail("allowed signers line %d: only ssh-ed25519 keys are accepted", number)
		}
		key, err := strictBase64(rest[1])
		if err != nil {
			return nil, fail("Incorrect padding")
		}
		if _, err := Ed25519Key(key); err != nil {
			return nil, err
		}
		entries = append(entries, Signer{Principals: strings.Split(principals, ","), Options: opts, Key: key})
	}
	return entries, nil
}

// Verify returns the principal whose allowed key signed message for namespace, or an error. now is
// the time the validity options are checked against (the current time when zero).
func Verify(message []byte, armored, signers, namespace string, now time.Time) (string, error) {
	s, err := ParseSignature(armored)
	if err != nil {
		return "", err
	}
	if s.Namespace != namespace {
		return "", fail("Signature is for another purpose: %s", s.Namespace)
	}
	var digest []byte
	switch s.Algorithm {
	case "sha512":
		d := sha512.Sum512(message)
		digest = d[:]
	case "sha256":
		d := sha256.Sum256(message)
		digest = d[:]
	default:
		return "", fail("Unsupported signature hash: %s", s.Algorithm)
	}
	if now.IsZero() {
		now = time.Now().UTC()
	}
	entries, err := AllowedSigners(signers)
	if err != nil {
		return "", err
	}
	for _, e := range entries {
		if !bytes.Equal(e.Key, s.Public) {
			continue
		}
		if ns, ok := e.Options["namespaces"]; ok && !contains(strings.Split(ns, ","), namespace) {
			continue
		}
		if v, ok := e.Options["valid-after"]; ok {
			t, err := when(v, false)
			if err != nil {
				return "", err
			}
			if now.Before(t) {
				return "", fail("The signing key is not valid yet")
			}
		}
		if v, ok := e.Options["valid-before"]; ok {
			t, err := when(v, true)
			if err != nil {
				return "", err
			}
			if now.After(t) {
				return "", fail("The signing key has expired")
			}
		}
		key, err := Ed25519Key(s.Public)
		if err != nil {
			return "", err
		}
		signed := append([]byte("SSHSIG"), wire([]byte(namespace))...)
		signed = append(signed, wire(nil)...)
		signed = append(signed, wire([]byte(s.Algorithm))...)
		signed = append(signed, wire(digest)...)
		if !Ed25519Verify(key, signed, s.Value) {
			return "", fail("Signature does not match the signed file")
		}
		return e.Principals[0], nil
	}
	return "", fail("The signing key is not an allowed Fusion release key")
}

func contains(list []string, item string) bool {
	for _, v := range list {
		if v == item {
			return true
		}
	}
	return false
}

// CheckBundle returns the principal that signed a bundle catalog (its exact bytes), or "" for an
// unsigned bundle the caller explicitly allowed (armored == nil). A signature that does not verify is
// always refused.
func CheckBundle(catalog []byte, armored *string, signers string, allowUnsigned bool, now time.Time) (string, error) {
	if armored == nil {
		if !allowUnsigned {
			return "", fail("This Fusion bundle is not signed, so its origin cannot be verified; " +
				"only for a build you made yourself, add --allow-unsigned / " +
				"此通用包没有签名，无法验证来源；只有自己构建的包才可加 --allow-unsigned")
		}
		return "", nil
	}
	return Verify(catalog, *armored, signers, NamespaceBundle, now)
}
