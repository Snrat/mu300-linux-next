package update

import (
	"archive/zip"
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/bundle"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
)

func hexsum(data []byte) string {
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:])
}

// testBundle is an extracted bundle with one small component per product file and rootfs part, its
// updater listed in the catalog (or not, without LISTED).
func testBundle(t *testing.T, listed bool) (string, *Bundle) {
	t.Helper()
	root := t.TempDir()
	components := map[string]any{}
	add := func(data []byte) string {
		sha := hexsum(data)
		os.MkdirAll(filepath.Join(root, "components"), 0o755)
		os.WriteFile(filepath.Join(root, "components", sha), data, 0o644)
		components[sha] = map[string]any{"bytes": len(data)}
		return sha
	}
	payloads := map[string]any{}
	for _, profile := range bundle.Profiles {
		file := add([]byte("installer of " + profile))
		part := add([]byte("rootfs of " + profile))
		payloads[profile] = map[string]any{"kernel_release": "6.18.1", "image_version": profile + "-fusion-1.2.0-r1",
			"files": []any{map[string]any{"path": "desktop/installer.py", "sha256": file, "mode": 0o644}},
			"rootfs": map[string]any{"sha256": hexsum([]byte("whole " + profile)), "bytes": len("rootfs of " + profile),
				"parts": []any{part}}}
	}
	updater := map[string]any{}
	os.MkdirAll(filepath.Join(root, "fusion-update"), 0o755)
	for _, name := range UpdaterFiles {
		data := []byte("updater file " + name)
		os.WriteFile(filepath.Join(root, "fusion-update", name), data, 0o644)
		updater[name] = hexsum(data)
	}
	catalog := map[string]any{"format": 2, "version": "fusion-1.2.0", "source_commit": strings.Repeat("a", 40),
		"installer_set": "portable", "adb": map[string]any{}, "components": components, "payloads": payloads}
	if listed {
		catalog["updater"] = updater
	}
	raw, err := json.MarshalIndent(catalog, "", "  ")
	if err != nil {
		t.Fatal(err)
	}
	parsed, err := bundle.ParseCatalog(raw)
	if err != nil {
		t.Fatal(err)
	}
	return root, &Bundle{Open: bundle.DirOpener(root), Catalog: parsed, Raw: raw, Armored: "ARMORED\n",
		Signers: "SIGNERS\n", Signer: "mu300-fusion"}
}

func TestLoadUpdaterChecksTheSignedList(t *testing.T) {
	root, b := testBundle(t, true)
	files, err := LoadUpdater(b.Open, b.Catalog)
	if err != nil {
		t.Fatal(err)
	}
	if len(files) != len(UpdaterFiles) || files[0].Name != "fusion-update" || string(files[8].Data) != "updater file fusion-signers" {
		t.Fatalf("files %v", files)
	}
	os.WriteFile(filepath.Join(root, "fusion-update", "mu300-update"), []byte("changed"), 0o644)
	if _, err := LoadUpdater(b.Open, b.Catalog); err == nil || !strings.Contains(err.Error(), "fusion-update/mu300-update differs") {
		t.Fatalf("a changed updater file: %v", err)
	}
	os.Remove(filepath.Join(root, "fusion-update", "mu300-update"))
	if _, err := LoadUpdater(b.Open, b.Catalog); err == nil || !strings.Contains(err.Error(), "is missing") {
		t.Fatalf("a missing updater file: %v", err)
	}
	_, unlisted := testBundle(t, false)
	if _, err := LoadUpdater(unlisted.Open, unlisted.Catalog); err == nil || !strings.Contains(err.Error(), "does not list") {
		t.Fatalf("a catalog without the list: %v", err)
	}
}

