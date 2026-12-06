package service

import (
	"strings"
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/extension"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// requestChoices are the typed choices of a plan request's METHOD and the other CHOICES.
func requestChoices(method string, choices map[string]any) (txn.Choices, error) {
	request := map[string]any{"method": method}
	for k, v := range choices {
		request[k] = v
	}
	return txn.ParseChoices(request)
}

// The plan's extension options (D29) are checked before any file is read or the device is probed.
func TestPlanExtensionOptions(t *testing.T) {
	s := &Service{}
	for _, c := range []struct {
		method  string
		choices map[string]any
		want    string
	}{
		{"part", map[string]any{}, ""},
		{"boot", map[string]any{"extensions": []any{}}, ""},
		{"part", map[string]any{"extensions": "a.zip"}, "extensions must list extension package files"},
		{"part", map[string]any{"extensions": []any{""}}, "extensions must list extension package files"},
		{"part", map[string]any{"extensions": []any{5}}, "extensions must list extension package files"},
		{"part", map[string]any{"extensions": []any{"a.zip"}, "allow_unsigned_extensions": "yes"}, "accepts only true"},
		{"part", map[string]any{"extensions": []any{"a.zip"}, "allow_unsigned_extensions": false}, "accepts only true"},
		{"uninstall", map[string]any{"extensions": []any{"a.zip"}}, "go into a new installation or a reinstall only"},
		{"boot", map[string]any{"extensions": []any{"a.zip"}}, "go into a new installation or a reinstall only"},
		{"tf", map[string]any{"extensions": []any{"a.zip"}}, "Verify package first"},
		{"part", map[string]any{"extension_ids": []any{"alpha"}}, "extension_ids choose from the bundles in extensions"},
		{"boot", map[string]any{"extension_ids": []any{"alpha"}}, "extension_ids choose from the bundles in extensions"},
		{"part", map[string]any{"extension_ids": []any{}}, ""},
	} {
		choices, err := requestChoices(c.method, c.choices)
		var records []txn.Extension
		if err == nil {
			records, err = s.planExtensions(choices)
		}
		if c.want == "" && (err != nil || records != nil) || c.want != "" && (err == nil || !strings.Contains(err.Error(), c.want)) {
			t.Errorf("%s %v: %v %v", c.method, c.choices, records, err)
		}
	}
}

// The record keeps id, version, manifest hash, file and its SHA-256; the installation names the file in the
// image <id>-<version>.fusion-ext.zip. A package of a bundle keeps the bundle and its name there (D66).
func TestStagedExtensions(t *testing.T) {
	staged := stagedExtensions([]txn.Extension{{ID: "alpha", Version: "1.0-1", ManifestSHA256: "m",
		File: "/x/alpha.fusion-ext.zip", SHA256: "s"}, {ID: "beta", Version: "2", ManifestSHA256: "m",
		File: "/x/fusion-extensions-bundle.zip", Member: "beta-2.fusion-ext.zip", SHA256: "t"}})
	if len(staged) != 2 || staged[0].Name != "alpha-1.0-1.fusion-ext.zip" || staged[0].File != "/x/alpha.fusion-ext.zip" ||
		staged[0].SHA256 != "s" || staged[0].Member != "" || staged[1].Member != "beta-2.fusion-ext.zip" ||
		staged[1].Name != "beta-2.fusion-ext.zip" || staged[1].File != "/x/fusion-extensions-bundle.zip" {
		t.Fatalf("%+v", staged)
	}
	if stagedExtensions(nil) != nil {
		t.Fatal("no extensions")
	}
}

// A bundle offers its packages; the plan takes every package file and the bundle packages named by id, and
// refuses an id no bundle offers and a bundle nothing is taken from (D66).
func TestChosenExtensions(t *testing.T) {
	item := func(id, file, member string) Imported {
		return Imported{Ext: &extension.Extension{ID: id, Name: id}, File: file, Member: member}
	}
	pool := []Imported{item("tool", "/x/tool.zip", ""), item("alpha", "/x/b.zip", "alpha-1.fusion-ext.zip"),
		item("beta", "/x/b.zip", "beta-1.fusion-ext.zip"), item("gamma", "/y/c.zip", "gamma-1.fusion-ext.zip")}
	ids := func(list []Imported) string {
		var out []string
		for _, i := range list {
			out = append(out, i.Ext.ID)
		}
		return strings.Join(out, ",")
	}
	if got, err := chosenExtensions(pool, []string{"gamma", "beta"}); err != nil || ids(got) != "tool,beta,gamma" {
		t.Fatalf("%s %v", ids(got), err)
	}
	if _, err := chosenExtensions(pool, []string{"beta"}); err == nil || !strings.Contains(err.Error(), "Name the extension to install from c.zip") {
		t.Fatalf("nothing from c.zip: %v", err)
	}
	if _, err := chosenExtensions(pool, []string{"beta", "gamma", "tool"}); err == nil || !strings.Contains(err.Error(), "No bundle given offers tool") {
		t.Fatalf("a package file is no bundle: %v", err)
	}
	if got, err := chosenExtensions(pool[:1], nil); err != nil || ids(got) != "tool" {
		t.Fatalf("%s %v", ids(got), err)
	}
}
