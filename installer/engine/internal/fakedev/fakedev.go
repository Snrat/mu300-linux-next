// Package fakedev is the device behind the conformance harness's fake adb (cmd/fakeadb): an Android
// phone described by a directory, which answers the adb calls of the installer under test and records
// each of them. It is a test tool; nothing of it ships in the installer.
//
// The directory (FUSION_FAKEADB_STATE) holds:
//
//	device.json   the description: devices, properties, rules, level (see Config)
//	root/         the device's files: dev/block/, sys/, proc/, data/local/tmp/ ...
//	runtime.json  what changed while it ran: boots, connected wireless endpoints, properties set
//	trace.ndjson  one line per call (Entry)
//	tools/        getprop, setprop, blockdev, su, nsenter, df, tar, find, sync: links to the fake adb itself
//	              (storage level)
//
// Two levels. "scripted": every shell command is answered by the first matching rule or a built-in
// (getprop, sha256sum of a file in root/, the push preparation), anything else is "unknown" and exits
// 127. "storage" (Linux, bubblewrap): what no rule answers runs in bash inside a sandbox in which the
// host is read-only and has no network, with the device paths rewritten into root/, so reads and
// writes of partitions really happen on the files there.
package fakedev

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"time"
)

// Device is one line of `adb devices -l`.
type Device struct {
	Serial  string `json:"serial"`
	State   string `json:"state"` // device, unauthorized, offline
	Product string `json:"product,omitempty"`
	Model   string `json:"model,omitempty"`
	Name    string `json:"device,omitempty"`
}

// Rule answers the shell commands whose text (after `su -c` is removed) matches Re.
type Rule struct {
	Re       string `json:"re"`
	Root     *bool  `json:"root,omitempty"`      // only a root (true) or a plain (false) shell
	MinBoots int    `json:"min_boots,omitempty"` // only after this many reboots
	MaxBoots *int   `json:"max_boots,omitempty"` // only up to this many reboots
	Out      string `json:"out,omitempty"`
	// Outs are successive answers of an SSH rule (a device status that changes while it is read): the
	// rule's n-th call writes Outs[n], the last one repeats. Such a rule needs a Label (its call count).
	Outs []string `json:"outs,omitempty"`
	// Reboot (SSH) restarts the device after the call that answers the last of Outs (after every call
	// without Outs): the boot count rises, so min_boots rules describe the restarted system.
	Reboot  bool   `json:"reboot,omitempty"`
	OutFile string `json:"out_file,omitempty"` // a file of the state directory, written to stdout
	Err     string `json:"err,omitempty"`
	Exit    int    `json:"exit,omitempty"`
	Exec    bool   `json:"exec,omitempty"` // storage level: run it, the rule only labels it
	// Replace changes the command an exec rule runs (the trace keeps the original): pairs of text and
	// replacement, "{{DIR}}" being the device directory, e.g. a device script that reads Android's own
	// vendor files replaced by a stand-in of the device directory.
	Replace [][2]string `json:"replace,omitempty"`
	Label   string      `json:"label,omitempty"`
	re      *regexp.Regexp
}

// Rewritten is CMD with the rule's replacements.
func (r Rule) Rewritten(cmd, dir string) string {
	for _, pair := range r.Replace {
		cmd = strings.ReplaceAll(cmd, pair[0], strings.ReplaceAll(pair[1], "{{DIR}}", dir))
	}
	return cmd
}

// Config is device.json.
type Config struct {
	Devices     []Device          `json:"devices"`
	Connectable []Device          `json:"connectable,omitempty"` // wireless endpoints `adb connect` reaches
	Props       map[string]string `json:"props,omitempty"`
	Level       string            `json:"level,omitempty"` // scripted (default) or storage
	Rules       []Rule            `json:"rules,omitempty"`
	SectorSize  int               `json:"sector_size,omitempty"` // blockdev --getss (512)
	Df          map[string]Mount  `json:"df,omitempty"`          // mount point -> what df reports
	SSH         *SSHConfig        `json:"ssh,omitempty"`         // the device as an OpenWrt SSH server (fakessh)
	// StandIns are device scripts too heavy or too Android-bound for the sandbox (building an ext4 image
	// through a loop device, writing gigabytes): pushed script name -> stand-in of the device directory.
	// They are read-only mounted over the pushed scripts only while a run.sh runs, so the installers'
	// checks of what they pushed see the real scripts.
	StandIns map[string]string `json:"stand_ins,omitempty"`
	// Overlays mount stand-ins over device files for the commands that run them.
	Overlays []Overlay `json:"overlays,omitempty"`
	// OnReboot is a storage-level command run after each adb reboot, with the new boot count as its last
	// argument ({{DIR}} is the device directory): what an offline boot stage leaves on the device.
	OnReboot string `json:"on_reboot,omitempty"`
}

