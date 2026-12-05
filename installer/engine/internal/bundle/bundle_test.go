package bundle

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"flag"
	"io/fs"
	"os"
	"path/filepath"
	"reflect"
	"sort"
	"strings"
	"testing"
)

// testdata/vectors.json is this package's golden file: catalogs (made by the Python generator of the
// port, which also made testdata/bundle/) and the outcome this implementation gives each, plus the files
// each product of testdata/bundle composes to. `go test ./internal/bundle -run TestUpdate -update`
// rewrites the outcomes; review the diff.
var update = flag.Bool("update", false, "rewrite testdata/vectors.json from this implementation")

const vectorFile = "testdata/vectors.json"

// expect is a catalog's outcome: each product's identity, or the refusal.
type expect struct {
	Identities map[string]string `json:"identities,omitempty"`
	Error      *string           `json:"error,omitempty"`
}

type catalogCase struct {
	Name    string `json:"name"`
	Catalog string `json:"catalog"`
	Expect  expect `json:"expect"`
}

type vectors struct {
	Source  string                 `json:"source"`
	Cases   []catalogCase          `json:"cases"`
	Compose map[string][][2]string `json:"compose"`
}

func load(t *testing.T) vectors {
	t.Helper()
	data, err := os.ReadFile(vectorFile)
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

func outcome(text string) expect {
	catalog, err := ParseCatalog([]byte(text))
	if err != nil {
		message := err.Error()
		return expect{Error: &message}
	}
	identities := map[string]string{}
	for _, profile := range Profiles {
		id, err := catalog.Identity(profile)
		if err != nil {
			message := err.Error()
			return expect{Error: &message}
		}
		identities[profile] = id
	}
	return expect{Identities: identities}
}

func TestCatalogCases(t *testing.T) {
	for _, c := range load(t).Cases {
		got := outcome(c.Catalog)
		if !reflect.DeepEqual(got, c.Expect) {
			want, _ := json.Marshal(c.Expect)
			have, _ := json.Marshal(got)
			t.Errorf("%s:\n want %s\n have %s", c.Name, want, have)
		}
	}
}

// composed are the files PROFILE of testdata/bundle composes to: path and SHA-256, by path.
func composed(t *testing.T, catalog *Catalog, open Opener, profile string) [][2]string {
	t.Helper()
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
	return got
}

func TestCompose(t *testing.T) {
	want := load(t).Compose
	open := DirOpener(filepath.Join("testdata", "bundle"))
	catalog, err := LoadCatalog(open)
	if err != nil {
		t.Fatal(err)
	}
	for _, profile := range Profiles {
		if got := composed(t, catalog, open, profile); !reflect.DeepEqual(got, want[profile]) {
			t.Errorf("%s: composed %v, want %v", profile, got, want[profile])
		}
	}
}

// TestUpdate rewrites the golden file with -update: every outcome decided by this implementation.
func TestUpdate(t *testing.T) {
	if !*update {
		t.Skip("-update not given")
	}
	v := load(t)
	v.Source = "installer/engine/internal/bundle/bundle_test.go (go test -run TestUpdate -update)"
	for i := range v.Cases {
		v.Cases[i].Expect = outcome(v.Cases[i].Catalog)
	}
	open := DirOpener(filepath.Join("testdata", "bundle"))
	catalog, err := LoadCatalog(open)
	if err != nil {
		t.Fatal(err)
	}
	for _, profile := range Profiles {
		v.Compose[profile] = composed(t, catalog, open, profile)
	}
	var b bytes.Buffer
	e := json.NewEncoder(&b)
	e.SetEscapeHTML(false)
	e.SetIndent("", " ")
	if err := e.Encode(v); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(vectorFile, b.Bytes(), 0o644); err != nil {
		t.Fatal(err)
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
