package gui

import (
	"errors"
	"fmt"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/extension"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/service"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// fake is a Backend over a fake device and service: it records every call, answers from its fields and
// lets the test play the engine's worker (its events and its end). It never reaches an adb.
type fake struct {
	mu      sync.Mutex
	events  func(kind string, data any)
	calls   []string
	devices []adb.Device
	records []*txn.Record
	alive   bool           // the engine's worker runs
	panics  map[string]any // calls that panic with their value

	planned   []*service.Planned // the answers of the next Plan calls, in turn
	planReqs  []service.PlanRequest
	runReqs   []service.RunRequest
	probe     *txn.Device
	imported  []service.Imported
	extPaths  []string
	entries   []RecordEntry
	fallback  *txn.Record // OnlineFallback's and ExpandReset's answer
	key       HostKey
	remote    func(req RemoteRequest, ui RemoteUI) error
	remoteReq RemoteRequest
	err       map[string]error // a call's error by name
}

func newFake() *fake {
	return &fake{
		devices: []adb.Device{{Serial: "SER0001234", State: "device", Label: "U30_Air"}},
		probe:   &txn.Device{Serial: "SER0001234", Readiness: "ready", Model: "U30 Air", Profile: "mu300-family", Slot: "a", UserdataBytes: 20 << 30},
		key:     HostKey{Type: "ssh-ed25519", Fingerprint: "ab12", OpenSSH: "SHA256:abc"},
		err:     map[string]error{},
	}
}

func (f *fake) call(name string, args ...any) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	parts := []string{name}
	for _, a := range args {
		parts = append(parts, fmt.Sprint(a))
	}
	f.calls = append(f.calls, strings.Join(parts, " "))
	if failure, ok := f.panics[name]; ok {
		panic(failure)
	}
	return f.err[name]
}

// called reports the calls whose text starts with PREFIX.
func (f *fake) called(prefix string) []string {
	f.mu.Lock()
	defer f.mu.Unlock()
	var out []string
	for _, c := range f.calls {
		if strings.HasPrefix(c, prefix) {
			out = append(out, c)
		}
	}
	return out
}

func (f *fake) setAlive(alive bool) {
	f.mu.Lock()
	f.alive = alive
	f.mu.Unlock()
}

// emit plays the worker's transaction event for R.
func (f *fake) emit(r *txn.Record) {
	r.Revision++
	f.events("transaction", txn.Public(r))
}