func TestVersionOrder(t *testing.T) {
	order := []string{"fusion-0.9.9", "fusion-1.1.1-test", "fusion-1.1.1", "fusion-1.9.0", "fusion-1.10.0", "fusion-01.10.1"}
	for i := 1; i < len(order); i++ {
		a, err := VersionKey(order[i-1])
		if err != nil {
			t.Fatal(err)
		}
		b, _ := VersionKey(order[i])
		if a.Compare(b) >= 0 || b.Compare(a) <= 0 {
			t.Fatalf("%s should sort before %s", order[i-1], order[i])
		}
	}
	if _, err := VersionKey("fusion-1.2"); err == nil || err.Error() != `Not a Fusion release version: "fusion-1.2"` {
		t.Fatalf("%v", err)
	}
	for private, want := range map[string]string{
		"fusion-1.0.0-r20261201.153726-g97a7d641-sabc": "fusion-1.0.0",
		"fusion-0.0.0-pre-r20261101.000000-g0123456":   "fusion-0.0.0-pre",
		"fusion-1.2.3-r20261201.153726":                "fusion-1.2.3",
	} {
		if got, err := ReleaseVersion(private); err != nil || got != want {
			t.Fatalf("%s: %q %v", private, got, err)
		}
	}
	if _, err := ReleaseVersion("mu300-1.0"); err == nil || err.Error() != `Not a Fusion build version: "mu300-1.0"` {
		t.Fatalf("%v", err)
	}
}

// scripted is a device: each command matches the first rule whose pattern matches; a rule with several
// outputs answers them in turn (the last one repeats). REBOOT marks the rule after which the next login
// sees the restarted system.
type rule struct {
	re     *regexp.Regexp
	status int
	outs   []string
	err    string
	reboot bool
	calls  int
}

type fakeDevice struct {
	t         *testing.T
	password  string
	rules     []*rule
	booted    bool
	after     []*rule // the rules of the restarted system, ahead of the others
	log       []string
	uploads   map[string][]byte
	logins    int
	failLogin error
}

func (d *fakeDevice) add(rules *[]*rule, pattern string, status int, outs ...string) *rule {
	r := &rule{re: regexp.MustCompile(pattern), status: status, outs: outs}
	*rules = append(*rules, r)
	return r
}

func (d *fakeDevice) open(password string) (Conn, error) {
	d.logins++
	if d.failLogin != nil {
		return nil, d.failLogin
	}
	if password != d.password {
		d.log = append(d.log, "auth-failed")
		return nil, fault.New(fault.Authentication, "Authentication failed.")
	}
	d.log = append(d.log, "login")
	return &conn{d}, nil
}

type conn struct{ d *fakeDevice }

func (c *conn) Run(command string) (int, string, string, error) {
	d := c.d
	d.log = append(d.log, command)
	rules := d.rules
	if d.booted {
		rules = append(append([]*rule{}, d.after...), d.rules...)
	}
	for _, r := range rules {
		if !r.re.MatchString(command) {
			continue
		}
		out := ""
		if len(r.outs) > 0 {
			out = r.outs[min(r.calls, len(r.outs)-1)]
		}
		r.calls++
		if r.reboot && r.calls >= len(r.outs) {
			d.booted = true
		}
		return r.status, out, r.err, nil
	}
	if rest, ok := strings.CutPrefix(command, "sha256sum "); ok {
		paths := strings.Fields(rest)
		if strings.Contains(rest, "'") {
			paths = []string{strings.ReplaceAll(rest, "'", "")}
		}
		var lines []string
		for _, path := range paths {
			lines = append(lines, hexsum(d.uploads[path])+"  "+path)
		}
		return 0, strings.Join(lines, "\n") + "\n", "", nil
	}
	d.t.Fatalf("no rule for %q", command)
	return 127, "", "", nil
}

func (c *conn) Put(data io.Reader, path string) error {
	content, err := io.ReadAll(data)
	if err != nil {
		return err
	}
	c.d.log = append(c.d.log, "put "+path)
	c.d.uploads[path] = content
	return nil
}

func (c *conn) Close() { c.d.log = append(c.d.log, "close") }

func release(private string) string {
	return fmt.Sprintf(`{"format": 1, "profile": "mu300", "private_version": %q}`+"\n", private)
}

