package adb

import (
	"os"
	"path/filepath"
	"runtime"
	"testing"
)

// A bundle carries an adb for each computer; Find takes this computer's, before one in platform-tools/ or on
// PATH.
func TestFindTakesTheBundlesADBForThisComputer(t *testing.T) {
	own := map[string]string{"windows": "tools/adb.exe", "darwin": "tools/macos/adb", "linux": "tools/linux/adb"}[runtime.GOOS]
	if own == "" {
		t.Skip("no bundled adb for " + runtime.GOOS)
	}
	root := t.TempDir()
	for _, name := range []string{"tools/adb.exe", "tools/macos/adb", "tools/linux/adb", "platform-tools/adb", "platform-tools/adb.exe"} {
		path := filepath.Join(root, filepath.FromSlash(name))
		if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(path, nil, 0o755); err != nil {
			t.Fatal(err)
		}
	}
	got, err := Find(root)
	if err != nil || got != filepath.Join(root, filepath.FromSlash(own)) {
		t.Fatalf("Find = %q, %v; want %s", got, err, own)
	}
}
