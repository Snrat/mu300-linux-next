// Package txn keeps the installation records (docs/INSTALLER-CONTRACT.zh-CN.md section 6): format 2, a
// Record whose every key is typed: the shell (identity, revision, status and stage, the write ledger, error
// and result) and each operation's state. Records of format 1, which the Python backend wrote, are not read.
package txn

import (
	"bytes"
	"encoding/json"
	"errors"
	"io/fs"
	"math"
	"os"
	"path/filepath"
	"regexp"
	"runtime"
	"sort"
	"strings"
	"sync"
	"time"

	"crypto/rand"
	"encoding/hex"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pystr"
)

// Version is the record format: 2 since the Go-native engine (contract D32).
const Version = 2

// Effect is one entry of the write ledger: a device write "started" (saved before it begins) or "done"
// (saved once it was verified, with what it returned).
type Effect struct {
	State  string
	Time   float64
	Result any
}

// MarshalJSON writes a done entry with its result (also a null one) and a started entry without.
func (e *Effect) MarshalJSON() ([]byte, error) {
	m := map[string]any{"state": e.State, "time": e.Time}
	if e.State == "done" {
		m["result"] = e.Result
	}
	return json.Marshal(m)
}

// Record is one transaction.json. A key the record does not know makes it damaged; the optional parts are
// written only when set.
type Record struct {
	ID       string
	Created  float64
	Updated  float64
	Revision int64
	Status   string
	Stage    string
	// Details is nil before the first stage change (the key is then absent).
	Details map[string]any
	// StageStartedAt and StageFinishedAt are nil while absent.
	StageStartedAt  *float64
	StageFinishedAt *float64
	Completed       []string
	Effects         map[string]*Effect
	Unsafe          bool
	CancelRequested bool
	// Error and Result are null while nil.
	Error  map[string]any
	Result map[string]any
	// Choices are the user's choices for the operation.
	Choices Choices
	// Package is the verified package the operation uses.
	Package Package
	// Device is the device as the plan's probe found it (an operation may update it).
	Device Device
	// Plan is what the operation decided; nil for an operation without a plan (written as {}).
	Plan *Plan
	// OnlineShrink is an online resize's progress and OnlineFallback the offer of an erase-data plan after
	// the resize was refused; each nil (absent) until there is one.
	OnlineShrink   *OnlineShrink
	OnlineFallback *Offer
	// Uninstall and Expand are a removal's and an expansion's state (nil for other operations).
	Uninstall *Uninstall
	Expand    *Expand
	// Prepared is the first stage of a two-stage installation (nil for a record without one).
	Prepared *Preparation
	// Hotspot is the hotspot an installation set up, Secrets its password (or the fingerprint left of it).
	Hotspot *Hotspot
	Secrets *Secrets
	// ModelOverride is the user's approval of a model mismatch.
	ModelOverride *ModelApproval
	// DataDirectory is the record's folder when it was planned (an import moves the record's paths from it).
	DataDirectory string
	// Extensions are the extension packages an installation places in the image.
	Extensions []Extension
	// GenericDevice is the Android the installation's generic boot was bound to.
	GenericDevice *VendorIdentity
	// BackupStaging is the device folder a partition backup is staged in while it runs.
	BackupStaging string
	// OpenWrtConfirmed: the user confirmed OpenWrt booted; ADBRebootRequested: the engine asked the device
	// to restart over ADB (cleared when that failed).
	OpenWrtConfirmed   bool
	ADBRebootRequested bool
	// CapacityCheck is an installation's final capacity check, AndroidCapacityCheck a removal's.
	CapacityCheck        *CapacityCheck
	AndroidCapacityCheck *AndroidCapacityCheck
	// TransportHistory are the connections a removal moved away from.
	TransportHistory []TransportChange
}

// keys are the keys of a record; any other makes it damaged.
var keys = map[string]bool{"version": true, "id": true, "created": true, "updated": true, "revision": true,
	"status": true, "stage": true, "details": true, "stage_started_at": true, "stage_finished_at": true,
	"completed": true, "effects": true, "unsafe": true, "cancel_requested": true, "error": true, "result": true,
	"choices": true, "package": true, "device": true, "plan": true, "online_shrink": true, "online_fallback": true,
	"uninstall": true, "expand": true, "prepared": true, "hotspot": true, "secrets": true, "model_override": true,
	"data_directory": true, "extensions": true, "generic_device": true, "backup_staging": true,
	"openwrt_confirmed": true, "adb_reboot_requested": true, "capacity_check": true, "android_capacity_check": true,
	"transport_history": true}

