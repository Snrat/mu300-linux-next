//go:build windows

package pkg

import (
	"os"
	"path/filepath"
	"testing"
	"time"
)

// staged is a composed directory with one file, held open (as a virus scanner holds a file it reads) until the
// returned function closes it.
func staged(t *testing.T) (staging, output string, release func()) {
	t.Helper()
	dir := t.TempDir()
	staging, output = filepath.Join(dir, "fusion-1", "package"), filepath.Join(dir, "identity")
	if err := os.MkdirAll(staging, 0o700); err != nil {
		t.Fatal(err)
	}
	file := filepath.Join(staging, "payload.bin")
	if err := os.WriteFile(file, []byte("composed"), 0o600); err != nil {
		t.Fatal(err)
	}
	held, err := os.Open(file)
	if err != nil {
		t.Fatal(err)
	}
	return staging, output, func() { held.Close() }
}

// Windows refuses the rename while a file of the directory is open (G5 observation 13), and renameDir tries
// again until the file is closed.
func TestRenameDirWaitsForAFileHeldOpen(t *testing.T) {
	staging, output, release := staged(t)
	err := os.Rename(staging, output)
	if err == nil || !transientRename(err) {
		release()
		t.Fatalf("a directory with an open file was renamed or refused otherwise: %v", err)
	}
	timer := time.AfterFunc(300*time.Millisecond, release)
	defer timer.Stop()
	start := time.Now()
	if err := renameDir(staging, output); err != nil {
		t.Fatalf("not renamed once the file was closed: %v", err)
	}
	if took := time.Since(start); took < 250*time.Millisecond {
		t.Fatalf("renamed after %v, before the file was closed", took)
	}
	if data, err := os.ReadFile(filepath.Join(output, "payload.bin")); err != nil || string(data) != "composed" {
		t.Fatalf("moved file: %q, %v", data, err)
	}
}

// A refusal that outlasts the pauses is returned, and any other error at once.
func TestRenameDirGivesUp(t *testing.T) {
	saved := renameWaits
	renameWaits = []time.Duration{10 * time.Millisecond, 10 * time.Millisecond}
	defer func() { renameWaits = saved }()
	staging, output, release := staged(t)
	defer release()
	start := time.Now()
	if err := renameDir(staging, output); err == nil || !transientRename(err) {
		t.Fatalf("held open throughout: %v", err)
	}
	if took := time.Since(start); took < 20*time.Millisecond {
		t.Fatalf("gave up after %v, before the pauses", took)
	}
	release()
	start = time.Now()
	missing := filepath.Join(filepath.Dir(output), "no-such-directory", "identity")
	if err := renameDir(staging, missing); err == nil || transientRename(err) {
		t.Fatalf("rename into a missing directory: %v", err)
	}
	if took := time.Since(start); took >= 10*time.Millisecond {
		t.Fatalf("another error waited %v", took)
	}
}
