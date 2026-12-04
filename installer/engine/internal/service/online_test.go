package service

import (
	"bytes"
	"compress/zlib"
	"encoding/base64"
	"encoding/json"
	"io"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/online"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// stockGPT is the conformance U30 Air's stock partition table (userdata mmcblk0p75 fills the disk), from
// the storage vectors.
func stockGPT(t *testing.T) (first, last []byte, sectors, start, size int64) {
	t.Helper()
	data, err := os.ReadFile("../storage/testdata/vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	var file struct {
		Vectors struct {
			Candidates []struct {
				Name    string `json:"name"`
				First   string `json:"first"`
				Last    string `json:"last"`
				Sectors int64  `json:"sectors"`
				Old     int64  `json:"old"`
			} `json:"online_candidate"`
		} `json:"vectors"`
	}
	if err := json.Unmarshal(data, &file); err != nil {
		t.Fatal(err)
	}
	unpack := func(text string) []byte {
		raw, _ := base64.StdEncoding.DecodeString(text)
		r, err := zlib.NewReader(bytes.NewReader(raw))
		if err != nil {
			t.Fatal(err)
		}
		out, _ := io.ReadAll(r)
		return out
	}
	for _, c := range file.Vectors.Candidates {
		if strings.HasPrefix(c.Name, "stock: mmcblk0p75 ") {
			return unpack(c.First), unpack(c.Last), c.Sectors, 12275712, c.Old
		}
	}
	t.Fatal("no stock GPT among the online_candidate vectors")
	return
}

// TestInstallationGPT checks the post-resize tables the installer's backup gets, and the refusals of a
// resize that is not verified, recovery files that changed and a plan that differs.
func TestInstallationGPT(t *testing.T) {
	first, last, sectors, start, size := stockGPT(t)
	newSize := size - 8388608
	newFirst, newLast, err := online.Candidate(first, last, sectors, "mmcblk0p75", size, newSize)
	if err != nil {
		t.Fatal(err)
	}
	store, err := txn.Open(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	id := strings.Repeat("ab", 16)
	directory, _ := store.Directory(id)
	folder := filepath.Join(directory, "online-shrink")
	if err := os.MkdirAll(folder, 0o700); err != nil {
		t.Fatal(err)
	}
	files := map[string]any{}
	for name, data := range map[string][]byte{"old-first": first, "old-last": last, "new-first": newFirst, "new-last": newLast,
		"metadata.bin": []byte("keys")} {
		if err := os.WriteFile(filepath.Join(folder, name), data, 0o600); err != nil {
			t.Fatal(err)
		}
		files[name] = sha(data)
	}
	job := map[string]any{"state": "verified", "sectors": json.Number(itoa(sectors)), "new_sectors": json.Number(itoa(newSize)),
		"files": files}
	inventory := storage.NewInventory()
	inventory.Set("NODE", "mmcblk0p75")
	inventory.Set("DISK_SIZE", sectors)
	inventory.Set("SIZE", newSize)
	record := &txn.Record{ID: id, Device: txn.Device{Serial: "S1", Readiness: "ready", Storage: inventory},
		Data: map[string]any{"online_shrink": job,
			"plan": map[string]any{"shrink_strategy": "online-f2fs", "gap_start": json.Number(itoa(start + newSize))}}}
	ctx := &txn.Context{Store: store, Record: record}
	got, err := installationGPT(ctx, [2][]byte{first, last})
	if err != nil || !bytes.Equal(got[0], newFirst) || !bytes.Equal(got[1], newLast) {
		t.Fatalf("installationGPT: %v", err)
	}
	listed, err := readRecoveryFiles(ctx)
	if err != nil || len(listed.names) != 5 || len(listed.data) != 4 {
		t.Errorf("recovery files: %v %v", listed.names, err)
	}
	refused := func(what, message string) {
		t.Helper()
		_, err := installationGPT(ctx, [2][]byte{first, last})
		if fault.Of(err) != fault.Recovery || !strings.HasPrefix(err.Error(), message) {
			t.Errorf("%s: %v", what, err)
		}
	}
	job["state"] = "gpt-committed"
	refused("not verified", "Online resize is not verified")
	job["state"] = "verified"
	record.Data["plan"].(map[string]any)["gap_start"] = json.Number(itoa(start + newSize + 2048))
	refused("other gap start", "Installation GPT differs from the verified resize")
	record.Data["plan"].(map[string]any)["gap_start"] = json.Number(itoa(start + newSize))
	if _, err := installationGPT(ctx, [2][]byte{last, first}); err == nil || !strings.HasPrefix(err.Error(), "Original GPT backup differs") {
		t.Errorf("other original: %v", err)
	}
	os.WriteFile(filepath.Join(folder, "metadata.bin"), []byte("changed"), 0o600)
	refused("changed recovery file", "Online resize recovery file changed / 在线缩容恢复文件校验失败: metadata.bin")
}

func itoa(n int64) string { return strconv.FormatInt(n, 10) }
