//go:build windows || cgo

package window

import (
	"errors"
	"image"
	"testing"
	"time"

	"gioui.org/layout"
	"gioui.org/op"
	"gioui.org/unit"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/extension"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gui"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/profile"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/removal"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/service"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// stub is a Backend that answers nothing: the layout test sets the model's state itself.
type stub struct{ running bool }

var errStub = errors.New("stub")

func (s *stub) SetEvents(func(string, any))                          {}
func (s *stub) Bundle() gui.BundleInfo                               { return gui.BundleInfo{} }
func (s *stub) StateDir() string                                     { return "" }
func (s *stub) Devices() ([]adb.Device, error)                       { return nil, errStub }
func (s *stub) ConnectADB(string) (adb.Connected, error)             { return adb.Connected{}, errStub }
func (s *stub) DisconnectADB(string) (adb.Connected, error)          { return adb.Connected{}, errStub }
func (s *stub) SelectPackage(string, bool) (*txn.Package, error)     { return nil, errStub }
func (s *stub) Probe(string, string) (*txn.Device, error)            { return nil, errStub }
func (s *stub) Plan(service.PlanRequest) (*service.Planned, error)   { return nil, errStub }
func (s *stub) Run(service.RunRequest) error                         { return errStub }
func (s *stub) Cancel() (bool, bool, error)                          { return false, false, nil }
func (s *stub) CanClose() bool                                       { return !s.running }
func (s *stub) VerifyOpenWrt(string, string, string) error           { return errStub }
func (s *stub) RebootDevice(string) error                            { return errStub }
func (s *stub) OnlineFallback(string, string) (*gui.Snapshot, error) { return nil, errStub }
func (s *stub) ExpandReset(string, string) (*gui.Snapshot, error)    { return nil, errStub }
func (s *stub) Records() []*gui.Snapshot                             { return nil }
func (s *stub) RecordEntries() ([]gui.RecordEntry, error)            { return nil, errStub }
func (s *stub) Export(string, string) (string, error)                { return "", errStub }
func (s *stub) Import(string) (*gui.Snapshot, error)                 { return nil, errStub }
func (s *stub) Delete(string) error                                  { return errStub }
func (s *stub) Diagnostics(string) (string, error)                   { return "", errStub }
func (s *stub) HostKey(string) (gui.HostKey, error)                  { return gui.HostKey{}, errStub }
func (s *stub) Remote(gui.RemoteRequest, gui.RemoteUI) error         { return errStub }
func (s *stub) ImportExtensions([]string, bool) ([]service.Imported, error) {
	return nil, errStub
}

func snapshot(t *testing.T, status, stage, method string, edit func(r *txn.Record)) *gui.Snapshot {
	t.Helper()
	started := 1000.0
	r := &txn.Record{ID: "rec-0123456789", Status: status, Stage: stage, Updated: 1000, StageStartedAt: &started,
		Choices: txn.Choices{Method: method}, Details: map[string]any{},
		Package: txn.Package{Adapter: "mu300", Profile: "mu300-family", ReleaseVersion: "fusion-1.2.0", Signer: "Fusion release"},
		Device:  txn.Device{Listed: true, Serial: "SER0001234", Model: "U30 Air", Slot: "a"},
		Plan:    &txn.Plan{Method: method, Target: "/dev/block/mmcblk0p40", OpenWrtBytes: 4 << 30, AndroidBytes: 16 << 30}}
	if edit != nil {
		edit(r)
	}
	s, err := gui.DecodeSnapshot(txn.Public(r))
	if err != nil {
		t.Fatal(err)
	}
	return s
}

// frame lays the model's page and dialog out once in both languages; a missing value must not panic.
func frame(t *testing.T, name string, m *gui.Model) {
	t.Helper()
	for _, lang := range []gui.Lang{gui.Chinese, gui.English} {
		m.Lang = lang
		u := newWindow(nil, m)
		for range 2 { // the second frame lays out with the editors created by the first
			gtx := layout.Context{Ops: new(op.Ops), Constraints: layout.Exact(image.Pt(1040, 760)),
				Metric: unit.Metric{PxPerDp: 1.25, PxPerSp: 1.25}, Now: time.Now()}
			func() {
				defer func() {
					if failure := recover(); failure != nil {
						t.Fatalf("%s (%s): layout panicked: %v", name, lang, failure)
					}
				}()
				u.frame(gtx)
			}()
		}
	}
}

func TestEveryPageAndDialogLaysOut(t *testing.T) {
	backend := &stub{}
	m := gui.NewModel(backend, gui.Chinese, gui.Config{})
	m.Info = gui.BundleInfo{Path: `C:\Fusion`, Bundle: true, Version: "fusion-1.2.0", Products: []string{"mu300", "u30pro"}}
	m.Devices = []adb.Device{{Serial: "SER0001234", State: "device", Label: "U30_Air"},
		{Serial: "192.168.0.1:5555", State: "unauthorized", Wireless: true}}
	m.DevicesLoaded, m.Serial = true, "SER0001234"
	m.Records = []*gui.Snapshot{snapshot(t, "waiting_device", "android_boot", "part", nil),
		snapshot(t, "failed", "uninstall_offline", "uninstall", nil)}
	m.Banner = &gui.Banner{Kind: "error", Text: "Incompatible package / 安装包不兼容"}
	frame(t, "home", m)

	m.Screen, m.Mode, m.Method = gui.ScreenOptions, "install", "part"
	frame(t, "install options", m)
	m.Mode, m.Method = "uninstall", "uninstall"
	frame(t, "uninstall options", m)
	m.Mode, m.Method, m.Format, m.SSID, m.Key, m.APN = "other", "part", "ERASE", "我的热点", "k", "bad apn"
	m.Package = &txn.Package{Profile: "mu300-family", ReleaseVersion: "fusion-1.2.0"}
	m.Imported = []service.Imported{{Ext: &extension.Extension{ID: "a", Name: "A", Version: "1", Group: "g", Path: "/a.zip"}},
		{Ext: &extension.Extension{ID: "b", Name: "B", Version: "1", Group: "g", Path: "/b.zip"}, Signer: "x"},
		{Ext: &extension.Extension{ID: "c", Name: "C", Version: "1", Path: "/c.zip"}}}
	m.Selected = map[string]bool{"a": true}
	frame(t, "other options", m)
	m.Method = "boot"
	frame(t, "boot options", m)

	m.Screen, m.Tx, m.Word = gui.ScreenPlan, snapshot(t, "ready", "plan", "part", func(r *txn.Record) {
		r.ModelOverride = &txn.ModelApproval{Confirmation: "yes"}
	}), "ERASE"
	m.Lines = []string{"one", "two", "three"}
	m.Device = &txn.Device{Model: "U30 Air", Profile: "mu300-family", Slot: "a"}
	frame(t, "plan", m)
	m.ModelPrompt = &service.Confirmation{Kind: "model_mismatch", Warning: &profile.Warning{ExpectedModels: []string{"U30 Pro"}}}
	frame(t, "model dialog", m)
	m.ModelPrompt = nil
	m.Question = &service.Confirmation{Kind: "erase_systems", Systems: []txn.SystemProof{
		{Directory: "/openwrt", Name: "OpenWrt", ID: "openwrt", Version: "25.12.6"},
		{Directory: "/ubuntu", Name: "Ubuntu", ID: "ubuntu", Version: "24.04"}}}
	m.QuestionTyped = "ERA"
	frame(t, "systems dialog", m)
	m.Question.Kind = "migrate_third_party"
	m.Question.Container = &removal.Container{Kind: "partition", Name: "linux", Label: "openf50root", Offset: 1 << 30, Bytes: 4 << 30}
	frame(t, "migrate dialog", m)
	m.Question.Kind, m.QuestionTyped = "tf_card", ""
	m.Question.Container = &removal.Container{Kind: "tf", Name: "/dev/block/mmcblk1p1", Bytes: 8 << 30}
	frame(t, "card dialog", m)
	m.Question, m.QuestionTyped = nil, ""

	backend.running = true
	m.Screen, m.Following = gui.ScreenProgress, "rec-0123456789"
	m.Tx = snapshot(t, "running", "transfer_install", "part", func(r *txn.Record) { r.Unsafe = true })
	m.Transfer = &gui.Transfer{Name: "rootfs", Bytes: 1 << 20, Total: 4 << 20, BytesPerSec: 1 << 20}
	m.Log = []string{"12:00:00  backup", "12:00:01  write"}
	frame(t, "progress running", m)
	m.Tx = snapshot(t, "waiting_user", "openwrt_boot", "part", func(r *txn.Record) {
		r.Details = map[string]any{"host": "192.168.77.1", "reboot_manually": true, "verification_error": "SSH refused"}
	})
	frame(t, "progress openwrt", m)
	m.Tx = snapshot(t, "waiting_device", "uninstall_offline", "uninstall", func(r *txn.Record) {
		r.Uninstall = &txn.Uninstall{Armed: true}
	})
	frame(t, "progress uninstall", m)
	m.Tx = snapshot(t, "completed", "complete", "uninstall", func(r *txn.Record) {
		r.Uninstall = &txn.Uninstall{InstallationEvidence: &txn.InstallationProof{Version: 2, Source: "upstream"}}
		r.Result = map[string]any{"uninstalled": true, "filesystem_bytes": 20 << 30}
	})
	frame(t, "migration done", m)
	m.Tx = snapshot(t, "waiting_device", "uninstall_offline", "uninstall", func(r *txn.Record) {
		r.Uninstall = &txn.Uninstall{Armed: true}
	})
	m.CloseDialog = "operation"
	frame(t, "close dialog", m)
	m.CloseDialog = ""
	backend.running = false
	m.Tx = snapshot(t, "failed", "transfer_install", "part", func(r *txn.Record) {
		r.Error = map[string]any{"message": "write failed", "retryable": true}
	})
	frame(t, "progress failed", m)
	m.Tx = snapshot(t, "waiting_user", "online_fallback", "part", func(r *txn.Record) {
		r.OnlineFallback = &txn.Offer{State: "awaiting", Nonce: "n", Reason: "kernel"}
	})
	frame(t, "decision dialog", m)
	m.Tx = snapshot(t, "completed", "complete", "part", func(r *txn.Record) {
		r.Result = map[string]any{"filesystem_bytes": 4 << 30, "url": "http://192.168.77.1", "backup_directory": `C:\state\b`,
			"hotspot": map[string]any{"source": "generated", "ssid": "", "ssid_pattern": "Fusion-"}}
	})
	m.Revealed = "Gen3rated!"
	frame(t, "completed", m)

	m.Screen, m.Following, m.Tx = gui.ScreenResume, "", nil
	frame(t, "resume", m)

	m.Screen = gui.ScreenRemote
	m.Remote = gui.RemoteState{Mode: "update", Host: "192.168.77.1", Extensions: []string{"/a.zip"}, Phase: "key",
		Key: gui.HostKey{Type: "ssh-ed25519", Fingerprint: "ab", OpenSSH: "SHA256:x"}, Lines: []string{"Installed: 1.1"}}
	frame(t, "remote key", m)
	m.Remote.Phase = "confirm"
	frame(t, "remote confirm", m)
	m.Remote.Phase = "password"
	frame(t, "remote password", m)
	m.Remote.Phase, m.Remote.Message = "failed", "no"
	frame(t, "remote failed", m)

	m.Screen = gui.ScreenRecords
	m.Entries = []gui.RecordEntry{{Record: m.Records[0], Bytes: 1 << 20, Files: 3}, {Record: m.Records[1], Running: true}}
	m.EntriesLoaded = true
	frame(t, "records", m)
	m.Deleting = &m.Entries[0]
	frame(t, "delete dialog", m)
	m.Deleting, m.Exporting = nil, &m.Entries[0]
	frame(t, "export dialog", m)
}