// MarshalJSON writes the record as one object.
func (r *Record) MarshalJSON() ([]byte, error) {
	m := make(map[string]any, len(keys))
	completed := r.Completed
	if completed == nil {
		completed = []string{}
	}
	effects := r.Effects
	if effects == nil {
		effects = map[string]*Effect{}
	}
	m["version"], m["id"], m["created"], m["updated"], m["revision"] = Version, r.ID, r.Created, r.Updated, r.Revision
	m["status"], m["stage"], m["completed"], m["effects"] = r.Status, r.Stage, completed, effects
	m["unsafe"], m["cancel_requested"] = r.Unsafe, r.CancelRequested
	m["error"], m["result"], m["choices"], m["package"] = nilMap(r.Error), nilMap(r.Result), r.Choices, r.Package
	m["device"], m["plan"] = r.Device, r.Plan
	if r.Plan == nil {
		m["plan"] = map[string]any{}
	}
	optional(m, "online_shrink", r.OnlineShrink)
	optional(m, "online_fallback", r.OnlineFallback)
	optional(m, "uninstall", r.Uninstall)
	optional(m, "expand", r.Expand)
	optional(m, "prepared", r.Prepared)
	optional(m, "hotspot", r.Hotspot)
	optional(m, "secrets", r.Secrets)
	optional(m, "model_override", r.ModelOverride)
	optional(m, "generic_device", r.GenericDevice)
	optional(m, "capacity_check", r.CapacityCheck)
	optional(m, "android_capacity_check", r.AndroidCapacityCheck)
	if r.DataDirectory != "" {
		m["data_directory"] = r.DataDirectory
	}
	if len(r.Extensions) > 0 {
		m["extensions"] = r.Extensions
	}
	if r.BackupStaging != "" {
		m["backup_staging"] = r.BackupStaging
	}
	if r.OpenWrtConfirmed {
		m["openwrt_confirmed"] = true
	}
	if r.ADBRebootRequested {
		m["adb_reboot_requested"] = true
	}
	if len(r.TransportHistory) > 0 {
		m["transport_history"] = r.TransportHistory
	}
	if r.Details != nil {
		m["details"] = r.Details
	}
	if r.StageStartedAt != nil {
		m["stage_started_at"] = *r.StageStartedAt
	}
	if r.StageFinishedAt != nil {
		m["stage_finished_at"] = *r.StageFinishedAt
	}
	return json.Marshal(m)
}

// optional puts PART into M under KEY when it is set.
func optional[T any](m map[string]any, key string, part *T) {
	if part != nil {
		m[key] = part
	}
}

// nilMap is M, or a JSON null for a nil map.
func nilMap(m map[string]any) any {
	if m == nil {
		return nil
	}
	return m
}

func number(v any) (float64, bool) {
	switch n := v.(type) {
	case json.Number:
		f, err := n.Float64()
		return f, err == nil && !math.IsInf(f, 0) && !math.IsNaN(f)
	case float64:
		return n, true
	case int:
		return float64(n), true
	case int64:
		return float64(n), true
	}
	return 0, false
}

// typedParts are the parts of a transaction.json read into their own types, from their text (the device
// keeps its key order).
type typedParts struct {
	Device               json.RawMessage `json:"device"`
	Plan                 json.RawMessage `json:"plan"`
	OnlineShrink         json.RawMessage `json:"online_shrink"`
	OnlineFallback       json.RawMessage `json:"online_fallback"`
	Uninstall            json.RawMessage `json:"uninstall"`
	Expand               json.RawMessage `json:"expand"`
	Prepared             json.RawMessage `json:"prepared"`
	Hotspot              json.RawMessage `json:"hotspot"`
	Secrets              json.RawMessage `json:"secrets"`
	ModelOverride        json.RawMessage `json:"model_override"`
	DataDirectory        json.RawMessage `json:"data_directory"`
	Extensions           json.RawMessage `json:"extensions"`
	GenericDevice        json.RawMessage `json:"generic_device"`
	BackupStaging        json.RawMessage `json:"backup_staging"`
	OpenWrtConfirmed     json.RawMessage `json:"openwrt_confirmed"`
	ADBRebootRequested   json.RawMessage `json:"adb_reboot_requested"`
	CapacityCheck        json.RawMessage `json:"capacity_check"`
	AndroidCapacityCheck json.RawMessage `json:"android_capacity_check"`
	TransportHistory     json.RawMessage `json:"transport_history"`
}

