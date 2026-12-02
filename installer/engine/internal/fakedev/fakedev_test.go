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

func TestRewrite(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("the storage level, the only user of Rewrite, runs on Linux")
	}
	f := &Fake{Dir: "/S", Config: Config{Mapped: DefaultMapped}}
	cases := map[string]string{
		"dd if=/dev/block/by-name/boot_a of=/data/local/tmp/x 2>/dev/null": "dd if=/S/root/dev/block/by-name/boot_a of=/S/root/data/local/tmp/x 2>/dev/null",
		"cat /sys/class/block/mmcblk0/size /system/bin/sh":                 "cat /S/root/sys/class/block/mmcblk0/size /S/root/system/bin/sh",
		"P=/data/local/tmp/p; echo \"/proc/partitions\"":                   "P=/S/root/data/local/tmp/p; echo \"/S/root/proc/partitions\"",
		"echo a/dev/block/x /dev/zero /dev/urandom":                        "echo a/dev/block/x /dev/zero /dev/urandom",
		"(dd if=/dev/block/sda)|sha256sum":                                 "(dd if=/S/root/dev/block/sda)|sha256sum",
		`[ -f "${SYS:-/sys/class/block}/$n/partition" ]`:                   `[ -f "${SYS:-/S/root/sys/class/block}/$n/partition" ]`,
	}
	for in, want := range cases {
		if got := f.Rewrite(in); got != want {
			t.Errorf("Rewrite(%q)\n got %q\nwant %q", in, got, want)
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
		Devices: []Device{{Serial: serial, State: "device"}},
		Props:   map[string]string{"ro.board.platform": "ums9620"},
		Level:   "storage",
		Df:      map[string]Mount{"/data": {Filesystem: "/dev/block/dm-45", Blocks: 1000, Used: 400, Available: 600}},
		Rules:   []Rule{{Re: `^reboot$`, Out: "", Label: "no-reboot"}},
	})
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