func status(operation, stage, result string) string {
	text := fmt.Sprintf(`{"operation": %q, "time": 1764720005, "stage": %q, "message": "%s message"`, operation, stage, stage)
	if result != "" {
		text += fmt.Sprintf(`, "result": %q`, result)
	}
	return text + "}\n"
}

// newDevice runs an installed Fusion fusion-0.0.0-pre (an update to fusion-1.2.0 is newer) with FREE KiB.
func newDevice(t *testing.T, free string, final string) *fakeDevice {
	d := &fakeDevice{t: t, password: "root", uploads: map[string][]byte{}}
	d.add(&d.rules, `^cat /etc/mu300/release\.json$`, 0, release("fusion-0.0.0-pre-r20261101.000000-g0123456"))
	d.add(&d.rules, `^test -d /mnt/mu300-disk/openwrt$`, 0)
	d.add(&d.rules, `^df -k /mnt/mu300-disk \| awk`, 0, free+"\n")
	d.add(&d.rules, `^rm -rf .*upload( && mkdir -p .*)?$`, 0)
	d.add(&d.rules, `^chmod 755 `, 0)
	d.add(&d.rules, `^mkdir -p .*/extensions$`, 0)
	d.add(&d.rules, `^date \+%s$`, 0, "1764720000\n")
	d.add(&d.rules, `^setsid sh -c `, 0)
	d.add(&d.rules, `^tail -n 20 `, 0, "the device's log\n")
	d.add(&d.after, `^cat /etc/mu300/release\.json$`, 0, release(final))
	return d
}

type session struct {
	*Session
	said      []string
	passwords []string
	answer    string
}

func newSession(t *testing.T, d *fakeDevice, passwords ...string) *session {
	s := &session{passwords: passwords, answer: "yes"}
	clock := time.Unix(0, 0)
	s.Session = &Session{
		Host: "192.168.77.1", Attempts: 3, Open: d.open, TempDir: t.TempDir(),
		Password: func(prompt string) (string, error) {
			s.said = append(s.said, "? "+prompt)
			if len(s.passwords) == 0 {
				return "", errors.New("no more passwords")
			}
			p := s.passwords[0]
			s.passwords = s.passwords[1:]
			return p, nil
		},
		Confirm: func(prompt string) (string, error) { s.said = append(s.said, "? "+prompt); return s.answer, nil },
		Say:     func(line string) { s.said = append(s.said, line) },
		Sleep:   func(d time.Duration) { clock = clock.Add(d) },
		Now:     func() time.Time { return clock },
	}
	return s
}