// strict decodes DATA into V: an error for an unknown key or a value of another type.
func strict(data json.RawMessage, v any) error {
	d := json.NewDecoder(bytes.NewReader(data))
	d.DisallowUnknownFields()
	return d.Decode(v)
}

// fromMap is the Record of a decoded transaction.json (format 2) and its typed parts' text: an error when
// its shell is not well formed.
func fromMap(m map[string]any, parts typedParts) (*Record, error) {
	bad := fault.New(fault.Invalid, "Unsupported or damaged transaction / 事务版本不支持或记录损坏")
	if v, ok := number(m["version"]); !ok || v != Version {
		return nil, bad
	}
	for k := range m {
		if !keys[k] {
			return nil, bad
		}
	}
	r := &Record{Effects: map[string]*Effect{}}
	var ok bool
	if r.ID, ok = m["id"].(string); !ok {
		return nil, bad
	}
	created, ok1 := number(m["created"])
	updated, ok2 := number(m["updated"])
	revision, ok3 := number(m["revision"])
	r.Status, ok = m["status"].(string)
	stage, ok4 := m["stage"].(string)
	unsafe, ok5 := m["unsafe"].(bool)
	cancel, ok6 := m["cancel_requested"].(bool)
	if !ok || !ok1 || !ok2 || !ok3 || !ok4 || !ok5 || !ok6 || revision != math.Trunc(revision) {
		return nil, bad
	}
	r.Created, r.Updated, r.Revision, r.Stage, r.Unsafe, r.CancelRequested = created, updated, int64(revision), stage,
		unsafe, cancel
	if v, present := m["details"]; present {
		if r.Details, ok = v.(map[string]any); !ok {
			return nil, bad
		}
	}
	for key, field := range map[string]**float64{"stage_started_at": &r.StageStartedAt, "stage_finished_at": &r.StageFinishedAt} {
		if v, present := m[key]; present {
			f, ok := number(v)
			if !ok {
				return nil, bad
			}
			*field = &f
		}
	}
	completed, ok := m["completed"].([]any)
	if !ok {
		return nil, bad
	}
	r.Completed = []string{}
	for _, n := range completed {
		name, ok := n.(string)
		if !ok {
			return nil, bad
		}
		r.Completed = append(r.Completed, name)
	}
	effects, ok := m["effects"].(map[string]any)
	if !ok {
		return nil, bad
	}
	for name, v := range effects {
		entry, ok := v.(map[string]any)
		if !ok {
			return nil, bad
		}
		state, _ := entry["state"].(string)
		at, _ := number(entry["time"])
		r.Effects[name] = &Effect{State: state, Time: at, Result: entry["result"]}
	}
	for key, field := range map[string]*map[string]any{"error": &r.Error, "result": &r.Result} {
		switch v := m[key].(type) {
		case nil:
		case map[string]any:
			*field = v
		default:
			return nil, bad
		}
	}
	choices, err := ParseChoices(m["choices"])
	if err != nil {
		return nil, bad
	}
	r.Choices = choices
	if r.Package, err = DecodePackage(m["package"]); err != nil {
		return nil, bad
	}
	if len(parts.Device) == 0 || json.Unmarshal(parts.Device, &r.Device) != nil {
		return nil, bad
	}
	if len(parts.Plan) == 0 {
		return nil, bad
	}
	if r.Plan, err = decodePlan(parts.Plan); err != nil {
		return nil, bad
	}
	for _, part := range []struct {
		data json.RawMessage
		into any
	}{{parts.OnlineShrink, &r.OnlineShrink}, {parts.OnlineFallback, &r.OnlineFallback}, {parts.Uninstall, &r.Uninstall},
		{parts.Expand, &r.Expand}, {parts.Prepared, &r.Prepared}, {parts.Hotspot, &r.Hotspot}, {parts.Secrets, &r.Secrets},
		{parts.ModelOverride, &r.ModelOverride}, {parts.DataDirectory, &r.DataDirectory}, {parts.Extensions, &r.Extensions},
		{parts.GenericDevice, &r.GenericDevice}, {parts.BackupStaging, &r.BackupStaging},
		{parts.OpenWrtConfirmed, &r.OpenWrtConfirmed}, {parts.ADBRebootRequested, &r.ADBRebootRequested},
		{parts.CapacityCheck, &r.CapacityCheck}, {parts.AndroidCapacityCheck, &r.AndroidCapacityCheck},
		{parts.TransportHistory, &r.TransportHistory}} {
		if len(part.data) > 0 && strict(part.data, part.into) != nil {
			return nil, bad
		}
	}
	return r, nil
}

