package removal

import (
	"os"
	"os/exec"
	"path/filepath"
	"reflect"
	"runtime"
	"strings"
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// Only the exact items the detection may print are accepted, from the device or from a saved plan.
func TestParseLeftovers(t *testing.T) {
	good := "module mu300_linux_switch\nmodule openf50_linux_switch\nfile /data/adb/mu300-linux-password.txt\n" +
		"file /data/local/tmp/mu300-install.env\nfile /data/mu300linux/part-install.img.gz\ndir /data/local/tmp/mu300root\n"
	found, err := ParseLeftovers(good)
	if err != nil || len(found) != 6 || found[0] != (txn.Leftover{Kind: "module", Path: "mu300_linux_switch"}) {
		t.Fatalf("%v %v", found, err)
	}
	if err := CheckLeftovers(found); err != nil {
		t.Error(err)
	}
	for _, bad := range []string{"module magisk_other", "file /data/adb/other.conf", "file /data/local/tmp/mu300-a b",
		"file /data/local/tmp/mu300-x/../../adb/magisk.db", "dir /data/local/tmp", "folder /data/local/tmp/mu300root",
		"module", "file /data/mu300linux/openwrt.ext4", "file /data/local/tmp/mu300-desktop-1/work"} {
		if _, err := ParseLeftovers(bad + "\n"); err == nil {
			t.Errorf("accepted %q", bad)
		}
		if err := CheckLeftovers([]txn.Leftover{{Kind: strings.SplitN(bad, " ", 2)[0], Path: strings.SplitN(bad+" ", " ", 2)[1]}}); err == nil {
			t.Errorf("a saved %q was accepted", bad)
		}
	}
	if found, err := ParseLeftovers(""); err != nil || found != nil {
		t.Errorf("nothing found: %v %v", found, err)
	}
}

// The detection and the cleanup as they run on a device, under a temporary root: modules get Magisk's
// remove marker, files go, the mount point goes only while empty and unmounted, backups and symlinks stay.
func TestLeftoverScripts(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("needs a POSIX shell")
	}
	root := t.TempDir()
	at := func(path string) string { return filepath.Join(root, filepath.FromSlash(path)) }
	write := func(path string) {
		if err := os.MkdirAll(filepath.Dir(at(path)), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(at(path), []byte("x"), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	for _, p := range []string{"/data/adb/modules/mu300_linux_switch/module.prop", "/data/adb/modules/openf50_linux_switch/module.prop",
		"/data/adb/modules/openf50_linux_switch/remove", "/data/adb/modules/other/module.prop",
		"/data/adb/mu300-linux-password.txt", "/data/local/tmp/mu300-install.env", "/data/local/tmp/mu300-pull.bin",
		"/data/local/tmp/mu300-bootchain-backup/trustos_b.img", "/data/local/tmp/mu300-desktop-7f/work/bootchain-backup/x",
		"/data/mu300linux/openwrt.ext4", "/data/mu300linux/part-install.conf", "/sdcard/mu300-install.conf", "/proc/mounts"} {
		write(p)
	}
	if err := os.MkdirAll(at("/data/local/tmp/mu300root"), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(at("/data/adb/mu300-linux-password.txt"), at("/data/local/tmp/mu300-link")); err != nil {
		t.Fatal(err)
	}
	rooted := func(script string) string {
		return strings.NewReplacer("/data/", root+"/data/", "/proc/mounts", root+"/proc/mounts").Replace(script)
	}
	out, err := exec.Command("sh", "-c", rooted(LeftoverScript())).CombinedOutput()
	if err != nil {
		t.Fatalf("%v: %s", err, out)
	}
	found, err := ParseLeftovers(strings.ReplaceAll(string(out), root, ""))
	if err != nil {
		t.Fatal(err)
	}
	want := []txn.Leftover{{Kind: "module", Path: "mu300_linux_switch"}, {Kind: "file", Path: "/data/adb/mu300-linux-password.txt"},
		{Kind: "file", Path: "/data/mu300linux/part-install.conf"}, {Kind: "file", Path: "/data/local/tmp/mu300-install.env"},
		{Kind: "file", Path: "/data/local/tmp/mu300-pull.bin"}, {Kind: "dir", Path: "/data/local/tmp/mu300root"}}
	if !reflect.DeepEqual(found, want) {
		t.Fatalf("found %v\nwant  %v", found, want)
	}
	if out, err := exec.Command("sh", "-c", rooted(CleanupScript(found))).CombinedOutput(); err != nil {
		t.Fatalf("%v: %s", err, out)
	}
	exists := func(path string) bool { _, err := os.Lstat(at(path)); return err == nil }
	for _, gone := range []string{"/data/adb/mu300-linux-password.txt", "/data/local/tmp/mu300-install.env",
		"/data/local/tmp/mu300-pull.bin", "/data/mu300linux/part-install.conf", "/data/local/tmp/mu300root"} {
		if exists(gone) {
			t.Errorf("%s stayed", gone)
		}
	}
	for _, kept := range []string{"/data/adb/modules/mu300_linux_switch/remove", "/data/adb/modules/mu300_linux_switch/module.prop",
		"/data/adb/modules/other/module.prop", "/data/local/tmp/mu300-bootchain-backup/trustos_b.img",
		"/data/local/tmp/mu300-desktop-7f/work/bootchain-backup/x", "/data/mu300linux/openwrt.ext4",
		"/sdcard/mu300-install.conf", "/data/local/tmp/mu300-link"} {
		if !exists(kept) {
			t.Errorf("%s was removed", kept)
		}
	}
	if exists("/data/adb/modules/other/remove") {
		t.Error("another module was marked")
	}
	// again: everything is cleared already, nothing fails
	if out, err := exec.Command("sh", "-c", rooted(CleanupScript(found))).CombinedOutput(); err != nil {
		t.Fatalf("a second run: %v: %s", err, out)
	}
}

// The installer's folder /data/mu300linux goes only once a cleanup removed files in it, and only if empty.
func TestCleanupInstallerFolder(t *testing.T) {
	inside := CleanupScript([]txn.Leftover{{Kind: "file", Path: "/data/mu300linux/part-install.conf"}})
	if !strings.HasSuffix(inside, "{ rmdir /data/mu300linux 2>/dev/null || true; }") {
		t.Errorf("a file in the folder: %s", inside)
	}
	for _, other := range [][]txn.Leftover{{{Kind: "module", Path: "mu300_linux_switch"}},
		{{Kind: "file", Path: "/data/adb/mu300-install.conf"}}} {
		if script := CleanupScript(other); strings.Contains(script, "rmdir /data/mu300linux") {
			t.Errorf("%v: %s", other, script)
		}
	}
}
