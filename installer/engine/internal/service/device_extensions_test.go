package service

import (
	"crypto/sha256"
	"encoding/hex"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// The chosen files are checked before anything is uploaded: a record entry the installation cannot use, a
// file that is gone and one that changed since the plan all stop it.
func TestPushExtensionsChecksFirst(t *testing.T) {
	file := filepath.Join(t.TempDir(), "alpha.fusion-ext.zip")
	os.WriteFile(file, []byte("package"), 0o600)
	sum := sha256.Sum256([]byte("package"))
	good := hex.EncodeToString(sum[:])
	for _, c := range []struct {
		staged StagedExtension
		want   string
	}{
		{StagedExtension{File: file, Name: "alpha-1.0-1.fusion-ext.zip", SHA256: "x"}, "cannot use"},
		{StagedExtension{File: file, Name: "../alpha.fusion-ext.zip", SHA256: good}, "cannot use"},
		{StagedExtension{File: "", Name: "alpha-1.0-1.fusion-ext.zip", SHA256: good}, "cannot use"},
		{StagedExtension{File: file + ".gone", Name: "alpha-1.0-1.fusion-ext.zip", SHA256: good}, "is missing"},
		{StagedExtension{File: file, Name: "alpha-1.0-1.fusion-ext.zip", SHA256: strings.Repeat("0", 64)}, "changed after it was imported"},
	} {
		a := &Android{Args: Args{Extensions: []StagedExtension{c.staged}}}
		if err := a.pushExtensions(); err == nil || !strings.Contains(err.Error(), c.want) {
			t.Errorf("%+v: %v", c.staged, err)
		}
	}
	if err := (&Android{}).pushExtensions(); err != nil {
		t.Fatal(err)
	}
}