// Decode reads the Record of a transaction.json's bytes.
func Decode(data []byte) (*Record, error) {
	d := json.NewDecoder(bytes.NewReader(data))
	d.UseNumber()
	var m map[string]any
	var parts typedParts
	if err := d.Decode(&m); err != nil || m == nil || json.Unmarshal(data, &parts) != nil {
		return nil, fault.New(fault.Invalid, "Unsupported or damaged transaction / 事务版本不支持或记录损坏")
	}
	return fromMap(m, parts)
}

// Complete adds NAME to the completed writes, once.
func (r *Record) Complete(name string) {
	for _, n := range r.Completed {
		if n == name {
			return
		}
	}
	r.Completed = append(r.Completed, name)
}

// Done reports whether the write NAME is recorded as done.
func (r *Record) Done(name string) bool {
	e := r.Effects[name]
	return e != nil && e.State == "done"
}

// Map is the record as a decoded JSON object (numbers as json.Number), for code that reads it as data.
func (r *Record) Map() map[string]any {
	out, _ := clone(r).(map[string]any)
	return out
}

// AppDirectory is the per-user application data directory (state.app_directory).
func AppDirectory() string {
	home, _ := os.UserHomeDir()
	if runtime.GOOS == "darwin" {
		return filepath.Join(home, "Library", "Application Support", "OpenWrt-Installer")
	}
	if base := os.Getenv("LOCALAPPDATA"); base != "" {
		return filepath.Join(base, "OpenWrt-Installer")
	}
	return filepath.Join(home, ".local", "share", "OpenWrt-Installer")
}

// Store is a records directory.
type Store struct{ Base string }

// Open makes BASE (the application data directory when empty).
func Open(base string) (*Store, error) {
	if base == "" {
		base = AppDirectory()
	}
	abs, err := filepath.Abs(base)
	if err != nil {
		return nil, err
	}
	if err := os.MkdirAll(abs, 0o700); err != nil {
		return nil, err
	}
	return &Store{Base: abs}, nil
}

var idPattern = regexp.MustCompile(`^[a-f0-9]{32}$`)

// Directory is the folder of transaction ID.
func (s *Store) Directory(id string) (string, error) {
	if !idPattern.MatchString(id) {
		return "", fault.New(fault.Invalid, "Invalid transaction ID")
	}
	return filepath.Join(s.Base, "transactions", id), nil
}

// Now is time.time().
func Now() float64 { return float64(time.Now().UnixNano()) / 1e9 }

func intOf(v any) int64 {
	switch n := v.(type) {
	case json.Number:
		i, _ := n.Int64()
		return i
	case int:
		return int64(n)
	case int64:
		return n
	case float64:
		return int64(n)
	}
	return 0
}

