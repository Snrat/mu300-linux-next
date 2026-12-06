// Package adb is the engine's serial-bound ADB transport, a port of installer/backend/transport.py and
// binary_io.py. Every command line it sends is the backend's, byte for byte (the conformance traces
// compare them): shell text goes through `sh -c` or the verified su with Python's shlex.quote, binary
// data never crosses a shell or terminal (it is staged on the device, pulled and checked by SHA-256),
// and a frontend never supplies shell text.
package adb

import (
	"bytes"
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"net/netip"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"runtime"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/decimal"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/sh"
)

// DefaultTimeout bounds an ordinary command.
const DefaultTimeout = 20 * time.Second

// LongTimeout bounds the installation's own storage work on the device: writing an image, building one,
// a device script, a chunk of a large upload.
const LongTimeout = 30 * time.Minute

// Client runs adb for one device (Serial) or, without one, for the commands that need none.
type Client struct {
	Exe    string
	Serial string
	// Su is the verified root command: nil before RootStatus found root, "" when the shell is root.
	Su *string
	// Log receives a line per command and its result (the transaction's debug log); may be nil.
	Log func(string)
}

// Find is the adb a package root implies (transport.Adb.__init__): its own tools, then PATH. A Fusion bundle
// carries one for each computer (tools/fusion-host-set.py): tools/adb.exe, tools/macos/adb, tools/linux/adb.
func Find(packageRoot string) (string, error) {
	names := []string{"tools/linux/adb", "tools/adb", "platform-tools/adb"}
	switch runtime.GOOS {
	case "windows":
		names = []string{"tools/adb.exe", "platform-tools/adb.exe"}
	case "darwin":
		names = []string{"tools/macos/adb", "tools/adb", "platform-tools/adb"}
	}
	for _, name := range names {
		path := filepath.Join(packageRoot, filepath.FromSlash(name))
		if info, err := os.Stat(path); err == nil && info.Mode().IsRegular() {
			return path, nil
		}
	}
	if path, err := exec.LookPath("adb"); err == nil {
		return path, nil
	}
	return "", fault.New(fault.Invalid, "ADB is missing from tools / 安装包缺少 ADB 工具")
}

// For is a client of the same adb for SERIAL.
func (c *Client) For(serial string) *Client {
	return &Client{Exe: c.Exe, Serial: serial, Log: c.Log}
}

func (c *Client) log(format string, args ...any) {
	if c.Log != nil {
		c.Log(fmt.Sprintf(format, args...))
	}
}

// Decode is bytes.decode('utf-8', 'replace'): every byte that is not part of valid UTF-8 becomes U+FFFD.
func Decode(data []byte) string {
	if utf8.Valid(data) {
		return string(data)
	}
	var b strings.Builder
	for len(data) > 0 {
		r, size := utf8.DecodeRune(data)
		if r == utf8.RuneError && size == 1 {
			b.WriteRune(utf8.RuneError)
		} else {
			b.Write(data[:size])
		}
		data = data[size:]
	}
	return b.String()
}

// Command is the argument list of one adb invocation, -s added as the backend adds it.
func (c *Client) Command(args ...string) []string {
	command := []string{}
	if c.Serial != "" && args[0] != "devices" && args[0] != "connect" && args[0] != "disconnect" {
		command = append(command, "-s", c.Serial)
	}
	return append(command, args...)
}

// Call runs adb ARGS and returns its output (decoded, without CR). With check, a nonzero exit is a
// fault.Command failure carrying the end of what the command wrote: stderr, then stdout (a device script
// says why it refused on stdout).
func (c *Client) Call(timeout time.Duration, check bool, args ...string) (string, error) {
	argv := c.Command(args...)
	label := "ADB " + strings.Join(quoteAll(args), " ")
	c.log("BEGIN %s", label)
	ctx, cancel := context.WithTimeout(context.Background(), timeout)
	defer cancel()
	cmd := exec.CommandContext(ctx, c.Exe, argv...)
	hide(cmd)
	var stdout, stderr bytes.Buffer
	cmd.Stdout, cmd.Stderr = &stdout, &stderr
	err := cmd.Run()
	if ctx.Err() == context.DeadlineExceeded {
		c.log("FAILED %s: timeout", label)
		return "", fault.New(fault.CommandTimeout, "Command '%s' timed out after %g seconds", strings.Join(append([]string{c.Exe}, argv...), " "),
			timeout.Seconds())
	}
	var exit *exec.ExitError
	if err != nil && !errors.As(err, &exit) {
		c.log("FAILED %s: %v", label, err)
		return "", fault.New(fault.Connection, "ADB could not run / 无法运行 ADB: %v", err)
	}
	if check && err != nil {
		text := failureText(stderr.Bytes(), stdout.Bytes())
		c.log("FAILED %s: exit %d %s", label, exit.ExitCode(), text)
		if text != "" {
			return "", fault.New(fault.Command, "ADB command failed / ADB 命令失败: %s", text)
		}
		return "", fault.New(fault.Command, "ADB command failed (exit %d); check the device connection / ADB 命令失败（退出码 %d），请检查设备连接",
			exit.ExitCode(), exit.ExitCode())
	}
	out := strings.ReplaceAll(Decode(stdout.Bytes()), "\r", "")
	c.log("END %s", label)
	return out, nil
}