func (f *fake) SetEvents(e func(kind string, data any)) { f.events = e }
func (f *fake) Bundle() BundleInfo {
	f.call("Bundle")
	return BundleInfo{Path: "/bundle", Bundle: true, Signer: "Fusion release", Version: "fusion-1.2.0",
		Products: []string{"mu300", "u30pro"}}
}
func (f *fake) StateDir() string { return "/state" }
func (f *fake) Devices() ([]adb.Device, error) {
	err := f.call("Devices")
	f.mu.Lock()
	defer f.mu.Unlock()
	return append([]adb.Device(nil), f.devices...), err
}
func (f *fake) ConnectADB(address string) (adb.Connected, error) {
	err := f.call("ConnectADB", address)
	f.mu.Lock()
	defer f.mu.Unlock()
	return adb.Connected{Endpoint: address, Devices: append([]adb.Device(nil), f.devices...)}, err
}
func (f *fake) DisconnectADB(serial string) (adb.Connected, error) {
	err := f.call("DisconnectADB", serial)
	return adb.Connected{}, err
}
func (f *fake) SelectPackage(serial string, allowUnsigned bool) (*txn.Package, error) {
	err := f.call("SelectPackage", serial, allowUnsigned)
	return &txn.Package{Adapter: "mu300", Profile: "mu300-family", Path: "/cache/mu300", ReleaseVersion: "fusion-1.2.0",
		Signer: "Fusion release"}, err
}
func (f *fake) Probe(serial, method string) (*txn.Device, error) {
	err := f.call("Probe", serial, method)
	return f.probe, err
}
func (f *fake) ImportExtensions(paths []string, allowUnsigned bool) ([]service.Imported, error) {
	err := f.call("ImportExtensions", strings.Join(paths, ","), allowUnsigned)
	f.mu.Lock()
	f.extPaths = paths
	f.mu.Unlock()
	return f.imported, err
}
func (f *fake) Plan(req service.PlanRequest) (*service.Planned, error) {
	err := f.call("Plan", req.Choices.Method)
	f.mu.Lock()
	defer f.mu.Unlock()
	f.planReqs = append(f.planReqs, req)
	if err != nil || len(f.planned) == 0 {
		return nil, errors.Join(err, errors.New("no plan"))
	}
	p := f.planned[0]
	f.planned = f.planned[1:]
	return p, nil
}
func (f *fake) Run(req service.RunRequest) error {
	err := f.call("Run", req.ID, req.Start, req.Confirmed)
	f.mu.Lock()
	defer f.mu.Unlock()
	f.runReqs = append(f.runReqs, req)
	if err == nil {
		f.alive = true
	}
	return err
}
func (f *fake) Cancel() (bool, bool, error) {
	err := f.call("Cancel")
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.alive, false, err
}
func (f *fake) CanClose() bool {
	f.mu.Lock()
	defer f.mu.Unlock()
	return !f.alive
}
func (f *fake) VerifyOpenWrt(id, host, password string) error {
	return f.call("VerifyOpenWrt", id, host, password)
}
func (f *fake) RebootDevice(id string) error { return f.call("RebootDevice", id) }
func (f *fake) OnlineFallback(id, nonce string) (*Snapshot, error) {
	if err := f.call("OnlineFallback", id, nonce); err != nil {
		return nil, err
	}
	return DecodeSnapshot(txn.Public(f.fallback))
}
func (f *fake) ExpandReset(id, nonce string) (*Snapshot, error) {
	if err := f.call("ExpandReset", id, nonce); err != nil {
		return nil, err
	}
	return DecodeSnapshot(txn.Public(f.fallback))
}
func (f *fake) Records() []*Snapshot {
	f.call("Records")
	f.mu.Lock()
	defer f.mu.Unlock()
	var out []*Snapshot
	for _, r := range f.records {
		s, _ := DecodeSnapshot(txn.Public(r))
		out = append(out, s)
	}
	return out
}
func (f *fake) RecordEntries() ([]RecordEntry, error) {
	err := f.call("RecordEntries")
	f.mu.Lock()
	defer f.mu.Unlock()
	return append([]RecordEntry(nil), f.entries...), err
}
func (f *fake) Export(id, path string) (string, error) { return path, f.call("Export", id, path) }
func (f *fake) Import(directory string) (*Snapshot, error) {
	if err := f.call("Import", directory); err != nil {
		return nil, err
	}
	return DecodeSnapshot(txn.Public(record("imported", "cancelled", "transfer_install", "part")))
}
func (f *fake) Delete(id string) error { return f.call("Delete", id) }
func (f *fake) Diagnostics(id string) (string, error) {
	return "diagnostics of " + id, f.call("Diagnostics", id)
}
func (f *fake) HostKey(host string) (HostKey, error) { return f.key, f.call("HostKey", host) }
func (f *fake) Remote(req RemoteRequest, ui RemoteUI) error {
	f.call("Remote", req.Mode, req.Host, req.Fingerprint)
	f.mu.Lock()
	f.remoteReq = req
	run := f.remote
	f.mu.Unlock()
	if run == nil {
		return nil
	}
	return run(req, ui)
}

// record is a record of METHOD at STAGE and STATUS.
func record(id, status, stage, method string) *txn.Record {
	started := 1000.0
	return &txn.Record{ID: id, Created: 900, Updated: 1000, Status: status, Stage: stage, StageStartedAt: &started,
		Choices: txn.Choices{Method: method},
		Package: txn.Package{Adapter: "mu300", Profile: "mu300-family", Path: "/cache/mu300", ReleaseVersion: "fusion-1.2.0",
			Name: "MU300 Fusion", Signer: "Fusion release"},
		Device:  txn.Device{Listed: true, Serial: "SER0001234", Model: "U30 Air", Profile: "mu300-family", Slot: "a"},
		Details: map[string]any{}}
}