// AtomicJSON writes VALUE as state.atomic_json does: a temporary file in the same folder, flushed and
// synced, then renamed over the old one, which is never truncated. The folder is synced too where the
// system allows it (D5), and is created private.
func AtomicJSON(path string, value any) error {
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
		return err
	}
	var b bytes.Buffer
	e := json.NewEncoder(&b)
	e.SetEscapeHTML(false)
	e.SetIndent("", "  ")
	if err := e.Encode(value); err != nil {
		return err
	}
	data := bytes.TrimSuffix(b.Bytes(), []byte("\n"))
	f, err := os.CreateTemp(filepath.Dir(path), ".checkpoint-")
	if err != nil {
		return err
	}
	temp := f.Name()
	defer os.Remove(temp)
	if _, err := f.Write(data); err != nil {
		f.Close()
		return err
	}
	if err := f.Sync(); err != nil {
		f.Close()
		return err
	}
	if err := f.Close(); err != nil {
		return err
	}
	if err := os.Rename(temp, path); err != nil {
		return err
	}
	if runtime.GOOS != "windows" {
		if dir, err := os.Open(filepath.Dir(path)); err == nil {
			dir.Sync()
			dir.Close()
		}
	}
	return nil
}

// Save writes R with the next revision.
func (s *Store) Save(r *Record) error {
	r.Revision++
	r.Updated = Now()
	directory, err := s.Directory(r.ID)
	if err != nil {
		return err
	}
	return AtomicJSON(filepath.Join(directory, "transaction.json"), r)
}

// Load reads transaction ID.
func (s *Store) Load(id string) (*Record, error) {
	directory, err := s.Directory(id)
	if err != nil {
		return nil, err
	}
	data, err := ReadFile(filepath.Join(directory, "transaction.json"))
	if err != nil {
		return nil, err
	}
	r, err := Decode(data)
	if err != nil || r.ID != id {
		return nil, fault.New(fault.Invalid, "Unsupported or damaged transaction / 事务版本不支持或记录损坏")
	}
	return r, nil
}

// ReadFile is os.ReadFile with a missing file reported as Python reports it (FileNotFoundError and its
// message), which the protocol passes on.
func ReadFile(path string) ([]byte, error) {
	data, err := os.ReadFile(path)
	if errors.Is(err, fs.ErrNotExist) {
		return nil, fault.New(fault.NotFound, "%s", "[Errno 2] No such file or directory: "+pystr.Repr(path))
	}
	return data, err
}

// List returns the loadable, well-formed records, newest first.
func (s *Store) List() []*Record {
	paths, _ := filepath.Glob(filepath.Join(s.Base, "transactions", "*", "transaction.json"))
	var records []*Record
	for _, path := range paths {
		r, err := s.Load(filepath.Base(filepath.Dir(path)))
		if err != nil {
			continue
		}
		records = append(records, r)
	}
	sort.SliceStable(records, func(i, j int) bool { return records[i].Updated > records[j].Updated })
	return records
}

func newID() string {
	b := make([]byte, 16)
	if _, err := rand.Read(b); err != nil {
		panic(err)
	}
	b[6] = b[6]&0x0f | 0x40 // uuid4().hex
	b[8] = b[8]&0x3f | 0x80
	return hex.EncodeToString(b)
}

// Create saves a new ready record for a plan.
func (s *Store) Create(identity Package, device Device, choices Choices, plan *Plan) (*Record, error) {
	r := &Record{ID: newID(), Created: Now(), Status: "ready", Stage: "plan", Completed: []string{},
		Effects: map[string]*Effect{}, Choices: choices, Package: identity, Device: device, Plan: plan}
	return r, s.Save(r)
}

// clone is a deep copy through JSON.
func clone(v any) any {
	data, err := json.Marshal(v)
	if err != nil {
		return nil
	}
	var out any
	d := json.NewDecoder(bytes.NewReader(data))
	d.UseNumber()
	d.Decode(&out)
	return out
}

// Public is the snapshot frontends and events see of a record (or a device): serial, CID and SSH key
// reduced to their last four characters, the effects, the secrets and a preparation (its token) removed.
func Public(r any) map[string]any {
	out, _ := clone(r).(map[string]any)
	if out == nil {
		out = map[string]any{}
	}
	var redact func(any)
	redact = func(v any) {
		switch t := v.(type) {
		case map[string]any:
			for key, item := range t {
				lower := strings.ToLower(key)
				if s, ok := item.(string); ok && (lower == "serial" || lower == "cid" || lower == "ssh_key") {
					runes := []rune(s)
					if len(runes) > 4 {
						runes = runes[len(runes)-4:]
					}
					t[key] = "••••" + string(runes)
				} else {
					redact(item)
				}
			}
		case []any:
			for _, item := range t {
				redact(item)
			}
		}
	}
	redact(out)
	delete(out, "prepared")
	delete(out, "effects")
	delete(out, "secrets")
	return out
}