// Overlay is a stand-in (File, relative to the device directory) mounted over each device file matching
// Glob (relative to root/) while a storage-level command containing When runs; other commands, such as a
// checksum of the file, see the file itself.
type Overlay struct {
	Glob string `json:"glob"`
	File string `json:"file"`
	When string `json:"when"`
}

// SSHConfig is the device's SSH side: OpenWrt's dropbear after the installation boots.
type SSHConfig struct {
	Listen   string `json:"listen"`                // e.g. 192.168.77.1:22 inside the harness's network namespace
	Password string `json:"password"`              // root's password
	KeySeed  string `json:"host_key_seed"`         // the Ed25519 host key derives from it (a stable fingerprint)
	After    int    `json:"available_after_boots"` // connections are dropped before this many adb reboots
	Rules    []Rule `json:"rules,omitempty"`
}

// Mount is one line of df, in KiB.
type Mount struct {
	Filesystem string `json:"filesystem"`
	Blocks     int64  `json:"blocks"`
	Used       int64  `json:"used"`
	Available  int64  `json:"available"`
}

// Runtime is runtime.json.
type Runtime struct {
	Boots     int               `json:"boots"`
	Calls     map[string]int    `json:"calls,omitempty"` // SSH rules with outs: label -> calls so far
	Connected []Device          `json:"connected,omitempty"`
	Props     map[string]string `json:"props,omitempty"`
}

// Entry is one line of trace.ndjson.
type Entry struct {
	Seq    int    `json:"seq"`
	Kind   string `json:"kind"`
	Serial string `json:"serial,omitempty"`
	Root   bool   `json:"root,omitempty"`
	Cmd    string `json:"cmd,omitempty"`
	Remote string `json:"remote,omitempty"`
	SHA256 string `json:"sha256,omitempty"`
	Size   int64  `json:"size,omitempty"`
	Exit   int    `json:"exit"`
	By     string `json:"by,omitempty"` // rule label, builtin:<name>, exec or unknown
	Boot   int    `json:"boot"`
}

// Fake is one device directory.
type Fake struct {
	Dir    string
	Config Config
	// Sandbox runs a storage-level command; nil uses bubblewrap (see sandbox.go).
	Sandbox func(f *Fake, script string, stdout, stderr io.Writer) (int, error)
}

// Open reads DIR/device.json.
func Open(dir string) (*Fake, error) {
	abs, err := filepath.Abs(dir)
	if err != nil {
		return nil, err
	}
	data, err := os.ReadFile(filepath.Join(abs, "device.json"))
	if err != nil {
		return nil, err
	}
	f := &Fake{Dir: abs}
	if err := json.Unmarshal(data, &f.Config); err != nil {
		return nil, fmt.Errorf("device.json: %w", err)
	}
	if err := compile(f.Config.Rules, "rule"); err != nil {
		return nil, err
	}
	if f.Config.SSH != nil {
		if err := compile(f.Config.SSH.Rules, "ssh rule"); err != nil {
			return nil, err
		}
	}
	if f.Config.Level == "" {
		f.Config.Level = "scripted"
	}
	if f.Config.Level != "scripted" && f.Config.Level != "storage" {
		return nil, fmt.Errorf("device.json: unknown level %q", f.Config.Level)
	}
	if f.Config.SectorSize == 0 {
		f.Config.SectorSize = 512
	}
	return f, nil
}

func compile(rules []Rule, what string) error {
	for i := range rules {
		var err error
		if len(rules[i].Outs) > 0 && rules[i].Label == "" {
			return fmt.Errorf("%s %d: outs need a label", what, i)
		}
		if rules[i].re, err = regexp.Compile(rules[i].Re); err != nil {
			return fmt.Errorf("device.json %s %d: %w", what, i, err)
		}
		if rules[i].Label == "" {
			rules[i].Label = fmt.Sprintf("%s:%d", strings.ReplaceAll(what, " ", "-"), i)
		}
	}
	return nil
}

// Root is the directory standing for the device's /.
func (f *Fake) Root() string { return filepath.Join(f.Dir, "root") }

// Local is where the device path P is kept, or "" for a path that is not absolute or leaves root/.
func (f *Fake) Local(p string) string {
	if !strings.HasPrefix(p, "/") {
		return ""
	}
	clean := filepath.Clean(filepath.FromSlash(p))
	local := filepath.Join(f.Root(), clean)
	if local != f.Root() && !strings.HasPrefix(local, f.Root()+string(filepath.Separator)) {
		return ""
	}
	return local
}

