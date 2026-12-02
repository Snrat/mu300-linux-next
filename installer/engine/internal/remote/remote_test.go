package remote

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"net"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fakedev"
)

// device starts the conformance fake SSH on a free local port and returns its address.
func device(t *testing.T, after int) (*fakedev.Fake, string) {
	t.Helper()
	dir := t.TempDir()
	config := fakedev.Config{
		Devices: []fakedev.Device{{Serial: "S", State: "device"}},
		SSH: &fakedev.SSHConfig{Listen: "127.0.0.1:0", Password: "root", KeySeed: "test", After: after,
			Rules: []fakedev.Rule{
				{Re: `^cat /run/mu300/disk-dev$`, Out: "/dev/block/mmcblk0p76\n", Label: "disk-dev"},
				{Re: `^false$`, Exit: 3, Err: "no\n", Label: "false"},
			}},
	}
	data, _ := json.Marshal(config)
	os.WriteFile(filepath.Join(dir, "device.json"), data, 0o600)
	os.MkdirAll(filepath.Join(dir, "root"), 0o700)
	f, err := fakedev.Open(dir)
	if err != nil {
		t.Fatal(err)
	}
	ready := make(chan string, 1)
	go f.ServeSSH(func(addr net.Addr) { ready <- addr.String() })
	select {
	case addr := <-ready:
		return f, addr
	case <-time.After(5 * time.Second):
		t.Fatal("fake ssh did not start")
	}
	return nil, ""
}

func TestCommandsUploadAndHostKey(t *testing.T) {
	f, addr := device(t, 0)
	c, err := Dial(addr, "root", "", 10*time.Second)
	if err != nil {
		t.Fatal(err)
	}
	defer c.Close()
	want, _ := f.Config.SSH.Fingerprint()
	if c.Fingerprint != want {
		t.Errorf("fingerprint %s, the device's %s", c.Fingerprint, want)
	}
	result, err := c.Run("cat /run/mu300/disk-dev", nil, 10*time.Second)
	if err != nil || result.Status != 0 || string(result.Stdout) != "/dev/block/mmcblk0p76\n" {
		t.Errorf("disk-dev: %v %+v", err, result)
	}
	result, err = c.Run("false", nil, 10*time.Second)
	if err != nil || result.Status != 3 || string(result.Stderr) != "no\n" {
		t.Errorf("exit status: %v %+v", err, result)
	}
	result, _ = c.Run("something else", nil, 10*time.Second)
	if result.Status != 127 {
		t.Errorf("an unknown command must exit 127: %+v", result)
	}
	local := filepath.Join(t.TempDir(), "bundle.zip")
	content := []byte(strings.Repeat("fusion ", 50000))
	os.WriteFile(local, content, 0o600)
	if err := c.Upload(local, "/mnt/mu300-disk/.fusion-update/upload/bundle.zip", 30*time.Second); err != nil {
		t.Fatal(err)
	}
	got, _ := os.ReadFile(filepath.Join(f.Root(), "mnt/mu300-disk/.fusion-update/upload/bundle.zip"))
	if string(got) != string(content) {
		t.Error("the upload arrived different")
	}
	// the bound fingerprint: the same device again, then another key
	again, err := Dial(addr, "root", want, 10*time.Second)
	if err != nil {
		t.Fatal(err)
	}
	again.Close()
	if _, err := Dial(addr, "root", strings.Repeat("0", 64), 10*time.Second); err == nil ||
		!strings.Contains(err.Error(), "another SSH host key") {
		t.Errorf("a changed host key must stop: %v", err)
	}
	trace, _ := f.Trace()
	var kinds []string
	for _, e := range trace {
		kinds = append(kinds, e.Kind+":"+e.By)
	}
	sum := sha256.Sum256(content)
	if joined := strings.Join(kinds, " "); !strings.Contains(joined, "ssh:disk-dev ssh:false ssh:unknown ssh:builtin:upload") {
		t.Errorf("trace: %s", joined)
	}
	for _, e := range trace {
		if e.By == "builtin:upload" && e.SHA256 != hex.EncodeToString(sum[:]) {
			t.Errorf("upload recorded as %s", e.SHA256)
		}
	}
}

func TestWrongPasswordAndNotYetBooted(t *testing.T) {
	_, addr := device(t, 0)
	if _, err := Dial(addr, "wrong", "", 10*time.Second); err == nil || !strings.Contains(err.Error(), "Authentication failed") {
		t.Errorf("wrong password: %v", err)
	}
	_, later := device(t, 1)
	if _, err := Dial(later, "root", "", 5*time.Second); err == nil {
		t.Error("a device still in Android answered SSH")
	}
}
