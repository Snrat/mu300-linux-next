package fakedev

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
)

func TestUnquoteWord(t *testing.T) {
	cases := []struct {
		in, out string
		ok      bool
	}{
		{`'abc'`, "abc", true},
		{`abc`, "abc", true},
		{`''`, "", true},
		{`'a'"'"'b'`, "a'b", true}, // shlex.quote of a'b
		{`'set -e; dd if=/dev/x | sha256sum'`, "set -e; dd if=/dev/x | sha256sum", true},
		{`"x\"y\\z"`, `x"y\z`, true},
		{`a\ b`, "a b", true},
		{`'unterminated`, "", false},
		{`a b`, "", false},
		{`"$(id)"`, "", false},
		{`a;b`, "", false},
		{`'a'b'c'`, "abc", true},
	}
	for _, c := range cases {
		out, ok := UnquoteWord(c.in)
		if ok != c.ok || ok && out != c.out {
			t.Errorf("UnquoteWord(%q) = %q, %v; want %q, %v", c.in, out, ok, c.out, c.ok)
		}
	}
}

func TestSplitRoot(t *testing.T) {
	cases := []struct {
		in, out string
		root    bool
	}{
		{`su -c 'id'`, "id", true},
		{`su -c id`, "id", true},
		{`sh -c 'ls -l /data'`, "ls -l /data", false},
		{`getprop ro.product.model`, "getprop ro.product.model", false},
		{`su -c id; reboot`, "su -c id; reboot", false}, // not one word: kept whole, never run as root
	}
	for _, c := range cases {
		out, root := SplitRoot(c.in)
		if out != c.out || root != c.root {
			t.Errorf("SplitRoot(%q) = %q, %v; want %q, %v", c.in, out, root, c.out, c.root)
		}
	}
}

const serial = "324950664950"

func newDevice(t *testing.T, config Config) *Fake {
	t.Helper()
	dir := t.TempDir()
	data, err := json.Marshal(config)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, "device.json"), data, 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.MkdirAll(filepath.Join(dir, "root"), 0o700); err != nil {
		t.Fatal(err)
	}
	f, err := Open(dir)
	if err != nil {
		t.Fatal(err)
	}
	return f
}

func call(f *Fake, args ...string) (string, string, int) {
	var out, errs bytes.Buffer
	code := f.Main(args, &out, &errs)
	return out.String(), errs.String(), code
}

func boolean(v bool) *bool { return &v }

func scripted(t *testing.T) *Fake {
	return newDevice(t, Config{
		Devices: []Device{{Serial: serial, State: "device", Product: "MU5352", Model: "U30_Air", Name: "MU5352"}},
		Connectable: []Device{{Serial: "192.168.77.1:5555", State: "device", Product: "MU5352", Model: "U30_Air",
			Name: "MU5352"}},
		Props: map[string]string{"ro.product.model": "U30 Air", "ro.board.platform": "ums9620"},
		Rules: []Rule{
			{Re: `^id$`, Root: boolean(true), Out: "uid=0(root) gid=0(root)\n", Label: "root-id"},
			{Re: `^getprop sys\.boot_completed$`, MaxBoots: new(int), Out: "1\n", Label: "booted"},
			{Re: `^getprop sys\.boot_completed$`, MinBoots: 1, Out: "\n", Label: "booting"},
		},
	})
}

