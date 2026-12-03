package service

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pyerr"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// TestPathRelocator checks recovery_records.path_relocator's lexical rules: strings inside the exporting
// computer's record folder move under the new one (a Windows folder compared without case, with either
// slash), other strings stay, and a path that climbs out of the record is refused.
func TestPathRelocator(t *testing.T) {
	target := filepath.Join(t.TempDir(), "rec")
	cases := []struct {
		original, value, want string
		fails                 bool
	}{
		{"/home/u/rec", "/home/u/rec/backup/misc.bin", filepath.Join(target, "backup", "misc.bin"), false},
		{"/home/u/rec", "/home/u/rec", target, false},
		{"/home/u/rec", "/home/u/record/x", "/home/u/record/x", false},
		{"/home/u/rec", "/home/u/rec/./a//b", filepath.Join(target, "a", "b"), false},
		{"/home/u/rec", "relative/x", "relative/x", false},
		{"/home/u/rec", "/home/u/rec/../escape", "", true},
		{`C:\Users\A\rec`, `c:/users/a/REC/backup/boot_a.bin`, filepath.Join(target, "backup", "boot_a.bin"), false},
		{`C:\Users\A\rec`, `D:\Users\A\rec\x`, `D:\Users\A\rec\x`, false},
		{`\\server\share\rec`, `\\SERVER\share\rec\x`, filepath.Join(target, "x"), false},
	}
	for _, c := range cases {
		got, err := pathRelocator(c.original, target)(c.value)
		if c.fails {
			if pyerr.Kind(err) != "ValueError" || !strings.HasPrefix(err.Error(), "Recovery path escapes its record") {
				t.Errorf("%s in %s: want the escape refusal, got %v %v", c.value, c.original, got, err)
			}
			continue
		}
		if err != nil || got != c.want {
			t.Errorf("%s in %s: got %v %v, want %s", c.value, c.original, got, err, c.want)
		}
	}
	// nested values: maps, lists, and numbers untouched
	got, err := pathRelocator("/r", target)(map[string]any{"a": []any{"/r/x", json.Number("3")}, "b": true})
	m, _ := got.(map[string]any)
	if err != nil || m["a"].([]any)[0] != filepath.Join(target, "x") || m["a"].([]any)[1] != json.Number("3") || m["b"] != true {
		t.Errorf("nested: %v %v", got, err)
	}
}

// TestImportRecord imports a record folder with a legacy transaction: the files are copied, the paths of
// both JSON files rewritten, the staging folder renamed; a second import of the same record is refused.
func TestImportRecord(t *testing.T) {
	base := t.TempDir()
	source := filepath.Join(base, "exported")
	old := "/old/state/transactions/" + strings.Repeat("ab", 16)
	if err := os.MkdirAll(filepath.Join(source, "legacy-backups", "x"), 0o700); err != nil {
		t.Fatal(err)
	}
	os.WriteFile(filepath.Join(source, "backup.bin"), []byte("image"), 0o600)
	legacy := map[string]any{"backup": old + "/backup.bin", "phase": "prepared"}
	data, _ := json.Marshal(legacy)
	os.WriteFile(filepath.Join(source, "legacy-backups", "x", "transaction.json"), data, 0o600)
	target := filepath.Join(base, "state", "transactions", strings.Repeat("ab", 16))
	os.MkdirAll(filepath.Dir(target), 0o700)
	record := map[string]any{"id": strings.Repeat("ab", 16), "version": json.Number("1"), "revision": json.Number("4"),
		"data_directory": old, "legacy": old + "/legacy-backups/x/transaction.json"}
	restored, err := importRecord(source, target, record)
	if err != nil {
		t.Fatal(err)
	}
	real := resolveLoose(target)
	if restored["data_directory"] != real || restored["legacy"] != filepath.Join(real, "legacy-backups", "x", "transaction.json") ||
		intValue(restored["revision"]) != 5 {
		t.Errorf("record: %v", restored)
	}
	if copied, _ := os.ReadFile(filepath.Join(target, "backup.bin")); string(copied) != "image" {
		t.Errorf("backup not copied: %q", copied)
	}
	var moved map[string]any
	saved, _ := os.ReadFile(filepath.Join(target, "legacy-backups", "x", "transaction.json"))
	if json.Unmarshal(saved, &moved) != nil || moved["backup"] != filepath.Join(real, "backup.bin") || moved["phase"] != "prepared" {
		t.Errorf("legacy record: %s", saved)
	}
	if _, err := os.Stat(target + ".importing"); !os.IsNotExist(err) {
		t.Errorf("staging left behind: %v", err)
	}
	if _, err := importRecord(source, target, record); err == nil || !strings.HasPrefix(err.Error(), "Transaction already exists") {
		t.Errorf("second import: %v", err)
	}
}

// D4: the device locks are in one folder for every records folder, so two command lines with different
// --state (or a command line and the graphical installer) exclude each other.
func TestLocksSharedAcrossRecordFolders(t *testing.T) {
	locks := filepath.Join(t.TempDir(), "locks")
	first, err := txn.Open(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	second, err := txn.Open(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	a := &Service{Store: first, LockDir: locks}
	b := &Service{Store: second, LockDir: locks}
	release, err := a.lockDevices("SERIAL1", "CID1")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := b.lockDevices("CID1"); err == nil || !strings.Contains(err.Error(), "Another installer owns this device") {
		t.Fatalf("the second records folder took the lock: %v", err)
	}
	release()
	again, err := b.lockDevices("CID1")
	if err != nil {
		t.Fatal(err)
	}
	again()
	if (&Service{}).lockDirectory() != filepath.Join(txn.AppDirectory(), "locks") {
		t.Fatal("the default lock folder is the application data folder's locks")
	}
}
