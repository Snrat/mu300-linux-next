// Package gui is the graphical installer (G7): a native Gio window over the service layer in this process.
// The Model holds what the screens show and which actions they offer; it changes only on the UI goroutine,
// through the user's actions (Act) and through the results and engine events the queue delivers (Pump).
// It asks the same questions with the same confirmation words as the command line (cmd/fusion-install)
// and never decides device or plan questions itself: the engine does.
package gui

import (
	"encoding/json"
	"errors"
	"fmt"
	"sort"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/service"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// Screen is a page of the installer.
type Screen string

const (
	ScreenHome     Screen = "home"
	ScreenOptions  Screen = "options"
	ScreenPlan     Screen = "plan"
	ScreenProgress Screen = "progress"
	ScreenResume   Screen = "resume"
	ScreenRemote   Screen = "remote"
	ScreenRecords  Screen = "records"
)

// Banner is the message line under the header: Kind "error", "warning", "info" or "success". A message
// of the installer itself keeps its text's key, so it follows a change of language; an engine message is
// its Text.
type Banner struct {
	Kind string
	Text string
	Key  string
	Args []any
}

// In is the banner's text in LANG.
func (b *Banner) In(lang Lang) string {
	if b.Key != "" {
		return lang.T(b.Key, b.Args...)
	}
	return b.Text
}

// Transfer is the running transfer's progress.
type Transfer struct {
	Name         string
	Bytes, Total int64
	BytesPerSec  float64
}

// Config is what the command line gives the graphical installer.
type Config struct {
	AllowUnsigned bool
	Now           func() time.Time
}

// queue carries results and engine events to the UI goroutine; post never blocks.
type queue struct {
	mu    sync.Mutex
	items []func()
	wake  func()
}

func (q *queue) post(f func()) {
	q.mu.Lock()
	q.items = append(q.items, f)
	wake := q.wake
	q.mu.Unlock()
	if wake != nil {
		wake()
	}
}

func (q *queue) take() []func() {
	q.mu.Lock()
	defer q.mu.Unlock()
	items := q.items
	q.items = nil
	return items
}

func (q *queue) empty() bool {
	q.mu.Lock()
	defer q.mu.Unlock()
	return len(q.items) == 0
}

// Model is the installer's state.
type Model struct {
	B    Backend
	Lang Lang
	Cfg  Config

	q         queue
	inflight  atomic.Int32 // background work not yet applied
	waitingUI atomic.Int32 // background work blocked on the user's answer (a remote session's questions)

	Screen Screen
	Mode   string // the home page's choice: install, uninstall, update, rollback, other
	Method string // the engine's method on the options page
	Busy   int    // background tasks of the user's last actions
	Banner *Banner

	Info    BundleInfo
	Package *txn.Package // the package selected for the device of the last plan

	Devices       []adb.Device
	DevicesLoaded bool
	Serial        string // the selected device
	Address       string // the wireless ADB address

	// the options page
	Size, Format     string
	RepairBoot       bool
	SSID, Key, APN   string
	ExtPath          string
	AllowUnsignedExt bool
	Imported         []service.Imported
	Selected         map[string]bool

	// the plan and progress pages
	Device      *txn.Device
	Tx          *Snapshot
	Lines       []string
	Word        string
	Typed       string
	ModelPrompt *service.Confirmation
	ModelTyped  string
	// Question is a removal's migrate_third_party or erase_systems question (INSTALLER-MIGRATION 7.6),
	// answered with its typed word (QuestionWord)
	Question      *service.Confirmation
	QuestionTyped string
	pendingPlan   *service.PlanRequest

	Following       string
	FollowSerial    string
	Transfer        *Transfer
	Log             []string
	Stopped         bool
	Revealed        string // a generated hotspot password, shown once on the final page
	RebootRequested bool
	VerifyHost      string
	VerifyPassword  string
	DecisionTyped   string
	DecisionHidden  bool
	lastConnect     time.Time
	revisions       map[string]int64

	Records         []*Snapshot
	ReconnectSerial string
	ResumePassword  string

	Entries       []RecordEntry
	EntriesLoaded bool
	ImportPath    string
	Exporting     *RecordEntry
	ExportPath    string
	Deleting      *RecordEntry
	DeleteChecked bool

	Remote RemoteState

	CloseDialog string // "operation" or "remote" while the close question is shown
	Closing     bool   // the user chose to close at the next safe point
	ShouldClose bool   // the window may close now
	ExitCode    int

	// Clipboard is text the window copies to the clipboard (and clears).
	Clipboard string
}

// NewModel is the model over BACKEND in the system's language.
func NewModel(b Backend, lang Lang, cfg Config) *Model {
	if cfg.Now == nil {
		cfg.Now = time.Now
	}
	m := &Model{B: b, Lang: lang, Cfg: cfg, Screen: ScreenHome, Size: "4", Selected: map[string]bool{},
		revisions: map[string]int64{}, Address: "192.168.0.1"}
	m.Remote.Host = defaultRemoteHost
	return m
}

// SetWake has WAKE called whenever work is queued for the UI (the window's Invalidate).
func (m *Model) SetWake(wake func()) {
	m.q.mu.Lock()
	m.q.wake = wake
	m.q.mu.Unlock()
}

// Start subscribes to the engine's events and reads the package, the devices and the records.
func (m *Model) Start() {
	m.B.SetEvents(func(kind string, data any) { m.q.post(func() { m.event(kind, data) }) })
	m.do(func() func() {
		info := m.B.Bundle()
		return func() { m.Info = info }
	})
	m.loadRecords()
	m.refresh()
}

// Pump applies the queued results and events, then the time-driven checks; the window calls it every frame.
func (m *Model) Pump() {
	m.drain()
	m.tick()
}

func (m *Model) drain() {
	for {
		items := m.q.take()
		if len(items) == 0 {
			return
		}
		for _, f := range items {
			f()
		}
	}
}

// Post runs F on the UI goroutine (the window's file pickers answer through it).
func (m *Model) Post(f func()) { m.q.post(f) }

// Idle reports that no background work is waiting to be applied, except work that waits for the user.
func (m *Model) Idle() bool { return m.q.empty() && m.inflight.Load() == m.waitingUI.Load() }

func (m *Model) now() time.Time { return m.Cfg.Now() }

// do runs WORK in the background as a task of the user's action (Busy); the function it returns is applied
// on the UI goroutine.
func (m *Model) do(work func() func()) {
	m.Busy++
	m.background(func() (done func()) {
		// a task that panics still ends its Busy: background reported the panic, but Busy stayed raised, and
		// every action that waits for the installer to be idle was refused until it was restarted
		defer func() {
			if failure := recover(); failure != nil {
				message := fmt.Sprint(failure)
				done = func() {
					m.Busy--
					m.fail(errors.New("internal error / 内部错误: " + message))
				}
			}
		}()
		apply := work()
		return func() {
			m.Busy--
			if apply != nil {
				apply()
			}
		}
	})
}

// background runs WORK without marking the installer busy.
func (m *Model) background(work func() func()) {
	m.inflight.Add(1)
	go func() {
		var apply func()
		defer func() {
			if failure := recover(); failure != nil {
				message := fmt.Sprint(failure)
				apply = func() { m.fail(errors.New("internal error / 内部错误: " + message)) }
			}
			m.q.post(func() {
				m.inflight.Add(-1)
				if apply != nil {
					apply()
				}
			})
		}()
		apply = work()
	}()
}

func (m *Model) fail(err error) {
	if err != nil {
		m.Banner = &Banner{Kind: "error", Text: err.Error()}
	}
}

func (m *Model) Say(kind, key string, args ...any) {
	m.Banner = &Banner{Kind: kind, Text: m.Lang.T(key, args...), Key: key, Args: args}
}

// refusal is a refusal of the installer itself (the command line's driverError): nothing was written.
type refusal struct{ text string }

func (r *refusal) Error() string { return r.text }

func (m *Model) refuse(key string, args ...any) error { return &refusal{m.Lang.T(key, args...)} }

// operationActive reports an engine operation that runs: the window must not close now.
func (m *Model) OperationActive() bool { return !m.B.CanClose() }

// Act carries out ACTION if it is available (Can). The actions are the ids the window's buttons use; an
// id may carry an argument after a colon (select:SERIAL, continue:ID, ...).
func (m *Model) Act(action string) {
	if !m.Can(action) {
		return
	}
	name, arg, _ := strings.Cut(action, ":")
	switch name {
	case "dismiss":
		m.Banner = nil
	case "lang":
		m.Lang = m.Lang.Other()
	case "home":
		m.goHome()
	case "refresh":
		m.refresh()
	case "connect":
		m.connect(strings.TrimSpace(m.Address))
	case "disconnect":
		m.disconnect()
	case "select":
		m.Serial, m.Device, m.Package = arg, nil, nil
	case "purpose":
		m.choose(arg)
	case "nav":
		m.navigate(arg)
	case "method":
		m.Method = arg
	case "ext":
		m.toggleExtension(arg)
	case "ext-none":
		m.clearGroup(arg)
	case "import-ext":
		m.importExtensions()
	case "clear-ext":
		m.Imported, m.Selected = nil, map[string]bool{}
	case "plan":
		m.plan()
	case "model-accept":
		m.acceptModel()
	case "model-cancel":
		m.ModelPrompt, m.pendingPlan, m.ModelTyped = nil, nil, ""
		m.Say("info", "plan.declined")
	case "question-accept":
		m.acceptQuestion()
	case "card-keep", "card-erase":
		m.answerCard(name == "card-erase")
	case "question-cancel":
		m.Question, m.pendingPlan, m.QuestionTyped = nil, nil, ""
		m.Say("info", "plan.declined")
	case "back":
		m.back()
	case "start":
		m.start()
	case "pause":
		m.pause()
	case "retry":
		m.retry()
	case "reboot":
		m.reboot()
	case "verify":
		m.verify()
	case "decision-accept":
		m.acceptDecision()
	case "decision-later":
		m.DecisionHidden, m.DecisionTyped = true, ""
	case "decision-reopen":
		m.DecisionHidden, m.DecisionTyped = false, ""
	case "copy-diagnostics":
		m.diagnostics(m.Tx.ID)
	case "continue":
		m.continueRecord(arg)
	case "records-refresh":
		m.loadEntries()
	case "records-import":
		m.importRecord()
	case "export":
		m.Exporting, m.ExportPath = m.entry(arg), m.defaultExportPath(arg)
	case "export-confirm":
		m.export()
	case "export-cancel":
		m.Exporting = nil
	case "delete":
		m.Deleting, m.DeleteChecked = m.entry(arg), false
	case "delete-confirm":
		m.deleteRecord()
	case "delete-cancel":
		m.Deleting = nil
	case "diagnostics":
		m.diagnostics(arg)
	case "remote-connect":
		m.remoteConnect()
	case "remote-trust":
		m.remoteTrust()
	case "remote-reject":
		m.Remote.Phase = ""
		m.Say("info", "remote.rejected")
	case "remote-start":
		m.remoteAnswer(strings.TrimSpace(m.Remote.Typed), true)
	case "remote-cancel":
		m.remoteAnswer("no", false)
	case "remote-password":
		m.remoteAnswer(m.Remote.Password, false)
	case "remote-ext-add":
		m.Remote.Extensions = append(m.Remote.Extensions, strings.TrimSpace(m.Remote.ExtPath))
		m.Remote.ExtPath = ""
	case "remote-ext-clear":
		m.Remote.Extensions = nil
	case "close-safe":
		m.closeAtSafePoint()
	case "close-keep":
		m.CloseDialog = ""
	case "close-remote":
		m.CloseDialog, m.ShouldClose = "", true
	}
}

// QuestionWord is what the user types to answer the removal question: MIGRATE or ERASE.
func (m *Model) QuestionWord() string {
	if m.Question != nil && m.Question.Kind == "migrate_third_party" {
		return "MIGRATE"
	}
	return "ERASE"
}

// Dialog is the dialog shown over the page, "" for none.
func (m *Model) Dialog() string {
	switch {
	case m.CloseDialog != "":
		return "close-" + m.CloseDialog
	case m.ModelPrompt != nil:
		return "model"
	case m.Question != nil && m.Question.Kind == "migrate_third_party":
		return "migrate"
	case m.Question != nil && m.Question.Kind == "tf_card":
		return "card"
	case m.Question != nil:
		return "systems"
	case m.Screen == ScreenProgress && m.decisionShown():
		return "decision"
	case m.Deleting != nil:
		return "delete"
	case m.Exporting != nil:
		return "export"
	case m.Screen == ScreenRemote && m.Remote.Phase == "key":
		return "remote-key"
	case m.Screen == ScreenRemote && m.Remote.Phase == "confirm":
		return "remote-confirm"
	case m.Screen == ScreenRemote && m.Remote.Phase == "password":
		return "remote-password"
	}
	return ""
}

// Can reports whether ACTION is available now.
func (m *Model) Can(action string) bool {
	name, arg, _ := strings.Cut(action, ":")
	idle := m.Busy == 0
	dialog := m.Dialog()
	// a dialog takes the input: only its own actions, the language and dismissing the message
	switch name {
	case "lang", "dismiss":
		return name == "lang" || m.Banner != nil
	case "close-safe", "close-keep":
		return dialog == "close-operation" && (name == "close-keep" || idle)
	case "close-remote":
		return dialog == "close-remote"
	case "model-accept":
		return dialog == "model" && idle && strings.TrimSpace(m.ModelTyped) == "yes"
	case "model-cancel":
		return dialog == "model" && idle
	case "question-accept":
		return (dialog == "systems" || dialog == "migrate") && idle && strings.TrimSpace(m.QuestionTyped) == m.QuestionWord()
	case "question-cancel":
		return (dialog == "systems" || dialog == "migrate" || dialog == "card") && idle
	case "card-keep", "card-erase":
		return dialog == "card" && idle
	case "decision-accept":
		return dialog == "decision" && idle && m.DecisionTyped == "yes"
	case "decision-later":
		return dialog == "decision" && idle
	case "delete-confirm":
		return dialog == "delete" && idle && m.DeleteChecked
	case "delete-cancel":
		return dialog == "delete" && idle
	case "export-confirm":
		return dialog == "export" && idle && strings.TrimSpace(m.ExportPath) != ""
	case "export-cancel":
		return dialog == "export" && idle
	case "remote-trust", "remote-reject":
		return dialog == "remote-key"
	case "remote-start":
		return dialog == "remote-confirm" && strings.TrimSpace(m.Remote.Typed) == "yes"
	case "remote-cancel":
		return dialog == "remote-confirm"
	case "remote-password":
		return dialog == "remote-password" && m.Remote.Password != ""
	}
	if dialog != "" {
		return false
	}
	switch name {
	case "home":
		return idle && !m.OperationActive() && !m.Remote.running() && m.Screen != ScreenHome
	case "refresh":
		return idle && (m.Screen == ScreenHome || m.Screen == ScreenOptions || m.Screen == ScreenResume)
	case "connect":
		if !idle || strings.TrimSpace(m.Address) == "" {
			return false
		}
		switch m.Screen {
		case ScreenHome, ScreenOptions, ScreenResume:
			return !m.OperationActive()
		case ScreenProgress:
			return m.waitingForAndroid()
		}
		return false
	case "disconnect":
		return idle && m.Screen == ScreenHome && !m.OperationActive() && m.selectedWireless()
	case "select":
		return idle && (m.Screen == ScreenHome || m.Screen == ScreenOptions) && m.hasDevice(arg)
	case "purpose":
		return idle && m.Screen == ScreenHome && !m.OperationActive()
	case "nav":
		return m.canNavigate() && arg != m.Current()
	case "method":
		return idle && m.Screen == ScreenOptions && m.Mode == "other" && contains(OtherMethods, arg)
	case "ext", "ext-none":
		return idle && m.Screen == ScreenOptions && m.ExtensionsOffered()
	case "import-ext":
		return idle && m.Screen == ScreenOptions && m.ExtensionsOffered() && strings.TrimSpace(m.ExtPath) != "" &&
			m.chosenSerial() != ""
	case "clear-ext":
		return idle && m.Screen == ScreenOptions && len(m.Imported) > 0
	case "plan":
		return idle && m.Screen == ScreenOptions && m.optionsProblem() == ""
	case "back":
		return idle && (m.Screen == ScreenOptions || m.Screen == ScreenPlan)
	case "start":
		return idle && m.Screen == ScreenPlan && m.Tx != nil && strings.TrimSpace(m.Typed) == m.Word
	case "pause":
		return idle && m.Screen == ScreenProgress && m.OperationActive()
	case "retry":
		return idle && m.Screen == ScreenProgress && m.retryable()
	case "reboot":
		return idle && m.Screen == ScreenProgress && m.manualRestart() && !m.RebootRequested
	case "verify":
		return idle && m.Screen == ScreenProgress && m.waitingForOpenWrt() && strings.TrimSpace(m.VerifyHost) != ""
	case "decision-reopen":
		return idle && m.Screen == ScreenProgress && m.DecisionHidden && m.Offer() != nil
	case "copy-diagnostics":
		return idle && m.Screen == ScreenProgress && m.Tx != nil && m.Tx.Error != nil
	case "continue":
		return idle && (m.Screen == ScreenHome || m.Screen == ScreenResume) && !m.OperationActive() && m.record(arg) != nil
	case "records-refresh":
		return idle && m.Screen == ScreenRecords
	case "records-import":
		return idle && m.Screen == ScreenRecords && strings.TrimSpace(m.ImportPath) != ""
	case "export", "delete", "diagnostics":
		e := m.entry(arg)
		return idle && m.Screen == ScreenRecords && e != nil && (name == "diagnostics" || !e.Running)
	case "remote-connect":
		return idle && m.Screen == ScreenRemote && !m.Remote.running() && strings.TrimSpace(m.Remote.Host) != "" &&
			m.Remote.Password != ""
	case "remote-ext-add":
		return m.Screen == ScreenRemote && m.Remote.Mode == "update" && !m.Remote.running() &&
			strings.TrimSpace(m.Remote.ExtPath) != ""
	case "remote-ext-clear":
		return m.Screen == ScreenRemote && !m.Remote.running() && len(m.Remote.Extensions) > 0
	}
	return false
}

// Actions are the available actions of the current page and dialog (the tests' view of the buttons).
func (m *Model) Actions() []string {
	candidates := []string{"lang", "dismiss", "home", "refresh", "connect", "disconnect", "close-safe", "close-keep",
		"close-remote", "model-accept", "model-cancel", "decision-accept", "decision-later", "decision-reopen",
		"delete-confirm", "delete-cancel", "export-confirm", "export-cancel", "remote-trust", "remote-reject",
		"remote-start", "remote-cancel", "remote-password", "remote-connect", "remote-ext-add", "remote-ext-clear",
		"plan", "back", "start", "pause", "retry", "reboot", "verify", "copy-diagnostics", "import-ext", "clear-ext",
		"records-refresh", "records-import"}
	for _, p := range Purposes {
		candidates = append(candidates, "purpose:"+p)
	}
	for _, s := range Sections {
		candidates = append(candidates, "nav:"+s.ID)
	}
	for _, method := range OtherMethods {
		candidates = append(candidates, "method:"+method)
	}
	for _, d := range m.Devices {
		candidates = append(candidates, "select:"+d.Serial)
	}
	for _, r := range m.Records {
		candidates = append(candidates, "continue:"+r.ID)
	}
	for _, e := range m.Entries {
		candidates = append(candidates, "export:"+e.Record.ID, "delete:"+e.Record.ID, "diagnostics:"+e.Record.ID)
	}
	var out []string
	for _, a := range candidates {
		if m.Can(a) {
			out = append(out, a)
		}
	}
	return out
}

// Purposes are the home page's choices: the command line's main menu, then resume and the records.
var Purposes = []string{"install", "uninstall", "update", "rollback", "other", "resume", "records"}

// OtherMethods are the engine's methods of the "Other" page (the command line's "Other" menu but resume).
var OtherMethods = []string{"tf", "part", "reinstall", "boot"}

func contains(list []string, item string) bool {
	for _, v := range list {
		if v == item {
			return true
		}
	}
	return false
}

func (m *Model) goHome() {
	m.Screen, m.Tx, m.Lines, m.Typed, m.Transfer, m.Revealed = ScreenHome, nil, nil, "", nil, ""
	m.Following, m.Stopped, m.RebootRequested, m.DecisionHidden = "", false, false, false
	m.Remote.reset()
	m.loadRecords()
}

func (m *Model) choose(purpose string) {
	m.Mode, m.Tx, m.Lines, m.Typed, m.Device = purpose, nil, nil, "", nil
	switch purpose {
	case "install":
		m.Screen, m.Method = ScreenOptions, "part"
	case "uninstall":
		m.Screen, m.Method = ScreenOptions, "uninstall"
	case "other":
		m.Screen, m.Method = ScreenOptions, "tf"
	case "update", "rollback":
		m.Screen = ScreenRemote
		m.Remote.reset()
		m.Remote.Mode = purpose
	case "resume":
		m.Screen = ScreenResume
		m.loadRecords()
	case "records":
		m.Screen = ScreenRecords
		m.loadEntries()
	}
	if m.Screen == ScreenOptions {
		m.Size, m.Format, m.RepairBoot = "4", "", false
		if !m.DevicesLoaded {
			m.refresh()
		}
	}
}

func (m *Model) back() {
	switch m.Screen {
	case ScreenOptions:
		m.Screen = ScreenHome
	case ScreenPlan:
		m.Screen, m.Tx, m.Lines, m.Typed = ScreenOptions, nil, nil, ""
		switch m.Mode {
		case "":
			m.Screen = ScreenHome
		case "resume":
			m.Screen = ScreenResume
			m.loadRecords()
		}
	}
}

// devices

func (m *Model) hasDevice(serial string) bool {
	for _, d := range m.Devices {
		if d.Serial == serial {
			return true
		}
	}
	return false
}

func (m *Model) selectedWireless() bool {
	for _, d := range m.Devices {
		if d.Serial == m.Serial && d.Wireless {
			return true
		}
	}
	return false
}

// ready are the authorized devices.
func (m *Model) ready() []string {
	var out []string
	for _, d := range m.Devices {
		if d.State == "device" {
			out = append(out, d.Serial)
		}
	}
	return out
}

// chosenSerial is the device an operation would use: the selected one, or the only authorized one.
func (m *Model) chosenSerial() string {
	if m.Serial != "" {
		return m.Serial
	}
	if ready := m.ready(); len(ready) == 1 {
		return ready[0]
	}
	return ""
}

func (m *Model) listed(devices []adb.Device) {
	m.Devices, m.DevicesLoaded = devices, true
	if len(devices) == 1 {
		if devices[0].Serial != m.Serial {
			m.Device, m.Package = nil, nil
		}
		m.Serial = devices[0].Serial
	} else if !m.hasDevice(m.Serial) {
		m.Serial, m.Device, m.Package = "", nil, nil
	}
}

func (m *Model) refresh() {
	m.do(func() func() {
		devices, err := m.B.Devices()
		return func() {
			if err != nil {
				m.Devices, m.Serial = nil, ""
				m.fail(err)
				return
			}
			m.listed(devices)
			switch {
			case len(devices) == 0:
				m.Say("info", "devices.none")
			case len(devices) > 1:
				m.Say("info", "devices.multiple")
			default:
				m.Say("success", "devices.refreshed")
			}
		}
	})
}

func (m *Model) connect(address string) {
	m.do(func() func() {
		connected, err := m.B.ConnectADB(address)
		return func() {
			if err != nil {
				m.fail(err)
				return
			}
			m.Address = connected.Endpoint
			if m.Screen == ScreenProgress {
				m.Say("success", "wireless.connected")
				return
			}
			m.listed(connected.Devices)
			switch connected.State {
			case "unauthorized":
				m.Say("info", "wireless.authorize")
			case "offline":
				m.Say("info", "wireless.offline")
			default:
				m.Say("success", "wireless.connected")
			}
			if len(connected.Devices) > 1 {
				m.Say("info", "devices.multiple")
			}
		}
	})
}

func (m *Model) disconnect() {
	serial := m.Serial
	m.do(func() func() {
		connected, err := m.B.DisconnectADB(serial)
		return func() {
			if err != nil {
				m.fail(err)
				return
			}
			m.Devices, m.DevicesLoaded = connected.Devices, true
			if m.Serial == serial {
				m.Serial, m.Device, m.Package = "", nil, nil
			}
			m.Say("success", "wireless.disconnected")
		}
	})
}

// records

func (m *Model) loadRecords() {
	m.background(func() func() {
		records := m.B.Records()
		return func() { m.Records = records }
	})
}

func (m *Model) record(id string) *Snapshot {
	for _, r := range m.Records {
		if r.ID == id {
			return r
		}
	}
	return nil
}

// Unfinished are the records the home page lists: operations neither finished nor mere plans.
func (m *Model) Unfinished() []*Snapshot {
	var out []*Snapshot
	for _, r := range m.Records {
		if r.Unfinished() {
			out = append(out, r)
		}
	}
	return out
}

// Resumable are the records the resume page lists.
func (m *Model) Resumable() []*Snapshot {
	var out []*Snapshot
	for _, r := range m.Records {
		if r.Resumable() {
			out = append(out, r)
		}
	}
	return out
}

// events

func number(v any) float64 {
	switch n := v.(type) {
	case int:
		return float64(n)
	case int64:
		return float64(n)
	case float64:
		return n
	case json.Number:
		f, _ := n.Float64()
		return f
	}
	return 0
}

// event applies one engine event.
func (m *Model) event(kind string, data any) {
	fields, _ := data.(map[string]any)
	switch kind {
	case "transaction":
		s, err := DecodeSnapshot(data)
		if err == nil {
			m.transaction(s)
		}
	case "transfer":
		if fields == nil {
			return
		}
		name, _ := fields["name"].(string)
		m.Transfer = &Transfer{Name: name, Bytes: int64(number(fields["bytes"])), Total: int64(number(fields["total"])),
			BytesPerSec: number(fields["bytes_per_second"])}
	case "log":
		if fields == nil || fields["level"] == "debug" {
			// the debug lines stay in the record's debug.ndjson
			return
		}
		level, _ := fields["level"].(string)
		message, _ := fields["message"].(string)
		m.log(fmt.Sprintf("[%s] %s", strings.ToUpper(level), message))
	case "notice":
		if fields == nil {
			return
		}
		code, _ := fields["code"].(string)
		key := "notice." + code
		if text := m.Lang.T(key); text != key {
			kind := "info"
			switch code {
			case "usb_prepare_failed":
				kind = "error"
			case "usb_ready":
				kind = "success"
			}
			m.Banner = &Banner{Kind: kind, Text: text, Key: key}
			m.log(text)
		}
	}
}

func (m *Model) log(line string) {
	m.Log = append(m.Log, m.now().Format("15:04:05")+"  "+TerminalText(line))
	if len(m.Log) > 500 {
		m.Log = m.Log[len(m.Log)-500:]
	}
}

// transaction applies a record's snapshot: the record lists, and the page that follows it.
func (m *Model) transaction(s *Snapshot) {
	if previous, seen := m.revisions[s.ID]; seen && s.Revision < previous {
		// an older answer must not replace a newer checkpoint
		return
	}
	m.revisions[s.ID] = s.Revision
	replaced := false
	for i, r := range m.Records {
		if r.ID == s.ID {
			m.Records[i], replaced = s, true
		}
	}
	if !replaced {
		m.Records = append([]*Snapshot{s}, m.Records...)
		sort.SliceStable(m.Records, func(i, j int) bool { return m.Records[i].Updated > m.Records[j].Updated })
	}
	if s.ID != m.Following {
		return
	}
	previous := m.Tx
	if previous == nil || previous.Stage != s.Stage || previous.Status != s.Status {
		m.Transfer = nil
		m.log(fmt.Sprintf("%s (%s)", m.stageLabel(s.Stage, s.Choices.Method), m.statusLabel(s.Status)))
	}
	if s.Stage == "openwrt_boot" && (previous == nil || previous.Stage != "openwrt_boot") {
		m.VerifyHost = s.Details.Host
		if m.VerifyHost == "" {
			m.VerifyHost = defaultRemoteHost
		}
	}
	if s.Details.RebootManually == nil || !*s.Details.RebootManually || s.Details.VerificationError != "" || s.Terminal() {
		m.RebootRequested = false
	}
	if s.Status == "completed" && s.Result != nil && s.Result.Hotspot != nil && s.Result.Hotspot.Password != "" {
		m.Revealed = s.Result.Hotspot.Password
	}
	m.Tx = s
	if s.Terminal() {
		m.Stopped = false
		switch s.Status {
		case "completed":
			m.Say("success", m.doneKey(s.Choices.Method))
		case "cancelled":
			m.Say("info", "progress.cancelled")
		case "failed":
			text := m.Lang.T("status.failed")
			if s.Error != nil && s.Error.Message != "" {
				text = s.Error.Message
			}
			m.Banner = &Banner{Kind: "error", Text: text}
		}
	}
}

// tick is the time-driven part: the engine's worker ending without a final state, the close at a safe
// point, and reconnecting wireless ADB while the device restarts (every 20 s, as the command line does).
func (m *Model) tick() {
	if m.Following != "" && m.Tx != nil && !m.Tx.Terminal() && !m.Stopped && m.B.CanClose() {
		m.drain() // the worker's last events were posted before it ended
		if m.Tx != nil && !m.Tx.Terminal() {
			m.Stopped = true
			if m.Offer() != nil {
				m.DecisionHidden, m.DecisionTyped = false, ""
			}
		}
	}
	if m.Closing && m.B.CanClose() {
		m.ShouldClose = true
	}
	if m.Following != "" && m.Tx != nil && m.Tx.Status == "waiting_device" && strings.Contains(m.FollowSerial, ":") &&
		m.now().Sub(m.lastConnect) > reconnectEvery && m.OperationActive() {
		m.lastConnect = m.now()
		serial := m.FollowSerial
		m.background(func() func() {
			m.B.ConnectADB(serial)
			return nil
		})
	}
}

const reconnectEvery = 20 * time.Second

// RequestClose answers the window's close request: true when it may close now. During an operation it
// asks first (the window then closes at the engine's next safe point).
func (m *Model) RequestClose() bool {
	if m.ShouldClose {
		return true
	}
	if m.Closing {
		return false
	}
	if m.OperationActive() {
		m.CloseDialog = "operation"
		return false
	}
	if m.Remote.running() && m.Remote.Confirmed {
		m.CloseDialog = "remote"
		return false
	}
	return true
}

func (m *Model) closeAtSafePoint() {
	m.CloseDialog, m.Closing, m.ExitCode = "", true, 3
	m.do(func() func() {
		_, _, err := m.B.Cancel()
		return func() { m.fail(err) }
	})
}
