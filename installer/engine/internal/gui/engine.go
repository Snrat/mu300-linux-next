package gui

import (
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"net"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"time"

	"golang.org/x/crypto/ssh"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pkg"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/remote"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/service"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/sig"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/update"
)

// Engine is the Backend of the real installer: the service layer in this process. The operations the
// typed service API (service/api.go) does not have yet are the protocol's commands, called in process
// through Dispatch; the G7 report lists the typed calls they should become.
type Engine struct {
	svc  *service.Service
	root string // the bundle or package the installer was started with
}

// NewEngine is the engine for the package or bundle at ROOT, its records in STATE, using the adb ADB
// (empty: the package's own, then the one on PATH).
func NewEngine(root, state, adbPath string) (*Engine, error) {
	store, err := txn.Open(state)
	if err != nil {
		return nil, err
	}
	svc, err := service.New(root, store, nil)
	if err != nil {
		return nil, err
	}
	// SelectPackage moves the service's root to a bundle's composed product; the adb found next to the
	// installer stays the one every later call uses.
	if adbPath == "" {
		if found, err := adb.Find(svc.PackageRoot); err == nil {
			adbPath = found
		}
	}
	if adbPath != "" {
		abs, err := filepath.Abs(adbPath)
		if err != nil {
			return nil, err
		}
		if _, err := os.Stat(abs); err != nil {
			return nil, fmt.Errorf("ADB executable not found / 找不到 ADB: %s", adbPath)
		}
		svc.Adb = abs
	}
	return &Engine{svc: svc, root: svc.PackageRoot}, nil
}

// Service is the engine's service.
func (e *Engine) Service() *service.Service { return e.svc }

func (e *Engine) SetEvents(f func(kind string, data any)) { e.svc.Events = f }

func (e *Engine) StateDir() string { return e.svc.Store.Base }

func (e *Engine) Bundle() BundleInfo {
	info := BundleInfo{Path: e.root}
	if pkg.IsBundle(e.root) {
		info.Bundle = true
		b, err := pkg.OpenBundle(e.root, true, time.Now())
		if err != nil {
			info.Err = err.Error()
			return info
		}
		defer b.Close()
		info.Signer, info.Version = b.Signer, b.Catalog.Version
		for name := range b.Catalog.Products {
			info.Products = append(info.Products, name)
		}
		sort.Strings(info.Products)
		return info
	}
	p, err := pkg.Inspect(e.root)
	if err != nil {
		info.Err = err.Error()
		return info
	}
	info.Version, info.Products = p.ReleaseVersion, []string{p.Profile}
	return info
}

func (e *Engine) Devices() ([]adb.Device, error)                   { return e.svc.Devices() }
func (e *Engine) ConnectADB(address string) (adb.Connected, error) { return e.svc.ConnectADB(address) }

func (e *Engine) DisconnectADB(serial string) (adb.Connected, error) {
	var out adb.Connected
	err := e.call("adb_disconnect", map[string]any{"serial": serial}, &out)
	return out, err
}

func (e *Engine) SelectPackage(serial string, allowUnsigned bool) (*txn.Package, error) {
	return e.svc.SelectPackage(e.root, serial, allowUnsigned)
}

func (e *Engine) Probe(serial, method string) (*txn.Device, error) {
	device, _, err := e.svc.Probe(serial, method)
	return device, err
}

func (e *Engine) ImportExtensions(paths []string, allowUnsigned bool) ([]service.Imported, error) {
	return e.svc.ImportExtensions(paths, allowUnsigned)
}

func (e *Engine) Plan(req service.PlanRequest) (*service.Planned, error) { return e.svc.Plan(req) }
func (e *Engine) Run(req service.RunRequest) error                       { return e.svc.Run(req) }
func (e *Engine) Cancel() (bool, bool, error)                            { return e.svc.Cancel() }
func (e *Engine) CanClose() bool                                         { return e.svc.CanClose() }
func (e *Engine) VerifyOpenWrt(id, host, password string) error {
	return e.svc.VerifyOpenWrt(id, host, password)
}
func (e *Engine) RebootDevice(id string) error { return e.svc.RebootDevice(id) }

func (e *Engine) OnlineFallback(id, nonce string) (*Snapshot, error) {
	return e.snapshot("online_fallback", map[string]any{"transaction": id, "nonce": nonce, "confirmation": "yes"})
}

func (e *Engine) ExpandReset(id, nonce string) (*Snapshot, error) {
	return e.snapshot("expand_reset", map[string]any{"transaction": id, "nonce": nonce, "confirmation": "yes"})
}

func (e *Engine) Records() []*Snapshot {
	var out []*Snapshot
	for _, r := range e.svc.Store.List() {
		if s, err := DecodeSnapshot(txn.Public(r)); err == nil {
			out = append(out, s)
		}
	}
	return out
}

func (e *Engine) RecordEntries() ([]RecordEntry, error) {
	var raw []struct {
		Record  json.RawMessage `json:"record"`
		Bytes   int64           `json:"bytes"`
		Files   int64           `json:"files"`
		Running bool            `json:"running"`
	}
	if err := e.call("records", nil, &raw); err != nil {
		return nil, err
	}
	var out []RecordEntry
	for _, r := range raw {
		s, err := DecodeSnapshot([]byte(r.Record))
		if err != nil {
			continue
		}
		out = append(out, RecordEntry{Record: s, Bytes: r.Bytes, Files: r.Files, Running: r.Running})
	}
	return out, nil
}

