package bundle

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"io/fs"
	"os"
	"path/filepath"
	"reflect"
	"sort"
	"strings"
	"testing"
)

type vectors struct {
	Cases []struct {
		Name    string `json:"name"`
		Catalog string `json:"catalog"`
		Expect  struct {
			Identities map[string]string `json:"identities"`
			Error      *string           `json:"error"`
			Exact      bool              `json:"exact"`
		} `json:"expect"`
	} `json:"cases"`
	Compose map[string][][2]string `json:"compose"`
}

func load(t *testing.T) vectors {
	t.Helper()
	data, err := os.ReadFile(filepath.Join("testdata", "vectors.json"))
	if err != nil {
		t.Fatal(err)
	}
	var v vectors
	if err := json.Unmarshal(data, &v); err != nil {
		t.Fatal(err)
	}
	if len(v.Cases) < 60 {
		t.Fatalf("only %d cases", len(v.Cases))
	}
	return v
}

// installer/backend/fusion_components.py (check_catalog, identity) decided every case.
func TestCatalogCasesAgreeWithPython(t *testing.T) {
	for _, c := range load(t).Cases {
		t.Run(c.Name, func(t *testing.T) {
			catalog, err := ParseCatalog([]byte(c.Catalog))
			if c.Expect.Error != nil {
				if err == nil {
					t.Fatalf("want error %q, the port accepted the catalog", *c.Expect.Error)
				}
				if c.Expect.Exact && err.Error() != *c.Expect.Error {
					t.Fatalf("want error %q, got %q", *c.Expect.Error, err.Error())
				}
				return
			}
			if err != nil {
				t.Fatalf("Python accepts the catalog, the port says %v", err)
			}
			for profile, want := range c.Expect.Identities {
				got, err := catalog.Identity(profile)
				if err != nil || got != want {
					t.Errorf("%s identity %s %v, Python %s", profile, got, err, want)
				}
			}
		})
	}
}

// compose writes the same installer directory as the Python implementation, file for file.
func TestComposeAgreesWithPython(t *testing.T) {
	want := load(t).Compose
	root := filepath.Join("testdata", "bundle")
	open := DirOpener(root)
	catalog, err := LoadCatalog(open)
	if err != nil {
		t.Fatal(err)
	}
	for _, profile := range Profiles {
		staging := t.TempDir()
		if err := catalog.Compose(open, profile, staging); err != nil {
			t.Fatalf("%s: %v", profile, err)
		}
		var got [][2]string
		filepath.WalkDir(staging, func(path string, d fs.DirEntry, err error) error {
			if err == nil && !d.IsDir() {
				data, _ := os.ReadFile(path)
				sum := sha256.Sum256(data)
				rel, _ := filepath.Rel(staging, path)
				got = append(got, [2]string{filepath.ToSlash(rel), hex.EncodeToString(sum[:])})
			}
			return nil
		})
		sort.Slice(got, func(i, j int) bool { return got[i][0] < got[j][0] })
		if !reflect.DeepEqual(got, want[profile]) {
			t.Errorf("%s: composed %v, Python %v", profile, got, want[profile])
		}
	}
}

func TestComposeRefusesDamagedComponents(t *testing.T) {
	root := filepath.Join("testdata", "bundle")
	catalog, err := LoadCatalog(DirOpener(root))
	if err != nil {
		t.Fatal(err)
	}
	victim := catalog.Products["mu300"].Files[1].SHA256
	damaged := t.TempDir()
	copyTree(t, root, damaged)
	path := filepath.Join(damaged, "components", victim)
	data, _ := os.ReadFile(path)
	data[0] ^= 1
	os.WriteFile(path, data, 0o644)
	err = catalog.Compose(DirOpener(damaged), "mu300", t.TempDir())
	if err == nil || err.Error() != "Fusion component checksum mismatch: "+victim {
		t.Fatalf("a damaged component must stop composing: %v", err)
	}
	os.WriteFile(path, append(data, 0), 0o644)
	if err := catalog.Compose(DirOpener(damaged), "mu300", t.TempDir()); err == nil ||
		!strings.Contains(err.Error(), "too large") {
		t.Fatalf("a component larger than declared must be refused before reading: %v", err)
	}
	staging := t.TempDir()
	if err := catalog.Compose(DirOpener(root), "mu300", staging); err != nil {
		t.Fatal(err)
	}
	if err := catalog.Compose(DirOpener(root), "mu300", staging); err == nil {
		t.Fatal("composing over existing files must fail, never overwrite")
	}
}

func copyTree(t *testing.T, from, to string) {
	t.Helper()
	filepath.WalkDir(from, func(path string, d fs.DirEntry, err error) error {
		if err != nil {
			t.Fatal(err)
		}
		rel, _ := filepath.Rel(from, path)
		target := filepath.Join(to, rel)
		if d.IsDir() {
			return os.MkdirAll(target, 0o755)
		}
		data, err := os.ReadFile(path)
		if err != nil {
			t.Fatal(err)
		}
		return os.WriteFile(target, data, 0o644)
	})
}

// With FUSION_TEST_BUNDLE set to an extracted signed release bundle, the real catalog is checked and
// every product composed; the root filesystem archives must hash to the catalog's values.
func TestRealBundle(t *testing.T) {
	root := os.Getenv("FUSION_TEST_BUNDLE")
	if root == "" {
		t.Skip("FUSION_TEST_BUNDLE is not set")
	}
	open := DirOpener(root)
	catalog, err := LoadCatalog(open)
	if err != nil {
		t.Fatal(err)
	}
	for _, profile := range Profiles {
		if err := catalog.Compose(open, profile, t.TempDir()); err != nil {
			t.Fatalf("%s: %v", profile, err)
		}
	}
}
