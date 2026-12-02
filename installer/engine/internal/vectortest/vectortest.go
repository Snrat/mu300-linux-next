// Package vectortest reads the vector files of installer/engine/vectors/generate.py for the tests.
package vectortest

import (
	"bytes"
	"encoding/json"
	"os"
	"testing"
)

// Expect is a vector's outcome in Python: a value, or an error whose text counts when Exact.
type Expect struct {
	Value json.RawMessage `json:"value"`
	Error *string         `json:"error"`
	Exact bool            `json:"exact"`
}

// Load reads PATH's "vectors" into V.
func Load(t *testing.T, path string, v any) {
	t.Helper()
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	var file struct {
		Vectors json.RawMessage `json:"vectors"`
	}
	if err := json.Unmarshal(data, &file); err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(file.Vectors, v); err != nil {
		t.Fatal(err)
	}
}

// Canonical is V as JSON with sorted keys and numbers as written, for comparing values.
func Canonical(t *testing.T, v any) string {
	t.Helper()
	data, err := json.Marshal(v)
	if err != nil {
		t.Fatal(err)
	}
	d := json.NewDecoder(bytes.NewReader(data))
	d.UseNumber()
	var generic any
	if err := d.Decode(&generic); err != nil {
		t.Fatal(err)
	}
	out, err := json.Marshal(generic)
	if err != nil {
		t.Fatal(err)
	}
	return string(out)
}

// Check compares GOT and ERR with EXPECT and reports the difference as NAME.
func Check(t *testing.T, name string, expect Expect, got any, err error) {
	t.Helper()
	if expect.Error != nil {
		if err == nil {
			t.Errorf("%s: Python fails (%s), Go gives %s", name, *expect.Error, Canonical(t, got))
		} else if expect.Exact && err.Error() != *expect.Error {
			t.Errorf("%s: error %q, Python %q", name, err.Error(), *expect.Error)
		}
		return
	}
	if err != nil {
		t.Errorf("%s: Go fails (%v), Python gives %s", name, err, expect.Value)
		return
	}
	if want, have := Canonical(t, expect.Value), Canonical(t, got); want != have {
		t.Errorf("%s:\n go     %s\n python %s", name, have, want)
	}
}