func (e *Engine) Export(id, path string) (string, error) {
	var out struct {
		Path string `json:"path"`
	}
	err := e.call("export", map[string]any{"transaction": id, "path": path}, &out)
	return out.Path, err
}

func (e *Engine) Import(directory string) (*Snapshot, error) {
	return e.snapshot("import", map[string]any{"path": directory})
}

func (e *Engine) Delete(id string) error {
	return e.call("delete_record", map[string]any{"transaction": id, "confirmed": true}, nil)
}

func (e *Engine) Diagnostics(id string) (string, error) {
	var out struct {
		Text string `json:"text"`
	}
	err := e.call("diagnostics", map[string]any{"transaction": id}, &out)
	return out.Text, err
}

// call runs a protocol command in process and decodes its answer into OUT.
func (e *Engine) call(command string, params map[string]any, out any) error {
	if params == nil {
		params = map[string]any{}
	}
	result, err := e.svc.Dispatch(map[string]any{"protocol": json.Number("1"), "command": command, "params": params})
	if err != nil {
		return err
	}
	if out == nil {
		return nil
	}
	raw, err := json.Marshal(result)
	if err != nil {
		return err
	}
	return json.Unmarshal(raw, out)
}

func (e *Engine) snapshot(command string, params map[string]any) (*Snapshot, error) {
	var raw json.RawMessage
	if err := e.call(command, params, &raw); err != nil {
		return nil, err
	}
	return DecodeSnapshot([]byte(raw))
}

// errKeyRead ends the host key probe once the key is known, before any authentication.
var errKeyRead = errors.New("host key read")

// HostKeyCommand is the command that prints, on the device, the fingerprint of the dropbear host key of TYPE (the
// type the probe reports); for a type dropbear has no file name for, every host key's.
func HostKeyCommand(keyType string) string {
	name := map[string]string{
		"ssh-ed25519": "ed25519", "ssh-rsa": "rsa",
		"ecdsa-sha2-nistp256": "ecdsa", "ecdsa-sha2-nistp384": "ecdsa", "ecdsa-sha2-nistp521": "ecdsa",
	}[keyType]
	if name == "" {
		return `for f in /etc/dropbear/dropbear_*_host_key; do dropbearkey -y -f "$f"; done`
	}
	return "dropbearkey -y -f /etc/dropbear/dropbear_" + name + "_host_key"
}

func (e *Engine) HostKey(host string) (HostKey, error) { return ReadHostKey(host, 15*time.Second) }

// ReadHostKey connects to HOST's SSH server (port 22 unless HOST names one) and returns its host key
// without logging in: the handshake stops at the key, before a password is sent.
func ReadHostKey(host string, timeout time.Duration) (HostKey, error) {
	address := host
	if _, _, err := net.SplitHostPort(host); err != nil {
		address = net.JoinHostPort(strings.Trim(host, "[]"), "22")
	}
	var key HostKey
	config := &ssh.ClientConfig{
		User: "root",
		HostKeyCallback: func(_ string, _ net.Addr, k ssh.PublicKey) error {
			sum := sha256.Sum256(k.Marshal())
			key = HostKey{Type: k.Type(), Fingerprint: remote.Fingerprint(k),
				OpenSSH: "SHA256:" + base64.RawStdEncoding.EncodeToString(sum[:])}
			return errKeyRead
		},
		HostKeyAlgorithms: remote.HostKeyAlgorithms,
		Timeout:           timeout,
	}
	conn, err := ssh.Dial("tcp", address, config)
	if conn != nil {
		conn.Close()
	}
	if key.Fingerprint != "" {
		return key, nil
	}
	if err == nil {
		err = errors.New("no host key")
	}
	return HostKey{}, fault.New(fault.SSH, "Cannot reach %s over SSH / 无法通过 SSH 连接 %s: %s", host, host, err.Error())
}

// Remote is the command line's remoteMode with the graphical installer's questions: the updater checked
// against the bundle's signed catalog, every login bound to the host key the user accepted.
func (e *Engine) Remote(req RemoteRequest, ui RemoteUI) error {
	b, err := pkg.OpenBundle(e.root, req.AllowUnsigned && req.Mode == "rollback", time.Now())
	if err != nil {
		return err
	}
	defer b.Close()
	if b.Signer == "" {
		ui.Say("WARNING: unsigned bundle, its origin is not verified / 警告：未签名的通用包，来源未经验证")
	}
	updater, err := update.LoadUpdater(b.Open, b.Catalog)
	if err != nil {
		return err
	}
	dialer := &update.Dialer{Host: req.Host, Fingerprint: req.Fingerprint}
	s := &update.Session{
		Host:     req.Host,
		Password: ui.Password,
		Confirm:  ui.Confirm,
		Attempts: 3,
		Open:     dialer.Open,
		Say:      ui.Say,
		Sleep:    time.Sleep,
		Now:      time.Now,
	}
	if req.Mode == "rollback" {
		return s.Rollback(updater)
	}
	return s.Update(&update.Bundle{Open: b.Open, Catalog: b.Catalog, Raw: b.Raw, Armored: *b.Armored,
		Signers: sig.Signers, Signer: b.Signer}, updater, req.Extensions)
}
