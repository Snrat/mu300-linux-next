package mu300

import (
	"strings"
	"testing"
)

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