func TestScriptedDevice(t *testing.T) {
	f := scripted(t)
	out, _, code := call(f, "devices", "-l")
	if code != 0 || !strings.Contains(out, serial+"           device product:MU5352 model:U30_Air device:MU5352 transport_id:1") {
		t.Fatalf("devices -l: %d %q", code, out)
	}
	if out, _, code := call(f, "-s", serial, "shell", "getprop", "ro.product.model"); code != 0 || out != "U30 Air\n" {
		t.Errorf("getprop: %d %q", code, out)
	}
	if out, _, code := call(f, "-s", serial, "shell", "su -c 'id'"); code != 0 || !strings.HasPrefix(out, "uid=0") {
		t.Errorf("root id: %d %q", code, out)
	}
	if _, _, code := call(f, "-s", serial, "shell", "id"); code != 127 {
		t.Errorf("a plain-shell id has no rule and must be unknown, got %d", code)
	}

	// push, the installer's sha256sum readback, pull
	local := filepath.Join(t.TempDir(), "payload.bin")
	content := []byte("payload \x00\x01\r\n bytes")
	os.WriteFile(local, content, 0o600)
	sum := sha256.Sum256(content)
	want := hex.EncodeToString(sum[:])
	dir := "/data/local/tmp/mu300-desktop-0123456789ab"
	prep := "mkdir -p " + dir + "; chown 2000:2000 " + dir + "; chmod 700 " + dir
	if _, _, code := call(f, "-s", serial, "shell", "su -c '"+prep+"'"); code != 0 {
		t.Fatalf("push preparation: %d", code)
	}
	if _, errs, code := call(f, "-s", serial, "push", local, dir+"/payload.bin"); code != 0 {
		t.Fatalf("push: %d %s", code, errs)
	}
	if out, _, code := call(f, "-s", serial, "shell", "su -c 'sha256sum "+dir+"/payload.bin'"); code != 0 ||
		out != want+"  "+dir+"/payload.bin\n" {
		t.Errorf("sha256sum: %d %q", code, out)
	}
	back := filepath.Join(t.TempDir(), "back.bin")
	if _, errs, code := call(f, "-s", serial, "pull", dir+"/payload.bin", back); code != 0 {
		t.Fatalf("pull: %d %s", code, errs)
	}
	if got, _ := os.ReadFile(back); !bytes.Equal(got, content) {
		t.Errorf("pulled %q", got)
	}
	if _, _, code := call(f, "-s", serial, "pull", "/data/missing", back); code != 1 {
		t.Errorf("pull of a missing file: %d", code)
	}
	if _, _, code := call(f, "-s", serial, "push", local, "relative/path"); code != 1 {
		t.Errorf("push to a relative path: %d", code)
	}

	// rules that depend on the reboots
	if out, _, _ := call(f, "-s", serial, "shell", "getprop sys.boot_completed"); out != "1\n" {
		t.Errorf("before reboot: %q", out)
	}
	if _, _, code := call(f, "-s", serial, "reboot"); code != 0 {
		t.Fatal("reboot")
	}
	if out, _, _ := call(f, "-s", serial, "shell", "getprop sys.boot_completed"); out != "\n" {
		t.Errorf("after reboot: %q", out)
	}

	// wireless: connect, two devices, disconnect
	if out, _, code := call(f, "connect", "192.168.77.1"); code != 0 || out != "connected to 192.168.77.1:5555\n" {
		t.Errorf("connect: %d %q", code, out)
	}
	if _, errs, code := call(f, "shell", "getprop"); code != 1 || !strings.Contains(errs, "more than one") {
		t.Errorf("no serial with two devices: %d %q", code, errs)
	}
	if out, _, code := call(f, "connect", "192.168.77.9"); code != 1 || !strings.Contains(out, "failed to connect") {
		t.Errorf("unknown endpoint: %d %q", code, out)
	}
	if _, _, code := call(f, "disconnect", "192.168.77.1:5555"); code != 0 {
		t.Errorf("disconnect: %d", code)
	}
	if _, _, code := call(f, "exec-out", "su -c 'cat /dev/block/by-name/boot_a'"); code != 127 {
		t.Errorf("exec-out must be unknown: %d", code)
	}

	trace, err := f.Trace()
	if err != nil {
		t.Fatal(err)
	}
	var kinds []string
	for i, e := range trace {
		if e.Seq != i+1 {
			t.Fatalf("entry %d has seq %d", i, e.Seq)
		}
		kinds = append(kinds, e.Kind+":"+e.By)
	}
	wantKinds := "devices: shell:builtin:getprop shell:root-id shell:unknown shell:builtin:push-preparation push: " +
		"shell:builtin:sha256sum pull: pull: push: shell:booted reboot: shell:booting connect: shell:no-device " +
		"connect: disconnect: unknown:unknown"
	if got := strings.Join(kinds, " "); got != wantKinds {
		t.Errorf("trace kinds\n got %s\nwant %s", got, wantKinds)
	}
	if trace[5].SHA256 != want || trace[5].Remote != dir+"/payload.bin" || !trace[2].Root || trace[12].Boot != 1 {
		t.Errorf("trace details: %+v %+v %+v", trace[5], trace[2], trace[12])
	}
}

func TestUnauthorizedAndMissing(t *testing.T) {
	f := newDevice(t, Config{Devices: []Device{{Serial: "A", State: "unauthorized"}}})
	if _, errs, code := call(f, "-s", "A", "shell", "getprop"); code != 1 || !strings.Contains(errs, "unauthorized") {
		t.Errorf("unauthorized: %d %q", code, errs)
	}
	if _, errs, code := call(f, "-s", "B", "shell", "getprop"); code != 1 || !strings.Contains(errs, "not found") {
		t.Errorf("missing: %d %q", code, errs)
	}
	if out, _, _ := call(f, "devices", "-l"); !strings.Contains(out, "A                      unauthorized transport_id:1") {
		t.Errorf("devices -l: %q", out)
	}
}