func TestUpdateRunsTheDeviceUpdaterAndChecksTheNewVersion(t *testing.T) {
	_, b := testBundle(t, true)
	updater, err := LoadUpdater(b.Open, b.Catalog)
	if err != nil {
		t.Fatal(err)
	}
	d := newDevice(t, "4000000", "fusion-1.2.0-r20261203.000000-g0123456")
	poll := d.add(&d.rules, `^cat /mnt/mu300-disk/\.fusion-update/status\.json 2>/dev/null$`, 0,
		status("rollback", "old", "done"), status("apply", "verify", ""), status("apply", "verify", ""),
		status("apply", "switch", "done"))
	poll.reboot = true
	extension := filepath.Join(t.TempDir(), "my ext.apk")
	os.WriteFile(extension, []byte("extension"), 0o644)
	s := newSession(t, d, "wrong", "root")
	if err := s.Update(b, updater, []string{extension}); err != nil {
		t.Fatal(err)
	}
	want := []string{"auth-failed", "login", "cat /etc/mu300/release.json", "test -d /mnt/mu300-disk/openwrt",
		"df -k /mnt/mu300-disk | awk 'NR==2 {print $4}'",
		"rm -rf /mnt/mu300-disk/.fusion-update/upload && mkdir -p /mnt/mu300-disk/.fusion-update/upload/updater"}
	for _, name := range UpdaterFiles {
		want = append(want, "put /mnt/mu300-disk/.fusion-update/upload/updater/"+name)
	}
	var paths []string
	for _, name := range UpdaterFiles {
		paths = append(paths, "/mnt/mu300-disk/.fusion-update/upload/updater/"+name)
	}
	zipPath := "/mnt/mu300-disk/.fusion-update/upload/MU300-fusion-1.2.0-mu300.zip"
	ext := "/mnt/mu300-disk/.fusion-update/upload/extensions/'my ext.apk'"
	want = append(want, "sha256sum "+strings.Join(paths, " "),
		"chmod 755 /mnt/mu300-disk/.fusion-update/upload/updater/fusion-update /mnt/mu300-disk/.fusion-update/upload/updater/fusion_update.py",
		"put "+zipPath, "sha256sum "+zipPath, "mkdir -p /mnt/mu300-disk/.fusion-update/upload/extensions",
		"put /mnt/mu300-disk/.fusion-update/upload/extensions/my ext.apk", "sha256sum "+ext, "date +%s",
		"setsid sh -c 'exec </dev/null >>/mnt/mu300-disk/.fusion-update/upload/remote.log 2>&1; "+
			"FUSION_UPDATE_LIB=/mnt/mu300-disk/.fusion-update/upload/updater "+
			"MU300_UPDATE_LIB=/mnt/mu300-disk/.fusion-update/upload/updater/mu300-update "+
			"sh /mnt/mu300-disk/.fusion-update/upload/updater/fusion-update apply --bundle "+zipPath+
			" --extension '\"'\"'/mnt/mu300-disk/.fusion-update/upload/extensions/my ext.apk'\"'\"' --reboot' >/dev/null 2>&1 &")
	for range 4 {
		want = append(want, "cat /mnt/mu300-disk/.fusion-update/status.json 2>/dev/null")
	}
	want = append(want, "close", "login", "cat /etc/mu300/release.json", "test -d /mnt/mu300-disk/openwrt",
		"df -k /mnt/mu300-disk | awk 'NR==2 {print $4}'", "rm -rf /mnt/mu300-disk/.fusion-update/upload", "close")
	if strings.Join(d.log, "\n") != strings.Join(want, "\n") {
		t.Fatalf("commands\n%s\nwant\n%s", strings.Join(d.log, "\n"), strings.Join(want, "\n"))
	}
	said := strings.Join(s.said, "\n")
	for _, line := range []string{"Wrong password, try again / 密码错误，请重试",
		"Device / 设备: root@192.168.77.1 · mu300", "Installed / 当前版本: fusion-0.0.0-pre",
		"Update to / 升级到: fusion-1.2.0 (signed by mu300-fusion, upload 0 MiB)",
		"Extension packages for the new system / 给新系统的扩展包: my ext.apk", "  verify: verify message",
		"  switch: switch message", "Waiting for the device to restart / 等待设备重启…", "Updated to fusion-1.2.0 / 已升级到 fusion-1.2.0"} {
		if !strings.Contains(said, line+"\n") && !strings.HasSuffix(said, line) {
			t.Fatalf("missing %q in\n%s", line, said)
		}
	}
	if strings.Count(said, "  verify: verify message") != 1 {
		t.Fatalf("a repeated status line is said once:\n%s", said)
	}
	// the model ZIP: the catalog, its signature, the signers and only this model's components, stored
	archive, err := zip.NewReader(strings.NewReader(string(d.uploads[zipPath])), int64(len(d.uploads[zipPath])))
	if err != nil {
		t.Fatal(err)
	}
	var names []string
	for _, f := range archive.File {
		names = append(names, f.Name)
		if f.Method != zip.Store {
			t.Fatalf("%s is compressed", f.Name)
		}
	}
	product := b.Catalog.Products["mu300"]
	members := []string{product.Files[0].SHA256, product.RootFSParts[0]}
	if members[0] > members[1] {
		members[0], members[1] = members[1], members[0]
	}
	if strings.Join(names, " ") != "fusion-bundle.json fusion-bundle.json.sig fusion-signers components/"+members[0]+" components/"+members[1] {
		t.Fatalf("members %v", names)
	}
	if string(d.uploads["/mnt/mu300-disk/.fusion-update/upload/updater/fusion-signers"]) != "updater file fusion-signers" {
		t.Fatal("the updater's own signers list is uploaded")
	}
}

