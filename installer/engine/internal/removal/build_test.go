package removal

import (
	"bytes"
	"compress/gzip"
	"encoding/hex"
	"encoding/json"
	"io"
	"os"
	"path/filepath"
	"reflect"
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/boot"
)

type spec struct {
	Kind string `json:"kind"`
	Seed uint32 `json:"seed"`
	Size int    `json:"size"`
	Hex  string `json:"hex"`
}

func (s spec) bytes(t *testing.T) []byte {
	switch s.Kind {
	case "hex":
		b, err := hex.DecodeString(s.Hex)
		if err != nil {
			t.Fatal(err)
		}
		return b
	case "xorshift":
		x := s.Seed
		if x == 0 {
			x = 1
		}
		out := make([]byte, s.Size)
		for i := range out {
			x ^= x << 13
			x ^= x >> 17
			x ^= x << 5
			out[i] = byte(x)
		}
		return out
	}
	t.Fatalf("unknown data kind %q", s.Kind)
	return nil
}

type vectorFile struct {
	Name string `json:"name"`
	Data spec   `json:"data"`
	Mode int    `json:"mode"`
}

// testdata/vectors.json: uninstall_boot.build as Python makes it (generate.py removal).
type buildVector struct {
	Name    string `json:"name"`
	Payload struct {
		Kernel spec         `json:"kernel"`
		Files  []vectorFile `json:"files"`
	} `json:"payload"`
	Files  []vectorFile `json:"files"`
	Slot   string       `json:"slot"`
	Expect struct {
		Value json.RawMessage `json:"value"`
		Error *string         `json:"error"`
		Exact bool            `json:"exact"`
	} `json:"expect"`
}

func template(t *testing.T) []byte {
	t.Helper()
	raw, err := os.ReadFile(filepath.Join("..", "boot", "testdata", "generic-template.img.gz"))
	if err != nil {
		t.Fatal(err)
	}
	z, err := gzip.NewReader(bytes.NewReader(raw))
	if err != nil {
		t.Fatal(err)
	}
	data, err := io.ReadAll(z)
	if err != nil {
		t.Fatal(err)
	}
	return data
}

// TestBuild compares the maintenance boot with Python's once both are decoded (their LZ4 bytes differ,
// contract D23), and the refusals.
func TestBuild(t *testing.T) {
	data, err := os.ReadFile(filepath.Join("testdata", "vectors.json"))
	if err != nil {
		t.Fatal(err)
	}
	var file struct {
		Vectors struct {
			Build []buildVector `json:"build"`
		} `json:"vectors"`
	}
	if err := json.Unmarshal(data, &file); err != nil || len(file.Vectors.Build) == 0 {
		t.Fatalf("vectors: %v", err)
	}
	tmpl := template(t)
	for _, v := range file.Vectors.Build {
		var overlay []boot.OverlayFile
		for _, f := range v.Payload.Files {
			overlay = append(overlay, boot.OverlayFile{Name: f.Name, Data: f.Data.bytes(t), Mode: f.Mode})
		}
		payload, err := boot.GenericPayload(v.Payload.Kernel.bytes(t), boot.Overlay(overlay))
		if err != nil {
			t.Fatal(err)
		}
		base, err := boot.GenericImage(tmpl, payload, nil)
		if err != nil {
			t.Fatal(err)
		}
		var files []File
		for _, f := range v.Files {
			files = append(files, File{f.Name, f.Data.bytes(t)})
		}
		image, err := Build(base, files, v.Slot)
		if v.Expect.Error != nil {
			if err == nil {
				t.Errorf("%s: Python fails (%s), the port succeeds", v.Name, *v.Expect.Error)
			} else if v.Expect.Exact && err.Error() != *v.Expect.Error {
				t.Errorf("%s: want %q, got %q", v.Name, *v.Expect.Error, err.Error())
			}
			continue
		}
		if err != nil {
			t.Errorf("%s: %v", v.Name, err)
			continue
		}
		described, err := boot.Describe(image)
		if err != nil {
			t.Fatalf("%s: %v", v.Name, err)
		}
		var want, got any
		json.Unmarshal(v.Expect.Value, &want)
		encoded, _ := json.Marshal(described)
		json.Unmarshal(encoded, &got)
		if !reflect.DeepEqual(want, got) {
			t.Errorf("%s:\n port   %s\n Python %s", v.Name, encoded, v.Expect.Value)
		}
	}
}
