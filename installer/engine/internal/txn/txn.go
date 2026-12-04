// Package txn keeps the installation records: installer/backend/state.py's Store and Context, format 1
// (docs/INSTALLER-CONTRACT.zh-CN.md section 6). Records written here and by the Python backend are the
// same format; either can read and continue the other's.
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

// Version is the record format.
const Version = 1

// Record is one transaction.json, decoded with numbers kept as written.
type Record = map[string]any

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
func (s *Store) Save(r Record) error {
	r["revision"] = intOf(r["revision"]) + 1
	r["updated"] = Now()
	directory, err := s.Directory(r["id"].(string))
	if err != nil {
		return err
	}
	return AtomicJSON(filepath.Join(directory, "transaction.json"), r)
}

func decode(data []byte) (Record, error) {
	d := json.NewDecoder(bytes.NewReader(data))
	d.UseNumber()
	var r Record
	if err := d.Decode(&r); err != nil {
		return nil, err
	}
	return r, nil
}

// Load reads transaction ID.
func (s *Store) Load(id string) (Record, error) {
	directory, err := s.Directory(id)
	if err != nil {
		return nil, err
	}
	data, err := ReadFile(filepath.Join(directory, "transaction.json"))
	if err != nil {
		return nil, err
	}
	r, err := decode(data)
	if err != nil || intOf(r["version"]) != Version || r["id"] != id {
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
func (s *Store) List() []Record {
	paths, _ := filepath.Glob(filepath.Join(s.Base, "transactions", "*", "transaction.json"))
	var records []Record
	for _, path := range paths {
		r, err := s.Load(filepath.Base(filepath.Dir(path)))
		if err != nil {
			continue
		}
		updated, ok := r["updated"].(json.Number)
		f, ferr := updated.Float64()
		if !ok || ferr != nil || math.IsInf(f, 0) || math.IsNaN(f) {
			continue
		}
		good := true
		for _, key := range []string{"device", "package", "choices", "plan", "effects"} {
			_, isMap := r[key].(map[string]any)
			good = good && isMap
		}
		for _, key := range []string{"status", "stage"} {
			_, isText := r[key].(string)
			good = good && isText
		}
		_, isList := r["completed"].([]any)
		if !good || !isList {
			continue
		}
		if _, ok := r["package"].(map[string]any)["adapter"].(string); !ok {
			continue
		}
		if _, ok := r["choices"].(map[string]any)["method"].(string); !ok {
			continue
		}
		records = append(records, r)
	}
	sort.SliceStable(records, func(i, j int) bool {
		a, _ := records[i]["updated"].(json.Number).Float64()
		b, _ := records[j]["updated"].(json.Number).Float64()
		return a > b
	})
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
func (s *Store) Create(pkg map[string]any, device any, choices map[string]any, plan any) (Record, error) {
	r := Record{"version": Version, "id": newID(), "created": Now(), "status": "ready", "stage": "plan",
		"device": device, "package": pkg, "choices": choices, "plan": plan, "completed": []any{}, "effects": map[string]any{},
		"legacy": nil, "unsafe": false, "cancel_requested": false, "error": nil, "result": nil}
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
// reduced to their last four characters, the legacy path, the effects and the secrets removed.
func Public(r any) Record {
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
	delete(out, "legacy")
	delete(out, "effects")
	delete(out, "secrets")
	return out
}

// Context is one operation on a record: its stages, log and cancellation (state.Context).
type Context struct {
	Store   *Store
	Record  Record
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
	d, _ := c.Store.Directory(c.Record["id"].(string))
	return d
}

// Snapshot emits and returns the public record.
func (c *Context) Snapshot() Record {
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
	previousDetails, _ := c.Record["details"].(map[string]any)
	phaseChanged := stage != c.Record["stage"] || details["tool"] != previousDetails["tool"]
	previousStatus, _ := c.Record["status"].(string)
	resumed := (previousStatus == "ready" || previousStatus == "failed" || previousStatus == "cancelled") &&
		(status == "running" || status == "waiting_user" || status == "waiting_device")
	if phaseChanged && stage != "complete" || resumed {
		c.Record["stage_started_at"] = now
	} else if _, ok := c.Record["stage_started_at"]; !ok {
		if updated, ok := c.Record["updated"]; ok {
			c.Record["stage_started_at"] = updated
		} else {
			c.Record["stage_started_at"] = now
		}
	}
	if status == "completed" || status == "failed" || status == "cancelled" {
		c.Record["stage_finished_at"] = now
	} else {
		delete(c.Record, "stage_finished_at")
	}
	c.Record["stage"], c.Record["status"], c.Record["details"] = stage, status, details
	if err := c.Store.Save(c.Record); err != nil {
		return err
	}
	c.Snapshot()
	c.Log("STAGE "+stage+" / "+status, "debug", "state")
	return nil
}

// Boundary is a safe point: it stops a cancelled operation.
func (c *Context) Boundary() error {
	if requested, _ := c.Record["cancel_requested"].(bool); c.Cancel || requested {
		return fault.New(fault.Cancelled, "")
	}
	return nil
}

func (c *Context) secrets() []string {
	var out []string
	if device, ok := c.Record["device"].(map[string]any); ok {
		for _, key := range []string{"serial", "cid", "ssh_key"} {
			if s, ok := device[key].(string); ok {
				out = append(out, s)
			}
		}
	}
	if secrets, ok := c.Record["secrets"].(map[string]any); ok {
		for _, v := range secrets {
			if s, ok := v.(string); ok {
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
	event := map[string]any{"time": Now(), "level": level, "scope": scope, "stage": c.Record["stage"], "message": text}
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
	effects, _ := c.Record["effects"].(map[string]any)
	if effects == nil {
		effects = map[string]any{}
		c.Record["effects"] = effects
	}
	if entry, ok := effects[name].(map[string]any); ok && len(entry) > 0 {
		if entry["state"] == "done" {
			c.Log("SKIP verified effect: "+name, "debug", "effect")
			return entry["result"], nil
		}
		if !retrySafe {
			return nil, fault.New(fault.Recovery, "%s", "Interrupted write requires readback / 写入中断，必须复核: "+name)
		}
	}
	crash(name, "before")
	if err := c.Boundary(); err != nil {
		return nil, err
	}
	effects[name] = map[string]any{"state": "started", "time": Now()}
	c.Record["unsafe"] = !retrySafe
	if err := c.Store.Save(c.Record); err != nil {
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
	effects[name] = map[string]any{"state": "done", "time": Now(), "result": result}
	c.Record["unsafe"] = false
	completed, _ := c.Record["completed"].([]any)
	seen := false
	for _, n := range completed {
		seen = seen || n == name
	}
	if !seen {
		c.Record["completed"] = append(completed, name)
	}
	if err := c.Store.Save(c.Record); err != nil {
		return nil, err
	}
	c.Snapshot()
	c.Log("VERIFIED effect: "+name, "debug", "effect")
	crash(name, "done")
	return result, c.Boundary()
}