func TestUpdateRefusals(t *testing.T) {
	_, b := testBundle(t, true)
	updater, _ := LoadUpdater(b.Open, b.Catalog)
	for _, c := range []struct {
		name, free, installed, final string
		passwords                    []string
		statuses                     []string
		answer                       string
		want                         string
		uploads                      bool
	}{
		{"wrong password", "4000000", "", "", []string{"a", "b", "c"}, nil, "yes",
			"cannot log in to 192.168.77.1: Authentication failed. / 无法登录 192.168.77.1", false},
		{"no space", "1000", "", "", []string{"root"}, nil, "yes",
			"not enough free space on the Linux partition (the upload plus about 1.5 GB)", false},
		{"not newer", "4000000", "fusion-1.2.0-r20261201.000000-g0123456", "", []string{"root"}, nil, "yes",
			"fusion-1.2.0 is not newer than the installed fusion-1.2.0; use --rollback to go back", false},
		{"declined", "4000000", "", "", []string{"root"}, nil, "no", ErrDeclined.Error(), false},
		{"device failed", "4000000", "", "", []string{"root"}, []string{status("apply", "verify", "failed")}, "yes",
			"the device stopped: verify message; nothing was switched unless it says so. Its record: " +
				"/mnt/mu300-disk/.fusion-update/status.json and /mnt/mu300-disk/.fusion-update/upload/remote.log\nthe device's log\n", true},
		{"fell back", "4000000", "", "fusion-0.0.0-pre-r20261101.000000-g0123456", []string{"root"},
			[]string{status("apply", "switch", "done")}, "yes",
			"the device runs fusion-0.0.0-pre-r20261101.000000-g0123456 after the restart, not fusion-1.2.0; " +
				"it may have fallen back - check it before anything else", true},
	} {
		t.Run(c.name, func(t *testing.T) {
			final := c.final
			if final == "" {
				final = "fusion-1.2.0-r20261203.000000-g0123456"
			}
			d := newDevice(t, c.free, final)
			if c.installed != "" {
				d.rules[0].outs = []string{release(c.installed)}
			}
			if c.statuses != nil {
				d.add(&d.rules, `^cat /mnt/mu300-disk/\.fusion-update/status\.json`, 0, c.statuses...).reboot = true
			}
			s := newSession(t, d, c.passwords...)
			s.answer = c.answer
			err := s.Update(b, updater, nil)
			if err == nil || err.Error() != c.want {
				t.Fatalf("got %v", err)
			}
			if (len(d.uploads) > 0) != c.uploads {
				t.Fatalf("uploads %v", d.log)
			}
		})
	}
}

// An extension bundle is refused before the device is reached (D66): --update takes packages only.
func TestUpdateRefusesAnExtensionBundle(t *testing.T) {
	_, b := testBundle(t, true)
	updater, _ := LoadUpdater(b.Open, b.Catalog)
	path := filepath.Join(t.TempDir(), "fusion-extensions-bundle.zip")
	var data bytes.Buffer
	w := zip.NewWriter(&data)
	f, _ := w.Create("fusion-extensions.json")
	f.Write([]byte("{}"))
	w.Close()
	os.WriteFile(path, data.Bytes(), 0o644)
	d := newDevice(t, "4000000", "fusion-1.2.0-r20261203.000000-g0123456")
	s := newSession(t, d, "root")
	err := s.Update(b, updater, []string{path})
	if err == nil || !strings.Contains(err.Error(), "fusion-extensions-bundle.zip is an extension bundle; --update takes extension packages") {
		t.Fatalf("got %v", err)
	}
	if len(d.log) != 0 {
		t.Fatalf("the device was reached: %v", d.log)
	}
}

