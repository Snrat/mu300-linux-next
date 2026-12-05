// Package canon writes the canonical JSON the engine hashes and compares: the same value always gives the
// same bytes, whichever order its maps were built in.
package canon

import (
	"bytes"
	"encoding/json"
	"fmt"
	"unicode/utf16"
)

// JSON is V as canonical JSON: object keys sorted (by their bytes) at every level, no spaces, numbers as
// they were written, and <, > and & as they are.
func JSON(v any) ([]byte, error) {
	data, err := json.Marshal(v)
	if err != nil {
		return nil, err
	}
	d := json.NewDecoder(bytes.NewReader(data))
	d.UseNumber()
	var plain any
	if err := d.Decode(&plain); err != nil {
		return nil, err
	}
	var b bytes.Buffer
	e := json.NewEncoder(&b)
	e.SetEscapeHTML(false)
	if err := e.Encode(plain); err != nil {
		return nil, err
	}
	return bytes.TrimSuffix(b.Bytes(), []byte{'\n'}), nil
}

// ASCII is V's canonical JSON in ASCII alone: every character above U+007E is written as a \uXXXX escape
// (lower-case hex, a UTF-16 surrogate pair above U+FFFF), so the text does not depend on how a reader
// handles non-ASCII. It is the form a bundle product's identity is hashed in; the release tooling's
// json.dumps(..., sort_keys=True, separators=(',', ':')) writes the same text for the same value.
func ASCII(v any) ([]byte, error) {
	data, err := JSON(v)
	if err != nil {
		return nil, err
	}
	var b bytes.Buffer
	for _, r := range string(data) { // valid UTF-8: the encoder wrote it
		switch {
		case r < 0x7f:
			b.WriteRune(r)
		case r < 0x10000:
			fmt.Fprintf(&b, `\u%04x`, r)
		default:
			hi, lo := utf16.EncodeRune(r)
			fmt.Fprintf(&b, `\u%04x\u%04x`, hi, lo)
		}
	}
	return b.Bytes(), nil
}

// Equal reports whether A and B have the same canonical JSON (neither failing to encode).
func Equal(a, b any) bool {
	x, errA := JSON(a)
	y, errB := JSON(b)
	return errA == nil && errB == nil && bytes.Equal(x, y)
}
