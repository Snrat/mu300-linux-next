package evidence

import (
	"bytes"
	"compress/gzip"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"io"
	"os"
	"path/filepath"
	"reflect"
	"sort"
	"testing"
)

// testdata/vectors.json: Ext4Evidence on the stored images as Python decides (generate.py evidence).
type outcome struct {
	Value json.RawMessage `json:"value"`
	Error *string         `json:"error"`
	Exact bool            `json:"exact"`
}

type vector struct {
	Name           string   `json:"name"`
	Image          string   `json:"image"`
	Patches        [][2]any `json:"patches"`
	Capacity       int64    `json:"capacity"`
	PendingJournal bool     `json:"pending_journal"`
	Ops            [][]any  `json:"ops"`
	Expect         struct {
		Init    outcome   `json:"init"`
		Results []outcome `json:"results"`
	} `json:"expect"`
}

func image(t *testing.T, name string) []byte {
	t.Helper()
	raw, err := os.ReadFile(filepath.Join("testdata", name))
	if err != nil {
		t.Fatal(err)
	}
	r, err := gzip.NewReader(bytes.NewReader(raw))
	if err != nil {
		t.Fatal(err)
	}
	data, err := io.ReadAll(r)
	if err != nil {
		t.Fatal(err)
	}
	return data
}

func same(t *testing.T, name string, want outcome, value any, err error) {
	t.Helper()
	if want.Error != nil {
		if err == nil {
			t.Errorf("%s: Python fails (%s), the port succeeds", name, *want.Error)
		} else if want.Exact && err.Error() != *want.Error {
			t.Errorf("%s: want %q, got %q", name, *want.Error, err.Error())
		}
		return
	}
	if err != nil {
		t.Errorf("%s: Python succeeds, the port says %v", name, err)
		return
	}
	var a, b any
	json.Unmarshal(want.Value, &a)
	data, _ := json.Marshal(value)
	json.Unmarshal(data, &b)
	if !reflect.DeepEqual(a, b) {
		t.Errorf("%s:\n port   %s\n Python %s", name, data, want.Value)
	}
}

func TestExt4Vectors(t *testing.T) {
	data, err := os.ReadFile(filepath.Join("testdata", "vectors.json"))
	if err != nil {
		t.Fatal(err)
	}
	var file struct {
		Vectors struct {
			Ext4 []vector `json:"ext4"`
		} `json:"vectors"`
	}
	if err := json.Unmarshal(data, &file); err != nil {
		t.Fatal(err)
	}
	if len(file.Vectors.Ext4) == 0 {
		t.Fatal("no ext4 vectors")
	}
	digest := func(b []byte) string { s := sha256.Sum256(b); return hex.EncodeToString(s[:]) }
	for _, v := range file.Vectors.Ext4 {
		img := image(t, v.Image)
		for _, p := range v.Patches {
			at := int(p[0].(float64))
			value, _ := hex.DecodeString(p[1].(string))
			copy(img[at:], value)
		}
		read := func(offset, length int64) ([]byte, error) { return img[offset : offset+length], nil }
		fs, err := NewExt4(read, v.Capacity, v.PendingJournal)
		if v.Expect.Init.Error != nil || err != nil {
			same(t, v.Name+": init", v.Expect.Init, "ok", err)
			continue
		}
		if len(v.Ops) != len(v.Expect.Results) {
			t.Fatalf("%s: %d operations, %d results", v.Name, len(v.Ops), len(v.Expect.Results))
		}
		for i, op := range v.Ops {
			label := v.Name + ": " + op[0].(string)
			if len(op) > 1 {
				label += " " + op[1].(string)
			}
			switch op[0] {
			case "super":
				same(t, label, v.Expect.Results[i], map[string]any{"sha256": digest(fs.Super),
					"needs_recovery": fs.NeedsRecovery, "limit": fs.FilesystemLimit()}, nil)
			case "file":
				content, err := fs.File(op[1].(string), int64(op[2].(float64)))
				var value any
				if err == nil {
					value = map[string]any{"sha256": digest(content), "bytes": len(content)}
				}
				same(t, label, v.Expect.Results[i], value, err)
			case "directory":
				found, err := fs.Directory(op[1].(string))
				names := []string{}
				for name := range found {
					names = append(names, name)
				}
				sort.Strings(names)
				same(t, label, v.Expect.Results[i], map[string]any{"names": names}, err)
			}
		}
	}
}