// failureText is what a failed command wrote, stderr then stdout, trimmed, at most its last 4000 bytes.
func failureText(stderr, stdout []byte) string {
	text := strings.TrimSpace(strings.TrimSpace(Decode(stderr)) + "\n" + strings.TrimSpace(Decode(stdout)))
	if len(text) > 4000 {
		text = text[len(text)-4000:]
		for len(text) > 0 && !utf8.RuneStart(text[0]) {
			text = text[1:]
		}
	}
	return strings.ReplaceAll(text, "\r", "")
}

func quoteAll(args []string) []string {
	out := make([]string, len(args))
	for i, a := range args {
		out[i] = sh.Quote(a)
	}
	return out
}

// Shell runs SCRIPT in the plain shell, or with ROOT in the verified root shell.
func (c *Client) Shell(script string, root bool, timeout time.Duration) (string, error) {
	prefix := "sh -c "
	if root {
		if c.Su == nil {
			return "", fault.New(fault.Invalid, "Root has not been verified / 尚未验证 root")
		}
		if *c.Su != "" {
			prefix = *c.Su + " -c "
		}
	}
	return c.Call(timeout, true, "shell", prefix+sh.Quote(script))
}

// Device is one line of `adb devices -l`, as the backend reports it.
type Device struct {
	Serial   string `json:"serial"`
	State    string `json:"state"`
	Wireless bool   `json:"wireless"`
	Label    string `json:"label"`
}

// Devices lists the attached devices.
func (c *Client) Devices() ([]Device, error) {
	out, err := c.Call(DefaultTimeout, true, "devices", "-l")
	if err != nil {
		return nil, err
	}
	devices := []Device{}
	lines := sh.Lines(out)
	if len(lines) > 0 {
		lines = lines[1:]
	}
	for _, line := range lines {
		values := strings.Fields(line)
		if len(values) < 2 {
			continue
		}
		d := Device{Serial: values[0], State: values[1], Wireless: WirelessSerial(values[0])}
		d.Label = lastRunes(values[0], 4)
		for _, v := range values[2:] {
			if label, ok := strings.CutPrefix(v, "model:"); ok {
				d.Label = label
				break
			}
		}
		devices = append(devices, d)
	}
	return devices, nil
}

func lastRunes(s string, n int) string {
	r := []rune(s)
	if len(r) <= n {
		return s
	}
	return string(r[len(r)-n:])
}

// PropertyNames are the properties the probe reads, in the backend's order.
var PropertyNames = []string{"ro.product.model", "ro.product.device", "ro.board.platform", "ro.boot.slot_suffix",
	"ro.boot.verifiedbootstate", "ro.crypto.state", "ro.crypto.type", "sys.boot_completed"}

// Properties reads PropertyNames one getprop at a time.
func (c *Client) Properties() (map[string]string, error) {
	result := map[string]string{}
	for _, name := range PropertyNames {
		out, err := c.Shell("getprop "+name, false, DefaultTimeout)
		if err != nil {
			return nil, err
		}
		result[name] = strings.TrimSpace(out)
	}
	return result, nil
}

var uidZero = regexp.MustCompile(`\buid=0\b`)