// Context is one operation on a record: its stages, log and cancellation (state.Context).
type Context struct {
	Store   *Store
	Record  *Record
	Emit    func(kind string, data any)
	Private []string
	Cancel  bool
	// Reveal is the generated hotspot password while the completion is reported: the one snapshot that
	// carries it (contract D6). The record never stores it in its result.
	Reveal  string
	logLock sync.Mutex
}

// Directory is the record's folder.
func (c *Context) Directory() string {
	d, _ := c.Store.Directory(c.Record.ID)
	return d
}

// Snapshot emits and returns the public record.
func (c *Context) Snapshot() map[string]any {
	out := Public(c.Record)
	if result, ok := out["result"].(map[string]any); ok && c.Reveal != "" {
		if hotspot, ok := result["hotspot"].(map[string]any); ok && hotspot["source"] == "generated" {
			hotspot["password"] = c.Reveal
		}
	}
	if c.Emit != nil {
		c.Emit("transaction", out)
	}
	return out
}

// Stage moves the record to STAGE with STATUS and DETAILS, keeping the phase's start time.
func (c *Context) Stage(stage, status string, details map[string]any) error {
	if details == nil {
		details = map[string]any{}
	}
	now := Now()
	r := c.Record
	phaseChanged := stage != r.Stage || details["tool"] != r.Details["tool"]
	previousStatus := r.Status
	resumed := (previousStatus == "ready" || previousStatus == "failed" || previousStatus == "cancelled") &&
		(status == "running" || status == "waiting_user" || status == "waiting_device")
	if phaseChanged && stage != "complete" || resumed {
		r.StageStartedAt = &now
	} else if r.StageStartedAt == nil {
		started := r.Updated // when it was last saved; now for a record never saved
		if started == 0 {
			started = now
		}
		r.StageStartedAt = &started
	}
	if status == "completed" || status == "failed" || status == "cancelled" {
		r.StageFinishedAt = &now
	} else {
		r.StageFinishedAt = nil
	}
	r.Stage, r.Status, r.Details = stage, status, details
	if err := c.Store.Save(c.Record); err != nil {
		return err
	}
	c.Snapshot()
	c.Log("STAGE "+stage+" / "+status, "debug", "state")
	return nil
}

// Boundary is a safe point: it stops a cancelled operation.
func (c *Context) Boundary() error {
	if c.Cancel || c.Record.CancelRequested {
		return fault.New(fault.Cancelled, "")
	}
	return nil
}

func (c *Context) secrets() []string {
	var out []string
	for _, s := range []string{c.Record.Device.Serial, c.Record.Device.CID} {
		if s != "" {
			out = append(out, s)
		}
	}
	if secrets := c.Record.Secrets; secrets != nil {
		for _, s := range []string{secrets.WifiKey, secrets.WifiKeyFingerprint} {
			if s != "" {
				out = append(out, s)
			}
		}
	}
	return append(out, c.Private...)
}

// Sanitize redacts MESSAGE with the record's identifiers and secrets (Context.sanitize).
func (c *Context) Sanitize(message string) string { return Redact(message, c.secrets()) }

// Log appends a redacted line to the record's debug.ndjson (4 MiB, one previous file) and emits it.
func (c *Context) Log(message, level, scope string) {
	text := Redact(message, c.secrets())
	if r := []rune(text); len(r) > 32768 {
		text = string(r[:32768])
	}
	event := map[string]any{"time": Now(), "level": level, "scope": scope, "stage": c.Record.Stage, "message": text}
	c.logLock.Lock()
	func() {
		defer c.logLock.Unlock()
		path := filepath.Join(c.Directory(), "debug.ndjson")
		if info, err := os.Stat(path); err == nil && info.Size() > 4*1024*1024 {
			os.Rename(path, filepath.Join(c.Directory(), "debug.previous.ndjson"))
		}
		f, err := os.OpenFile(path, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o600)
		if err != nil {
			return
		}
		defer f.Close()
		var b bytes.Buffer
		e := json.NewEncoder(&b)
		e.SetEscapeHTML(false)
		if e.Encode(event) == nil {
			f.Write(b.Bytes())
		}
	}()
	if c.Emit != nil {
		c.Emit("log", event)
	}
}

