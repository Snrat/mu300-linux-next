package pkg

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func touch(t *testing.T, path string) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, []byte("{}"), 0o644); err != nil {
		t.Fatal(err)
	}
}

// A package is a folder with desktop/manifest.json (or an E5 files/device-profile.json); its desktop/ or
// files/ folder, or a folder holding exactly one package, leads to it. The host Python entry
// OpenWrt-Installer.py alone does not make a folder a package (D56).
func TestLocate(t *testing.T) {
	top := t.TempDir()
	root := filepath.Join(top, "release")
	touch(t, filepath.Join(root, "desktop", "manifest.json"))
	want, _ := filepath.EvalSymlinks(root)
	for _, selected := range []string{root, filepath.Join(root, "desktop"), top} {
		got, err := Locate(selected)
		if err != nil {
			t.Fatalf("%s: %v", selected, err)
		}
		if resolved, _ := filepath.EvalSymlinks(got); resolved != want {
			t.Errorf("%s: located %s, want %s", selected, got, want)
		}
	}
	entryOnly := filepath.Join(t.TempDir(), "old")
	touch(t, filepath.Join(entryOnly, "OpenWrt-Installer.py"))
	if _, err := Locate(entryOnly); err == nil || !strings.Contains(err.Error(), "No extracted OpenWrt package found") {
		t.Errorf("a folder with only the Python entry: %v", err)
	}
	touch(t, filepath.Join(top, "second", "desktop", "manifest.json"))
	if _, err := Locate(top); err == nil || !strings.Contains(err.Error(), "Multiple OpenWrt packages") {
		t.Errorf("two packages: %v", err)
	}
}
