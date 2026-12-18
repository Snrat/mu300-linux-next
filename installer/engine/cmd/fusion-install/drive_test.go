package main

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pkg"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/service"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// minimalPackage is the smallest MU300 package pkg.Inspect accepts: a manifest with one checked file and the
// payloads it names, all empty.
func minimalPackage(t *testing.T) string {
	t.Helper()
	root := filepath.Join(t.TempDir(), "release")
	write := func(name string, data []byte) {
		path := filepath.Join(root, filepath.FromSlash(name))
		if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(path, data, 0o644); err != nil {
			t.Fatal(err)
		}
	}
	for _, name := range []string{"boot-linux.img", "mu300-openwrt.tar.gz", "busybox", "rootfs-critical.sha256",
		"rootfs.requirements"} {
		write(name, nil)
	}
	empty := sha256.Sum256(nil)
	manifest, _ := json.Marshal(map[string]any{"kernel": "6.6.0", "magisk": map[string]any{"busybox": hex.EncodeToString(empty[:])}})
	write("desktop/manifest.json", manifest)
	return root
}

// The console reports the end of an operation only once the engine's worker has finished it. The worker
// emits the record's final state and then writes that stage's line to debug.ndjson; the command line exits
// as soon as it returns, so a driver that ended on the event alone lost the line whenever the worker was
// slower than the console (conformance cli-uninstall-gap under load: the record complete, its log one
// line short). Here the worker is held right after it emitted the final state.
func TestFollowWaitsForTheWorkerToFinish(t *testing.T) {
	root := minimalPackage(t)
	identity, err := pkg.Inspect(root)
	if err != nil {
		t.Fatal(err)
	}
	store, err := txn.Open(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	svc, err := service.New(root, store, nil)
	if err != nil {
		t.Fatal(err)
	}
	svc.LockDir = t.TempDir()
	// a removal without its journal: the worker fails at once, without a device
	inventory := storage.NewInventory()
	inventory.SetText("NODE", "mmcblk0p75")
	inventory.SetText("CID", "c1")
	device := txn.Device{Serial: "S1", Listed: true, Model: "U30Air", Board: "U30Air", System: "Android", Slot: "_a",
		Root: true, Readiness: "ready", BootID: "b1", Platform: "ums9230", Profile: "mu300-family", CID: "c1",
		Storage: inventory, EncryptionState: "unencrypted"}
	record, err := store.Create(*identity, device, txn.Choices{Method: "uninstall"}, &txn.Plan{Method: "uninstall"})
	if err != nil {
		t.Fatal(err)
	}
	var stdout, text strings.Builder
	d := newDriver(svc, &output{stdout: &stdout, text: &text}, nil)
	release := make(chan struct{})
	push := svc.Events
	svc.Events = func(kind string, data any) {
		push(kind, data)
		if fields, _ := data.(map[string]any); kind == "transaction" && has(terminal, fields["status"]) {
			// the worker is descheduled between the event and the log line; it goes on when the console
			// has finished or after a while, whichever comes first
			select {
			case <-release:
			case <-time.After(500 * time.Millisecond):
			}
		}
	}
	defer func() {
		close(release)
		svc.Wait()
	}()
	if err := svc.Run(service.RunRequest{ID: record.ID, Start: true, Confirmed: true}); err != nil {
		t.Fatal(err)
	}
	code, err := d.follow(record.ID, "")
	if err != nil || code != exitFailed {
		t.Fatalf("%d %v\n%s", code, err, text.String())
	}
	if !svc.CanClose() {
		t.Fatal("the console reported the end while the worker still ran")
	}
	directory, _ := store.Directory(record.ID)
	data, err := os.ReadFile(filepath.Join(directory, "debug.ndjson"))
	if err != nil {
		t.Fatal(err)
	}
	lines := strings.Split(strings.TrimSpace(string(data)), "\n")
	var last map[string]any
	if err := json.Unmarshal([]byte(lines[len(lines)-1]), &last); err != nil {
		t.Fatal(err)
	}
	if last["message"] != "STAGE plan / failed" || last["scope"] != "state" {
		t.Fatalf("the record's log ends with %v, not its final stage:\n%s", last, data)
	}
	if !strings.Contains(text.String(), "Incomplete uninstall journal") {
		t.Fatalf("not the expected failure:\n%s", text.String())
	}
}