// RootStatus finds a working root shell: "ready", "root_permission" (su exists but was not granted)
// or "magisk" (no su).
func (c *Client) RootStatus() (string, error) {
	out, err := c.Shell("id -u", false, DefaultTimeout)
	if err != nil {
		return "", err
	}
	if strings.TrimSpace(out) == "0" {
		empty := ""
		c.Su = &empty
		return "ready", nil
	}
	found := false
	for _, name := range []string{"su", "/debug_ramdisk/su", "/sbin/su"} {
		out, err := c.Shell("command -v "+name+" >/dev/null 2>&1; echo $?", false, DefaultTimeout)
		if err != nil {
			return "", err
		}
		if strings.TrimSpace(out) != "0" {
			continue
		}
		found = true
		result, err := c.Shell(name+" -c id", false, 8*time.Second)
		if err != nil {
			kind := fault.Of(err)
			if kind == fault.Command || kind == fault.Connection || kind == fault.CommandTimeout {
				continue
			}
			return "", err
		}
		if uidZero.MatchString(result) {
			su := name
			c.Su = &su
			return "ready", nil
		}
	}
	if found {
		return "root_permission", nil
	}
	return "magisk", nil
}

func token(n int) string {
	b := make([]byte, n)
	if _, err := rand.Read(b); err != nil {
		panic(err)
	}
	return hex.EncodeToString(b)
}

func fileSHA256(path string) (string, int64, error) {
	f, err := os.Open(path)
	if err != nil {
		return "", 0, err
	}
	defer f.Close()
	h := sha256.New()
	n, err := io.Copy(h, f)
	return hex.EncodeToString(h.Sum(nil)), n, err
}

var sha256Hex = regexp.MustCompile(`^[a-f0-9]{64}$`)

// freeKiB is the plain shell's `df` of /data/local/tmp, in bytes.
func (c *Client) free() (int64, error) {
	out, err := c.Shell("df -Pk /data/local/tmp | tail -n1 | awk '{print $4}'", false, DefaultTimeout)
	if err != nil {
		return 0, err
	}
	kib, err := decimal.Int(out)
	if err != nil {
		return 0, err
	}
	return kib * 1024, nil
}

// PullBinary stages the output of COMMAND (a root shell command) in a shell-owned private directory,
// checks its size and SHA-256 against a second run of COMMAND, pulls it and checks the pulled bytes:
// binary_io.pull_binary. EXPECTED < 0 means unknown (then LIMIT bounds the size).
func (c *Client) PullBinary(command, destination string, expected, limit int64) (int64, error) {
	return c.PullBinaryWithin(command, destination, expected, limit, 120*time.Second)
}

// PullBinaryWithin is PullBinary with PULL as the pull's time limit (the desktop installer's transfers
// allow 888 seconds).
func (c *Client) PullBinaryWithin(command, destination string, expected, limit int64, pull time.Duration) (int64, error) {
	partial := destination + ".partial"
	directory := "/data/local/tmp/openwrt-read-" + token(12)
	remote := directory + "/data.bin"
	free, err := c.free()
	if err != nil {
		return 0, err
	}
	if expected == 0 || expected < -1 {
		return 0, fault.New(fault.Invalid, "Invalid binary read size")
	}
	need := limit
	if expected > 0 {
		need = expected
	}
	if free < need+(32<<20) {
		return 0, fault.New(fault.Invalid, "Insufficient Android temporary space / Android 临时空间不足")
	}
	if _, err := c.Shell("umask 077; mkdir "+sh.Quote(directory), false, DefaultTimeout); err != nil {
		return 0, err
	}
	defer func() {
		c.Shell("rm -f "+remote+"; rmdir "+directory, true, DefaultTimeout)
		os.Remove(partial)
	}()
	out, err := c.Shell("set -e; set -o pipefail; ("+command+") > "+remote+"; chmod 644 "+remote+"; wc -c < "+remote+
		"; sha256sum "+remote+"; ("+command+") | sha256sum", true, 120*time.Second)
	if err != nil {
		return 0, err
	}
	metadata := sh.Lines(out)
	if len(metadata) != 3 || !isDigits(strings.TrimSpace(metadata[0])) {
		return 0, fault.New(fault.Invalid, "Invalid binary read verification / 二进制读取校验信息无效")
	}
	size, _ := strconv.ParseInt(strings.TrimSpace(metadata[0]), 10, 64)
	first := func(line string) string {
		if f := strings.Fields(line); len(f) > 0 {
			return f[0]
		}
		return ""
	}
	staged, source := first(metadata[1]), first(metadata[2])
	if size <= 0 || expected > 0 && size != expected || expected < 0 && size > limit {
		return 0, fault.New(fault.Invalid, "Binary read size mismatch / 二进制读取大小不符")
	}
	if !sha256Hex.MatchString(staged) || source != staged {
		return 0, fault.New(fault.Invalid, "Source changed during binary read / 二进制源数据校验不一致")
	}
	if _, err := c.Call(pull, true, "pull", remote, partial); err != nil {
		return 0, err
	}
	digest, got, err := fileSHA256(partial)
	if err != nil || got != size {
		return 0, fault.New(fault.Invalid, "Incomplete binary download / 二进制文件下载不完整")
	}
	if digest != staged {
		return 0, fault.New(fault.Invalid, "Binary download checksum mismatch / 二进制文件下载校验失败")
	}
	if err := syncFile(partial); err != nil {
		return 0, err
	}
	if err := os.Rename(partial, destination); err != nil {
		return 0, err
	}
	return size, nil
}