// Transfer emits transfer progress.
func (c *Context) Transfer(name string, done, total int64, since time.Time) {
	rate := float64(done) / math.Max(time.Since(since).Seconds(), .001)
	if c.Emit != nil {
		c.Emit("transfer", map[string]any{"name": name, "bytes": done, "total": total, "bytes_per_second": rate})
	}
}

// ErrNotFound reports a missing record.
var ErrNotFound = errors.New("record not found")

var (
	credential = regexp.MustCompile(`(?im)((?:[\w-]*(?:password|passwd|wifi_key|pwhash|token)|密码|密钥|key)\s*[:=]\s*)(?:'[^']*'|"[^"]*"|[^\s;,]+)`)
	identifier = regexp.MustCompile(`\b[a-fA-F0-9]{32}\b`)
	terminal   = regexp.MustCompile("\x1b\\[[0-?]*[ -/]*[@-~]")
)

// Redact is diagnostics.redact: the given secrets, credential assignments and 32-digit identifiers
// masked, terminal control sequences and NULs removed.
func Redact(text string, secrets []string) string {
	unique := map[string]bool{}
	for _, s := range secrets {
		if s != "" {
			unique[s] = true
		}
	}
	ordered := make([]string, 0, len(unique))
	for s := range unique {
		ordered = append(ordered, s)
	}
	sort.SliceStable(ordered, func(i, j int) bool { return len([]rune(ordered[i])) > len([]rune(ordered[j])) })
	for _, s := range ordered {
		text = strings.ReplaceAll(text, s, "[redacted]")
	}
	text = credential.ReplaceAllString(text, "${1}[redacted]")
	text = identifier.ReplaceAllString(text, "[redacted-id]")
	return strings.ReplaceAll(terminal.ReplaceAllString(text, ""), "\x00", "")
}

// Effect runs one device write under the ledger (state.Context.effect): skipped when it is already done,
// refused when a write that cannot be repeated was interrupted, recorded as started before and as done
// after, with the record saved at both points.
// Crash, when set, is called at each point of an effect that the ledger makes a resume start from: before
// it starts, once "started" is saved, when its write returned, and once "done" is saved. Only the
// conformance build sets it (conformance.go): the harness ends the process there to resume from that node.
var Crash func(effect, point string)

func crash(effect, point string) {
	if Crash != nil {
		Crash(effect, point)
	}
}

func (c *Context) Effect(name string, retrySafe bool, operation func() (any, error)) (any, error) {
	r := c.Record
	if r.Effects == nil {
		r.Effects = map[string]*Effect{}
	}
	if entry := r.Effects[name]; entry != nil {
		if entry.State == "done" {
			c.Log("SKIP verified effect: "+name, "debug", "effect")
			return entry.Result, nil
		}
		if !retrySafe {
			return nil, fault.New(fault.Recovery, "Interrupted write requires readback / 写入中断，必须复核: %s", name)
		}
	}
	crash(name, "before")
	if err := c.Boundary(); err != nil {
		return nil, err
	}
	r.Effects[name] = &Effect{State: "started", Time: Now()}
	r.Unsafe = !retrySafe
	if err := c.Store.Save(r); err != nil {
		return nil, err
	}
	c.Snapshot()
	c.Log("BEGIN effect: "+name, "debug", "effect")
	crash(name, "begin")
	result, err := operation()
	if err != nil {
		return nil, err
	}
	crash(name, "end")
	r.Effects[name] = &Effect{State: "done", Time: Now(), Result: result}
	r.Unsafe = false
	r.Complete(name)
	if err := c.Store.Save(c.Record); err != nil {
		return nil, err
	}
	c.Snapshot()
	c.Log("VERIFIED effect: "+name, "debug", "effect")
	crash(name, "done")
	return result, c.Boundary()
}