// TestStorageLevel runs the real fake adb binary, its tools and the bubblewrap sandbox.
func TestStorageLevel(t *testing.T) {
	if runtime.GOOS != "linux" {
		t.Skip("the storage level runs on Linux only")
	}
	if _, err := exec.LookPath("bwrap"); err != nil {
		t.Skip("bubblewrap is not installed")
	}
	bin := filepath.Join(t.TempDir(), "fakeadb")
	build := exec.Command("go", "build", "-o", bin, "github.com/Snrat/mu300-linux-next/installer/engine/cmd/fakeadb")
	if out, err := build.CombinedOutput(); err != nil {
		t.Fatalf("go build: %v\n%s", err, out)
	}
	f := newDevice(t, Config{
		Devices:  []Device{{Serial: serial, State: "device"}},
		Props:    map[string]string{"ro.board.platform": "ums9620"},
		Level:    "storage",
		Df:       map[string]Mount{"/data": {Filesystem: "/dev/block/dm-45", Blocks: 1000, Used: 400, Available: 600}},
		Rules:    []Rule{{Re: `^reboot$`, Out: "", Label: "no-reboot"}},
		Overlays: []Overlay{{Glob: "devstate/*/helper", File: "files/helper-stand-in.sh", When: "helper "}},
	})
	os.MkdirAll(filepath.Join(f.Root(), "devstate/x1"), 0o700)
	os.WriteFile(filepath.Join(f.Root(), "devstate/x1/helper"), []byte("real\n"), 0o700)
	os.MkdirAll(filepath.Join(f.Dir, "files"), 0o700)
	os.WriteFile(filepath.Join(f.Dir, "files/helper-stand-in.sh"), []byte("echo stand-in \"$@\"\n"), 0o700)
	byName := filepath.Join(f.Root(), "dev/block/by-name")
	os.MkdirAll(byName, 0o700)
	boot := bytes.Repeat([]byte("ANDROID!"), 4096)
	os.WriteFile(filepath.Join(byName, "boot_a"), boot, 0o600)
	os.WriteFile(filepath.Join(byName, "misc"), bytes.Repeat([]byte{0xff}, 8192), 0o600)
	os.MkdirAll(filepath.Join(f.Root(), "data/local/tmp"), 0o700)
	run := func(command string) (string, string, int) {
		cmd := exec.Command(bin, "-s", serial, "shell", command)
		cmd.Env = append(os.Environ(), "FUSION_FAKEADB_STATE="+f.Dir)
		var out, errs bytes.Buffer
		cmd.Stdout, cmd.Stderr = &out, &errs
		err := cmd.Run()
		code := 0
		if exit, ok := err.(*exec.ExitError); ok {
			code = exit.ExitCode()
		} else if err != nil {
			t.Fatal(err)
		}
		return out.String(), errs.String(), code
	}
	first := sha256.Sum256(boot[:512])
	out, errs, code := run(`su -c 'set -e; set -o pipefail; dd if=/dev/block/by-name/boot_a bs=512 count=1 2>/dev/null | sha256sum'`)
	if code != 0 || !strings.HasPrefix(out, hex.EncodeToString(first[:])) {
		t.Fatalf("read: %d %q %s", code, out, errs)
	}
	if out, errs, code := run(`su -c 'blockdev --getsize64 /dev/block/by-name/boot_a; getprop ro.board.platform; setprop sys.fusion 1; getprop sys.fusion'`); code != 0 || out != "32768\nums9620\n1\n" {
		t.Errorf("tools: %d %q %s", code, out, errs)
	}
	if out, errs, code := run(`su -c 'readlink -f /dev/block/by-name/boot_a'`); code != 0 || out != "/dev/block/by-name/boot_a\n" {
		t.Errorf("readlink answers with the device path: %d %q %s", code, out, errs)
	}
	if out, errs, code := run(`df -Pk /data/local/tmp | tail -n1 | awk '{print $4, $6}'`); code != 0 || out != "600 /data\n" {
		t.Errorf("df: %d %q %s", code, out, errs)
	}
	// a device script's sync is the fake's own (it flushes only the device's file system) and is not traced
	if out, errs, code := run(`su -c 'sync; sync /dev/block/by-name/misc; command -v sync'`); code != 0 ||
		!strings.HasSuffix(out, "/tools/sync\n") {
		t.Errorf("sync: %d %q %s", code, out, errs)
	}
	if _, errs, code := run(`su -c 'dd if=/dev/zero of=/dev/block/by-name/misc bs=4096 count=1 conv=notrunc 2>/dev/null'`); code != 0 {
		t.Fatalf("write: %d %s", code, errs)
	}
	misc, _ := os.ReadFile(filepath.Join(byName, "misc"))
	if len(misc) != 8192 || misc[0] != 0 || misc[4095] != 0 || misc[4096] != 0xff {
		t.Errorf("misc after the write: %d bytes, %x %x %x", len(misc), misc[0], misc[4095], misc[4096])
	}
	// The host is out of reach: its files are read-only and an unmapped path is the host's.
	escape := filepath.Join(os.TempDir(), "fusion-fakeadb-escape")
	os.Remove(escape)
	if _, _, code := run(`su -c 'touch /etc/fusion-fakeadb-escape || touch ` + escape + `; exit 0'`); code != 0 {
		t.Errorf("escape attempt: %d", code)
	}
	if _, err := os.Stat("/etc/fusion-fakeadb-escape"); err == nil {
		t.Error("the sandbox let a command write /etc")
	}
	if _, err := os.Stat(escape); err == nil {
		t.Error("the sandbox let a command write the host's temporary directory")
	}
	// An overlay replaces the matching device files only for the commands that run them.
	if out, errs, code := run(`su -c 'sh /devstate/x1/helper probe /data'`); code != 0 || out != "stand-in probe /data\n" {
		t.Errorf("overlay: %d %q %s", code, out, errs)
	}
	if out, errs, code := run(`su -c 'cat /devstate/x1/helper'`); code != 0 || out != "real\n" {
		t.Errorf("without the overlay: %d %q %s", code, out, errs)
	}
	if out, _, code := run(`reboot`); code != 0 || out != "" {
		t.Errorf("a rule still answers at the storage level: %d %q", code, out)
	}
	trace, _ := f.Trace()
	var by []string
	for _, e := range trace {
		by = append(by, e.Kind+":"+e.By+":"+e.Cmd)
	}
	got := strings.Join(by, "\n")
	for _, want := range []string{"tool::setprop sys.fusion 1", "shell:exec:dd if=/dev/zero of=/dev/block/by-name/misc",
		"shell:no-reboot:reboot"} {
		if !strings.Contains(got, want) {
			t.Errorf("trace lacks %q:\n%s", want, got)
		}
	}
}

