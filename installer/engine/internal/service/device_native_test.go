package service

import (
	"compress/gzip"
	"encoding/json"
	"io"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/boot"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
)

// codecTemplate is one of the boot codec's stored templates (internal/boot/testdata).
func codecTemplate(t *testing.T, name string) []byte {
	t.Helper()
	f, err := os.Open(filepath.Join("..", "boot", "testdata", name))
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	z, err := gzip.NewReader(f)
	if err != nil {
		t.Fatal(err)
	}
	data, err := io.ReadAll(z)
	if err != nil {
		t.Fatal(err)
	}
	return data
}

func TestNativeReceipt(t *testing.T) {
	payload, err := boot.GenericPayload([]byte("conformance kernel"), boot.Overlay([]boot.OverlayFile{{Name: "init", Data: []byte("#!/bin/sh\n"), Mode: 0o100755}}))
	if err != nil {
		t.Fatal(err)
	}
	canonical, err := boot.GenericImage(codecTemplate(t, "generic-template.img.gz"), payload, nil)
	if err != nil {
		t.Fatal(err)
	}
	backups := map[string][]byte{"boot_a": codecTemplate(t, "native-boot.img.gz"), "vendor_boot_a": codecTemplate(t, "native-vendor-boot.img.gz"),
		"init_boot_a": codecTemplate(t, "native-init-boot.img.gz"), "dtbo_a": []byte("dtbo a"),
		"boot_b": []byte("linux boot"), "vendor_boot_b": []byte("linux vendor"), "init_boot_b": []byte("linux init"), "dtbo_b": []byte("dtbo b")}
	write := func(dir string, mutate func(record, checks *omap.Map)) string {
		canonicalPath := filepath.Join(dir, "boot-uninstall.img")
		os.WriteFile(canonicalPath, canonical, 0o600)
		destination := filepath.Join(dir, "backup")
		os.MkdirAll(destination, 0o700)
		files, checks := omap.New(), omap.New()
		for _, part := range []string{"boot_a", "boot_b", "vendor_boot_a", "vendor_boot_b", "init_boot_a", "init_boot_b", "dtbo_a", "dtbo_b"} {
			os.WriteFile(filepath.Join(destination, part+".bin"), backups[part], 0o600)
			files.Set(part, bytesSHA(backups[part]))
			checks.Set(part+".bin", bytesSHA(backups[part]))
		}
		images, err := NativeImages(canonical, map[string][]byte{"boot": backups["boot_a"], "vendor_boot": backups["vendor_boot_a"],
			"init_boot": backups["init_boot_a"]})
		if err != nil {
			t.Fatal(err)
		}
		planned := omap.New()
		for _, name := range images.Keys() {
			planned.Set(name, bytesSHA(images.Value(name).([]byte)))
		}
		planned.Set("dtbo", bytesSHA(backups["dtbo_a"]))
		record := omap.Of("serial", "FUSIONCONF01", "android_slot", "a", "files", files, "planned", planned,
			"canonical_sha256", bytesSHA(canonical), "write_started", true, "committed", false, "worker",
			"/data/local/tmp/mu300-desktop-0123456789ab/run.sh")
		if mutate != nil {
			mutate(record, checks)
		}
		for name, value := range map[string]*omap.Map{"native-before.json": record, "checksums.json": checks} {
			text, _ := json.Marshal(value)
			os.WriteFile(filepath.Join(destination, name), text, 0o600)
		}
		return canonicalPath
	}
	dir := t.TempDir()
	canonicalPath := write(dir, nil)
	got, err := NativeReceipt(filepath.Join(dir, "backup"), "FUSIONCONF01", "a", canonicalPath)
	if err != nil || got == nil || got.Value("committed") != false {
		t.Fatalf("%v %v", got, err)
	}
	if got, err := NativeReceipt(filepath.Join(t.TempDir(), "backup"), "FUSIONCONF01", "a", canonicalPath); got != nil || err != nil {
		t.Fatalf("no receipt: %v %v", got, err)
	}
	for _, c := range []struct {
		name   string
		mutate func(record, checks *omap.Map)
		serial string
		want   string
	}{
		{"not started", func(r, _ *omap.Map) { r.Set("write_started", false) }, "FUSIONCONF01", ""},
		{"another device", nil, "OTHER", "Native boot receipt differs"},
		{"another canonical boot", func(r, _ *omap.Map) { r.Set("canonical_sha256", strings.Repeat("0", 64)) }, "FUSIONCONF01", "Native boot receipt differs"},
		{"a stale check", func(_, c *omap.Map) { c.Set("dtbo_b.bin", strings.Repeat("0", 64)) }, "FUSIONCONF01", "Native boot backup differs"},
		{"an unknown backup", func(r, _ *omap.Map) { r.Value("files").(*omap.Map).Set("super_a", "x") }, "FUSIONCONF01", "Native boot backup differs"},
		{"another plan", func(r, _ *omap.Map) { r.Value("planned").(*omap.Map).Set("init_boot", strings.Repeat("0", 64)) }, "FUSIONCONF01", "Native boot plan differs"},
	} {
		dir := t.TempDir()
		canonicalPath := write(dir, c.mutate)
		got, err := NativeReceipt(filepath.Join(dir, "backup"), c.serial, "a", canonicalPath)
		if c.want == "" {
			if got != nil || err != nil {
				t.Errorf("%s: %v %v", c.name, got, err)
			}
		} else if err == nil || !strings.HasPrefix(err.Error(), c.want) {
			t.Errorf("%s: %v", c.name, err)
		}
	}
}

