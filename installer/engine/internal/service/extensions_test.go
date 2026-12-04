package service

import (
	"strings"
	"testing"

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
	} {
		choices, err := requestChoices(c.method, c.choices)
		var records []any
		if err == nil {
			records, err = s.planExtensions(choices)
		}
		if c.want == "" && (err != nil || records != nil) || c.want != "" && (err == nil || !strings.Contains(err.Error(), c.want)) {
			t.Errorf("%s %v: %v %v", c.method, c.choices, records, err)
		}
	}
}

// The record keeps id, version, manifest hash, file and its SHA-256; the installation names the file in the
// image <id>-<version>.fusion-ext.zip.
func TestStagedExtensions(t *testing.T) {
	staged := stagedExtensions([]any{map[string]any{"id": "alpha", "version": "1.0-1", "manifest_sha256": "m",
		"file": "/x/alpha.fusion-ext.zip", "sha256": "s"}})
	if len(staged) != 1 || staged[0].Name != "alpha-1.0-1.fusion-ext.zip" || staged[0].File != "/x/alpha.fusion-ext.zip" ||
		staged[0].SHA256 != "s" {
		t.Fatalf("%+v", staged)
	}
	if stagedExtensions(nil) != nil {
		t.Fatal("no extensions")
	}
}