func TestSSHSequenceRestartAndUpload(t *testing.T) {
	f := newDevice(t, Config{SSH: &SSHConfig{Password: "root", KeySeed: serial, Rules: []Rule{
		{Re: `^cat /etc/mu300/release\.json$`, MaxBoots: new(int), Out: "old\n", Label: "release-old"},
		{Re: `^cat /etc/mu300/release\.json$`, MinBoots: 1, Out: "new\n", Label: "release-new"},
		{Re: `^cat status$`, Outs: []string{"one\n", "two\n"}, Reboot: true, Label: "status"},
	}}})
	run := func(cmd string, stdin string) (string, int) {
		var out, errs bytes.Buffer
		code := f.sshExec(cmd, strings.NewReader(stdin), &out, &errs)
		return out.String(), code
	}
	if out, _ := run("cat /etc/mu300/release.json", ""); out != "old\n" {
		t.Fatalf("before: %q", out)
	}
	if out, _ := run("cat status", ""); out != "one\n" {
		t.Fatalf("first status: %q", out)
	}
	if out, _ := run("cat /etc/mu300/release.json", ""); out != "old\n" {
		t.Fatalf("no restart before the last answer: %q", out)
	}
	if out, _ := run("cat status", ""); out != "two\n" {
		t.Fatalf("second status: %q", out)
	}
	if out, _ := run("cat /etc/mu300/release.json", ""); out != "new\n" {
		t.Fatalf("restarted after the last answer: %q", out)
	}
	if out, _ := run("cat status", ""); out != "two\n" {
		t.Fatalf("the last answer repeats: %q", out)
	}
	if _, code := run("cat > /tmp/up/file.zip", "zip bytes"); code != 0 {
		t.Fatalf("upload: %d", code)
	}
	sum := sha256.Sum256([]byte("zip bytes"))
	kept, err := os.ReadFile(filepath.Join(f.Dir, "pushed", hex.EncodeToString(sum[:])))
	if err != nil || string(kept) != "zip bytes" {
		t.Fatalf("the upload is kept: %q %v", kept, err)
	}
	trace, _ := os.ReadFile(filepath.Join(f.Dir, "trace.ndjson"))
	if !strings.Contains(string(trace), `"cmd":"cat status","exit":0,"by":"status","boot":0}`+"\n"+
		`{"seq":5,"kind":"ssh","cmd":"cat /etc/mu300/release.json","exit":0,"by":"release-new","boot":1}`) {
		t.Fatalf("the status that restarts the device belongs to the boot before:\n%s", trace)
	}
	bad := Config{SSH: &SSHConfig{Rules: []Rule{{Re: "x", Outs: []string{"a"}}}}}
	if err := compile(bad.SSH.Rules, "ssh rule"); err == nil {
		t.Fatal("outs without a label")
	}
}