// The command is native_worker_active's for the same busybox and worker (the runtime boot codec).
func TestNativeWorkerActive(t *testing.T) {
	const busybox = "/data/local/tmp/mu300-desktop-0123456789ab/busybox"
	const worker = "/data/local/tmp/mu300-desktop-a1b2c3d4e5f6/run.sh"
	want := `rc=0; found=$(/data/local/tmp/mu300-desktop-0123456789ab/busybox timeout -s KILL 5 ` +
		`/data/local/tmp/mu300-desktop-0123456789ab/busybox pgrep -f -x ` +
		`'^/data/local/tmp/mu300\-desktop\-a1b2c3d4e5f6/busybox (nsenter -t 1 -m ` +
		`/data/local/tmp/mu300\-desktop\-a1b2c3d4e5f6/busybox )?sh /data/local/tmp/mu300\-desktop\-a1b2c3d4e5f6/run\.sh$'` +
		` 2>/dev/null) || rc=$?; case "$rc" in 0) [ -n "$found" ] && echo NATIVE_BUSY ;; 1) echo NATIVE_IDLE ;; ` +
		`*) echo NATIVE_CHECK_FAILED; exit 1 ;; esac`
	for out, expected := range map[string]any{"NATIVE_BUSY\n": true, " NATIVE_IDLE\n": false, "": "idle",
		"NATIVE_CHECK_FAILED\n": "idle"} {
		var command string
		busy, err := NativeWorkerActive(func(c string) (string, error) { command = c; return out, nil }, busybox, worker)
		if command != want {
			t.Fatalf("command:\n%s\nwant\n%s", command, want)
		}
		if text, failed := expected.(string); failed {
			if err == nil || !strings.Contains(err.Error(), "Cannot verify the native writer is "+text) {
				t.Fatalf("%q: %v %v", out, busy, err)
			}
		} else if err != nil || busy != expected {
			t.Fatalf("%q: %v %v", out, busy, err)
		}
	}
	for _, bad := range []string{"/data/local/tmp/mu300-desktop-0123/run.sh", "/tmp/x/run.sh",
		"/data/local/tmp/mu300-desktop-0123456789AB/run.sh", worker + "\n"} {
		called := false
		if _, err := NativeWorkerActive(func(string) (string, error) { called = true; return "", nil }, busybox, bad); err == nil ||
			called || err.Error() != "Invalid native boot worker receipt" {
			t.Fatalf("%q: %v (shell called: %v)", bad, err, called)
		}
	}
}

// The cases are what xml.etree.ElementTree.fromstring accepts and refuses.
func TestWellFormedXML(t *testing.T) {
	for text, want := range map[string]bool{
		`<modem name="cp"/>`: true,
		"<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<!-- stock -->\n<a><b x='1'>t &amp; u</b></a>\n": true,
		"":                        false,
		"<a>":                     false,
		"<a></b>":                 false,
		"<a/><b/>":                false,
		"text<a/>":                false,
		"<a/>text":                false,
		`<a x=1/>`:                false,
		"<a>&undefined;</a>":      false,
		"  <a>\n  <b/>\n</a>  \n": true,
	} {
		if got := wellFormedXML([]byte(text)); got != want {
			t.Errorf("%q: %v, want %v", text, got, want)
		}
	}
}

func TestNativeScriptOptions(t *testing.T) {
	plain := nativeScript("b", "a", NativeOptions{})
	for _, want := range []string{`[ "$(getprop ro.boot.slot_suffix)" = "_b" ]`, "dev=/dev/block/by-name/${name}_a\n",
		"sha256sum -c native-SHA256SUMS\n\n# All containers", "= 32 ]\n\nrestore_native() {",
		"done\n\ndd if=\"$P/misc-linux.bin\""} {
		if !strings.Contains(plain, want) {
			t.Fatalf("missing %q", want)
		}
	}
	if strings.Contains(plain, "bcb-before.bin\" bs=2048") {
		t.Fatal("the BCB is kept only when asked")
	}
	kept := nativeScript("a", "b", NativeOptions{BeforeWrite: "guard", BeforeMisc: "handover", PreserveBCB: true})
	for _, want := range []string{"native-SHA256SUMS\nguard\n# All", "done\nhandover\ndd if=\"$P/misc-linux.bin\"",
		"= 32 ]\ndd if=/dev/block/by-name/misc of=\"$T/bcb-before.bin\" bs=2048 count=1\n\nrestore_native",
		"|| echo \"BCB RESTORE FAILED\"\n\n        dd if=\"$T/misc-before.bin\""} {
		if !strings.Contains(kept, want) {
			t.Fatalf("missing %q", want)
		}
	}
}

// The native worker's pgrep pattern escapes its paths as the device command always has (Python 3.12's
// re.escape gave these texts).
func TestPgrepLiteral(t *testing.T) {
	for in, want := range map[string]string{
		"/data/local/tmp/mu300-desktop-0123456789ab/run.sh": `/data/local/tmp/mu300\-desktop\-0123456789ab/run\.sh`,
		"a b\tc()[]{}?*+-|^$" + `\` + ".&~#":                `a\ b\` + "\t" + `c\(\)\[\]\{\}\?\*\+\-\|\^\$\\\.\&\~\#`,
		"x\n\r\v\f!\"%',/:;<=>@_`中":                         `x\` + "\n" + `\` + "\r" + `\` + "\v" + `\` + "\f" + "!\"%',/:;<=>@_`中",
	} {
		if got := pgrepLiteral(in); got != want {
			t.Errorf("%q: got %q, want %q", in, got, want)
		}
	}
}