func TestPasswordTriesAndOtherLoginErrors(t *testing.T) {
	d := newDevice(t, "4000000", "")
	s := newSession(t, d, "a")
	s.Attempts = 1
	if err := s.Rollback(nil); err == nil || !strings.Contains(err.Error(), "cannot log in") || d.logins != 1 {
		t.Fatalf("one try with answers: %v (%d logins)", err, d.logins)
	}
	d = newDevice(t, "4000000", "")
	d.failLogin = fault.New(fault.SSH, "connection refused")
	s = newSession(t, d, "root", "root")
	if err := s.Rollback(nil); err == nil || err.Error() != "cannot log in to 192.168.77.1: connection refused / 无法登录 192.168.77.1" ||
		d.logins != 1 {
		t.Fatalf("another error is not retried: %v", err)
	}
}

func TestRollback(t *testing.T) {
	_, b := testBundle(t, true)
	updater, _ := LoadUpdater(b.Open, b.Catalog)
	d := newDevice(t, "4000000", "fusion-0.0.0-older-r20261001.000000-g0123456")
	d.add(&d.rules, `^test -s /mnt/mu300-disk/\.fusion-update/rollback/plan\.json && test -d /mnt/mu300-disk/openwrt\.old && `+
		`cat /mnt/mu300-disk/openwrt\.old/etc/mu300/image-version$`, 0, "mu300-fusion-0.0.0-older-r20261001.000000\n")
	d.add(&d.rules, `^cat /mnt/mu300-disk/\.fusion-update/status\.json`, 0, status("rollback", "restore", "done")).reboot = true
	s := newSession(t, d, "root")
	if err := s.Rollback(updater); err != nil {
		t.Fatal(err)
	}
	said := strings.Join(s.said, "\n")
	for _, line := range []string{"Roll back to / 回退到: mu300-fusion-0.0.0-older-r20261001.000000",
		"Rolled back; the device runs fusion-0.0.0-older-r20261001.000000-g0123456 / 已回退，设备当前版本 fusion-0.0.0-older-r20261001.000000-g0123456"} {
		if !strings.Contains(said, line) {
			t.Fatalf("missing %q in\n%s", line, said)
		}
	}
	if !strings.Contains(strings.Join(d.log, "\n"), "fusion-update rollback --reboot' >/dev/null 2>&1 &") {
		t.Fatalf("%v", d.log)
	}
	d = newDevice(t, "4000000", "")
	d.add(&d.rules, `^test -s `, 1)
	s = newSession(t, d, "root")
	if err := s.Rollback(updater); err == nil || err.Error() != "this device keeps no previous version to go back to / 设备没有可回退的上一版本" {
		t.Fatalf("%v", err)
	}
}

func TestHostKeyChangeAfterTheRestartStops(t *testing.T) {
	_, b := testBundle(t, true)
	updater, _ := LoadUpdater(b.Open, b.Catalog)
	d := newDevice(t, "4000000", "")
	d.add(&d.rules, `^cat /mnt/mu300-disk/\.fusion-update/status\.json`, 0, status("apply", "switch", "done")).reboot = true
	s := newSession(t, d, "root")
	open := s.Open
	s.Open = func(password string) (Conn, error) {
		if d.booted {
			d.logins++
			return nil, fault.New(fault.Recovery, "The device at 192.168.77.1 presents another SSH host key")
		}
		return open(password)
	}
	err := s.Update(b, updater, nil)
	if err == nil || !strings.HasPrefix(err.Error(), "The device at 192.168.77.1 presents another SSH host key; ") || d.logins != 2 {
		t.Fatalf("%v (%d logins)", err, d.logins)
	}
}

// The status's time is the whole seconds fusion-update writes; anything else is refused rather than read
// as Python's int() would (a float truncated, a bool as 0 or 1, a numeric string).
func TestStatusTime(t *testing.T) {
	if at, err := statusTime(json.Number("1764720005")); err != nil || at != 1764720005 {
		t.Errorf("whole seconds: %d %v", at, err)
	}
	for _, v := range []any{json.Number("1.5"), true, "1764720005", nil, json.Number("1e3")} {
		if _, err := statusTime(v); fault.Of(err) != fault.Invalid {
			t.Errorf("%#v: %v", v, err)
		}
	}
}