func isDigits(s string) bool {
	if s == "" {
		return false
	}
	for _, r := range s {
		if r < '0' || r > '9' {
			return false
		}
	}
	return true
}

func syncFile(path string) error {
	f, err := os.OpenFile(path, os.O_RDWR, 0)
	if err != nil {
		return err
	}
	if err := f.Sync(); err != nil {
		f.Close()
		return err
	}
	return f.Close()
}

// Read is transport.Adb.read: the verified binary output of a root COMMAND (small metadata without
// EXPECTED, which is then bounded by 16 MiB).
func (c *Client) Read(command string, expected int64) ([]byte, error) {
	if c.Su == nil {
		return nil, fault.New(fault.Invalid, "Root has not been verified / 尚未验证 root")
	}
	directory, err := os.MkdirTemp("", "fusion-read-")
	if err != nil {
		return nil, err
	}
	defer os.RemoveAll(directory)
	local := filepath.Join(directory, "metadata.bin")
	if _, err := c.PullBinary(command, local, expected, 16<<20); err != nil {
		return nil, err
	}
	return os.ReadFile(local)
}

var mdns = regexp.MustCompile(`^adb-[A-Za-z0-9_-]{1,200}\._adb-tls-connect\._tcp\.?$`)
var hostLabel = regexp.MustCompile(`^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$`)
var digitsDots = regexp.MustCompile(`^[0-9.]+$`)
var port = regexp.MustCompile(`^[0-9]{1,5}$`)

// Endpoint validates one TCP endpoint (transport.adb_endpoint): an IPv4 address, a host name or a
// bracketed IPv6 address, with an optional port that defaults to 5555. Never options or command text.
func Endpoint(value string) (string, error) {
	invalid := fault.New(fault.Invalid, "Enter an address such as 192.168.0.1:5555 / 请输入地址，例如 192.168.0.1:5555")
	if utf8.RuneCountInString(value) > 270 {
		return "", invalid
	}
	value = strings.TrimSpace(value)
	p := "5555"
	var host string
	switch {
	case strings.HasPrefix(value, "["):
		m := regexp.MustCompile(`^\[([0-9a-fA-F:.]+)\](?::([0-9]{1,5}))?$`).FindStringSubmatch(value)
		if m == nil {
			return "", invalid
		}
		addr, err := netip.ParseAddr(m[1])
		if err != nil || !addr.Is6() || addr.Zone() != "" {
			return "", invalid
		}
		host = "[" + addr.String() + "]"
		if m[2] != "" {
			p = m[2]
		}
	case strings.Count(value, ":") > 1:
		addr, err := netip.ParseAddr(value)
		if err != nil || !addr.Is6() || addr.Zone() != "" {
			return "", invalid
		}
		host = "[" + addr.String() + "]"
	default:
		h, supplied, separated := strings.Cut(value, ":")
		host = h
		if separated {
			p = supplied
		}
		if digitsDots.MatchString(host) {
			addr, err := netip.ParseAddr(host)
			if err != nil || !addr.Is4() {
				return "", invalid
			}
			host = addr.String()
		} else {
			if len(host) > 253 || host == "" {
				return "", invalid
			}
			for _, label := range strings.Split(host, ".") {
				if !hostLabel.MatchString(label) {
					return "", invalid
				}
			}
		}
		host = strings.ToLower(host)
	}
	if !port.MatchString(p) {
		return "", invalid
	}
	number, _ := strconv.Atoi(p)
	if number < 1 || number > 65535 {
		return "", invalid
	}
	return host + ":" + strconv.Itoa(number), nil
}

// WirelessSerial reports whether SERIAL names a wireless ADB transport (an endpoint or an mDNS name).
func WirelessSerial(serial string) bool {
	if mdns.MatchString(serial) {
		return true
	}
	if !strings.Contains(serial, ":") {
		return false
	}
	endpoint, err := Endpoint(serial)
	return err == nil && endpoint == strings.ToLower(serial)
}