// lock serialises the trace and runtime.json between the adb processes of one run (the installers call
// adb from several threads). A plain exclusive-create file: this is a test tool, a stale lock after a
// crash is reported, not broken.
func (f *Fake) lock() (func(), error) {
	path := filepath.Join(f.Dir, ".lock")
	deadline := time.Now().Add(20 * time.Second)
	for {
		file, err := os.OpenFile(path, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0o600)
		if err == nil {
			file.Close()
			return func() { os.Remove(path) }, nil
		}
		if !errors.Is(err, os.ErrExist) {
			return nil, err
		}
		if time.Now().After(deadline) {
			return nil, fmt.Errorf("fake adb: %s is held; remove it if no fake adb runs", path)
		}
		time.Sleep(5 * time.Millisecond)
	}
}

func (f *Fake) runtime() (Runtime, error) {
	var r Runtime
	data, err := os.ReadFile(filepath.Join(f.Dir, "runtime.json"))
	if errors.Is(err, os.ErrNotExist) {
		return r, nil
	}
	if err != nil {
		return r, err
	}
	return r, json.Unmarshal(data, &r)
}

func (f *Fake) saveRuntime(r Runtime) error {
	data, err := json.MarshalIndent(r, "", "  ")
	if err != nil {
		return err
	}
	temp := filepath.Join(f.Dir, ".runtime.json.new")
	if err := os.WriteFile(temp, append(data, '\n'), 0o600); err != nil {
		return err
	}
	return os.Rename(temp, filepath.Join(f.Dir, "runtime.json"))
}

// update changes runtime.json under the lock.
func (f *Fake) update(change func(*Runtime)) (Runtime, error) {
	unlock, err := f.lock()
	if err != nil {
		return Runtime{}, err
	}
	defer unlock()
	r, err := f.runtime()
	if err != nil {
		return r, err
	}
	change(&r)
	return r, f.saveRuntime(r)
}

// Record appends E to the trace with the next sequence number and the current boot.
func (f *Fake) Record(e Entry) error {
	unlock, err := f.lock()
	if err != nil {
		return err
	}
	defer unlock()
	r, err := f.runtime()
	if err != nil {
		return err
	}
	path := filepath.Join(f.Dir, "trace.ndjson")
	data, err := os.ReadFile(path)
	if err != nil && !errors.Is(err, os.ErrNotExist) {
		return err
	}
	e.Seq = strings.Count(string(data), "\n") + 1
	e.Boot = r.Boots
	line, err := json.Marshal(e)
	if err != nil {
		return err
	}
	file, err := os.OpenFile(path, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o600)
	if err != nil {
		return err
	}
	_, err = file.Write(append(line, '\n'))
	if closeErr := file.Close(); err == nil {
		err = closeErr
	}
	return err
}

// Trace reads the trace back.
func (f *Fake) Trace() ([]Entry, error) {
	data, err := os.ReadFile(filepath.Join(f.Dir, "trace.ndjson"))
	if errors.Is(err, os.ErrNotExist) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	var out []Entry
	for _, line := range strings.Split(strings.TrimSuffix(string(data), "\n"), "\n") {
		if line == "" {
			continue
		}
		var e Entry
		if err := json.Unmarshal([]byte(line), &e); err != nil {
			return nil, err
		}
		out = append(out, e)
	}
	return out, nil
}

// prop is a property as the device reports it now (setprop wins over device.json).
func (f *Fake) prop(r Runtime, key string) (string, bool) {
	if v, ok := r.Props[key]; ok {
		return v, true
	}
	v, ok := f.Config.Props[key]
	return v, ok
}

func (f *Fake) allProps(r Runtime) []string {
	merged := map[string]string{}
	for k, v := range f.Config.Props {
		merged[k] = v
	}
	for k, v := range r.Props {
		merged[k] = v
	}
	keys := make([]string, 0, len(merged))
	for k := range merged {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	lines := make([]string, len(keys))
	for i, k := range keys {
		lines[i] = "[" + k + "]: [" + merged[k] + "]"
	}
	return lines
}

func fileSHA256(path string) (string, int64, error) {
	file, err := os.Open(path)
	if err != nil {
		return "", 0, err
	}
	defer file.Close()
	h := sha256.New()
	n, err := io.Copy(h, file)
	if err != nil {
		return "", 0, err
	}
	return hex.EncodeToString(h.Sum(nil)), n, nil
}

// copyFile copies SRC to DST through a temporary file beside DST.
func copyFile(src, dst string, mode os.FileMode) error {
	in, err := os.Open(src)
	if err != nil {
		return err
	}
	defer in.Close()
	if err := os.MkdirAll(filepath.Dir(dst), 0o700); err != nil {
		return err
	}
	temp := dst + ".fakeadb-partial"
	out, err := os.OpenFile(temp, os.O_CREATE|os.O_TRUNC|os.O_WRONLY, mode)
	if err != nil {
		return err
	}
	if _, err := io.Copy(out, in); err != nil {
		out.Close()
		os.Remove(temp)
		return err
	}
	if err := out.Close(); err != nil {
		os.Remove(temp)
		return err
	}
	return os.Rename(temp, dst)
}
