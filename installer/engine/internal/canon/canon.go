// Package canon writes the canonical JSON the engine hashes and compares: the same value always gives the
// same bytes, whichever order its maps were built in.
package canon

import (
	"bytes"
	"encoding/json"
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

// Equal reports whether A and B have the same canonical JSON (neither failing to encode).
func Equal(a, b any) bool {
	x, errA := JSON(a)
	y, errB := JSON(b)
	return errA == nil && errB == nil && bytes.Equal(x, y)
}