// planRecord is a ready plan of METHOD.
func planRecord(id, method string, plan *txn.Plan) *txn.Record {
	r := record(id, "ready", "plan", method)
	plan.Method = method
	r.Plan = plan
	return r
}

func imported(id, group string) service.Imported {
	return service.Imported{Ext: &extension.Extension{ID: id, Name: "Ext " + id, Version: "1.0", Group: group,
		Path: "/ext/" + id + ".zip"}, Signer: "Fusion release", File: "/ext/" + id + ".zip"}
}

// bundled is a package the engine took from the bundle BUNDLE (D66).
func bundled(id, group, bundle string) service.Imported {
	return service.Imported{Ext: &extension.Extension{ID: id, Name: "Ext " + id, Version: "1.0", Group: group},
		Signer: "Fusion release", File: bundle, Member: id + "-1.0.fusion-ext.zip"}
}

// harness is a model over a fake, its clock and its settle loop.
type harness struct {
	t   *testing.T
	f   *fake
	m   *Model
	now time.Time
	mu  sync.Mutex
}

func newHarness(t *testing.T, f *fake) *harness {
	h := &harness{t: t, f: f, now: time.Unix(2000, 0)}
	h.m = NewModel(f, English, Config{Now: h.clock})
	h.m.Start()
	h.settle()
	return h
}

func (h *harness) clock() time.Time {
	h.mu.Lock()
	defer h.mu.Unlock()
	return h.now
}

func (h *harness) advance(d time.Duration) {
	h.mu.Lock()
	h.now = h.now.Add(d)
	h.mu.Unlock()
}

// settle pumps the model until its background work is applied (or waits for the user).
func (h *harness) settle() {
	h.t.Helper()
	deadline := time.Now().Add(5 * time.Second)
	for {
		h.m.Pump()
		if h.m.Idle() {
			h.m.Pump()
			if h.m.Idle() {
				return
			}
		}
		if time.Now().After(deadline) {
			h.t.Fatalf("the model did not settle (inflight %d, waiting %d)", h.m.inflight.Load(), h.m.waitingUI.Load())
		}
		time.Sleep(time.Millisecond)
	}
}

// act carries out ACTION, which must be available, and settles.
func (h *harness) act(action string) {
	h.t.Helper()
	if !h.m.Can(action) {
		h.t.Fatalf("%s is not available on %s (dialog %q); available: %v; banner: %+v", action, h.m.Screen, h.m.Dialog(),
			h.m.Actions(), h.m.Banner)
	}
	h.m.Act(action)
	h.settle()
}

// event plays an engine event and settles.
func (h *harness) emit(r *txn.Record) {
	h.f.emit(r)
	h.settle()
}

func (h *harness) can(actions ...string) {
	h.t.Helper()
	for _, a := range actions {
		if !h.m.Can(a) {
			h.t.Errorf("%s should be available on %s (dialog %q); available: %v", a, h.m.Screen, h.m.Dialog(), h.m.Actions())
		}
	}
}

func (h *harness) cannot(actions ...string) {
	h.t.Helper()
	for _, a := range actions {
		if h.m.Can(a) {
			h.t.Errorf("%s should not be available on %s (dialog %q)", a, h.m.Screen, h.m.Dialog())
		}
	}
}

func (h *harness) screen(want Screen) {
	h.t.Helper()
	if h.m.Screen != want {
		h.t.Fatalf("screen %s, want %s (banner %+v)", h.m.Screen, want, h.m.Banner)
	}
}

func (h *harness) banner(kind, contains string) {
	h.t.Helper()
	b := h.m.Banner
	if b == nil || b.Kind != kind || !strings.Contains(b.Text, contains) {
		h.t.Fatalf("banner %+v, want %s containing %q", b, kind, contains)
	}
}
