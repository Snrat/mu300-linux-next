package main

import (
	"os"
	"path/filepath"
	"runtime"
	"testing"
)

// The command line keeps the bundle's own adb for every later command (a bundle's product is composed into
// the state folder, which has none); an adb only on PATH is not pinned.
func TestBundledADB(t *testing.T) {
	own := map[string]string{"windows": "tools/adb.exe", "darwin": "tools/macos/adb", "linux": "tools/linux/adb"}[runtime.GOOS]
	if own == "" {
		t.Skip("no bundled adb for " + runtime.GOOS)
	}
	if got := bundledADB(t.TempDir()); got != "" {
		t.Errorf("a folder without adb gives %q", got)
	}
	root := t.TempDir()
	path := filepath.Join(root, filepath.FromSlash(own))
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, nil, 0o755); err != nil {
		t.Fatal(err)
	}
	if got := bundledADB(root); got != path {
		t.Errorf("bundledADB = %q, want %q", got, path)
	}
}
