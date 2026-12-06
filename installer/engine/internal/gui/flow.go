package gui

import (
	"fmt"
	"math"
	"strconv"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/extension"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/service"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// The options page and the plan: the command line's driver (prepare, chooseDevice, plan, operate, other,
// chooseExtensions, settings) with the window's inputs for its questions.

// extensionsOffered reports a method that places extension packages in the image (D29).
func (m *Model) ExtensionsOffered() bool {
	return m.Method == "part" || m.Method == "tf" || m.Method == "reinstall"
}

// settingsOffered reports the "Other" page's installations, which ask the device settings (D28).
func (m *Model) SettingsOffered() bool {
	return m.Mode == "other" && m.ExtensionsOffered()
}

// sizeOffered reports a method that asks the partition's size.
func (m *Model) SizeOffered() bool { return m.Method == "part" }

// formatOffered reports the "Other" page's internal partition, where formatting Android is a typed choice.
func (m *Model) FormatOffered() bool { return m.Mode == "other" && m.Method == "part" }

// parseSize is the size answer: a positive number of GiB.
func parseSize(text string) (float64, bool) {
	text = strings.TrimSpace(text)
	if text == "" {
		text = "4"
	}
	size, err := strconv.ParseFloat(text, 64)
	return size, err == nil && !math.IsNaN(size) && !math.IsInf(size, 0) && size > 0
}

// optionsProblem is why the options page cannot plan yet ("" when it can), as the command line would
// refuse the answer.
func (m *Model) optionsProblem() string {
	if m.chosenSerial() == "" {
		return m.Lang.T("options.device.none")
	}
	if m.SizeOffered() {
		if _, ok := parseSize(m.Size); !ok {
			return m.Lang.T("options.size.invalid")
		}
	}
	if m.FormatOffered() {
		if answer := strings.TrimSpace(m.Format); answer != "" && answer != "no" && answer != "ERASE" {
			return m.Lang.T("options.format.invalid")
		}
	}
	if m.SettingsOffered() {
		if ssid := strings.TrimSpace(m.SSID); ssid != "" {
			if !service.ValidSSID(ssid) {
				return m.Lang.T("settings.ssid.rule")
			}
			if m.Key == "" {
				return m.Lang.T("settings.key.missing")
			}
			if !service.ValidHotspotKey(m.Key) {
				return m.Lang.T("settings.key.rule")
			}
		}
		if apn := strings.TrimSpace(m.APN); apn != "" && !service.ValidAPN(apn) {
			return m.Lang.T("settings.apn.rule")
		}
	}
	return ""
}

// OptionsProblem is optionsProblem for the window.
func (m *Model) OptionsProblem() string { return m.optionsProblem() }

// extension selection: at most one of each mutually exclusive group

func (m *Model) imported(id string) *service.Imported {
	for i := range m.Imported {
		if m.Imported[i].Ext.ID == id {
			return &m.Imported[i]
		}
	}
	return nil
}

func (m *Model) toggleExtension(id string) {
	item := m.imported(id)
	if item == nil {
		return
	}
	if m.Selected[id] {
		delete(m.Selected, id)
		return
	}
	if group := item.Ext.Group; group != "" {
		m.clearGroup(group)
	}
	m.Selected[id] = true
}

func (m *Model) clearGroup(group string) {
	for _, i := range m.Imported {
		if i.Ext.Group == group {
			delete(m.Selected, i.Ext.ID)
		}
	}
}

// ExtensionGroups are the imported packages by mutually exclusive group ("" for the ungrouped), in import
// order.
func (m *Model) ExtensionGroups() (groups []string, members map[string][]service.Imported) {
	members = map[string][]service.Imported{}
	for _, i := range m.Imported {
		if _, seen := members[i.Ext.Group]; !seen {
			groups = append(groups, i.Ext.Group)
		}
		members[i.Ext.Group] = append(members[i.Ext.Group], i)
	}
	return groups, members
}

// importExtensions imports the file at ExtPath with the ones imported before, for the package selected for
// the device (the engine checks each against the package's OpenWrt payload and its signer). A bundle gives
// every package of it that fits (D66).
func (m *Model) importExtensions() {
	serial, allow, allowExt := m.chosenSerial(), m.Cfg.AllowUnsigned, m.AllowUnsignedExt
	var paths []string
	for _, i := range m.Imported {
		if !contains(paths, i.File) {
			paths = append(paths, i.File)
		}
	}
	paths = append(paths, strings.TrimSpace(m.ExtPath))
	m.do(func() func() {
		selected, err := m.B.SelectPackage(serial, allow)
		var imported []service.Imported
		if err == nil {
			imported, err = m.B.ImportExtensions(paths, allowExt)
		}
		return func() {
			if err != nil {
				m.fail(err)
				return
			}
			m.Package, m.Imported, m.ExtPath = selected, imported, ""
			kept := map[string]bool{}
			for id := range m.Selected {
				if m.imported(id) != nil {
					kept[id] = true
				}
			}
			m.Selected = kept
			m.Say("success", "ext.imported", len(imported))
		}
	})
}

// choices are the plan's choices from the options page.
func (m *Model) choices() (txn.Choices, *string, error) {
	choices := txn.Choices{Method: m.Method}
	var key *string
	if m.SizeOffered() {
		size, _ := parseSize(m.Size)
		choices.SizeGiB = txn.SizeChoice(size)
	}
	if m.Method == "boot" {
		choices.RepairBoot = m.RepairBoot
	}
	if m.FormatOffered() && strings.TrimSpace(m.Format) == "ERASE" {
		choices.Wipe = true
	}
	if m.ExtensionsOffered() {
		// a package file is listed itself; a package of a bundle by the bundle and its id (D66)
		var selected []*extension.Extension
		for _, i := range m.Imported {
			if m.Selected[i.Ext.ID] {
				selected = append(selected, i.Ext)
				if !contains(choices.Extensions, i.File) {
					choices.Extensions = append(choices.Extensions, i.File)
				}
				if i.Member != "" {
					choices.ExtensionIDs = append(choices.ExtensionIDs, i.Ext.ID)
				}
			}
		}
		if err := extension.CheckGroups(selected); err != nil {
			return choices, nil, err
		}
		if len(selected) > 0 {
			choices.AllowUnsignedExtensions = m.AllowUnsignedExt
		}
	}
	if m.SettingsOffered() {
		if ssid := strings.TrimSpace(m.SSID); ssid != "" {
			k := m.Key
			choices.HotspotSSID, key = ssid, &k
		}
		choices.APN = strings.TrimSpace(m.APN)
	}
	return choices, key, nil
}

// plan is the command line's prepare and plan: no unfinished operation, the device, the package for it,
// the probe (Android must be ready), then the engine's plan.
func (m *Model) plan() {
	choices, key, err := m.choices()
	if err != nil {
		m.fail(err)
		return
	}
	var pending []string
	for _, r := range m.Records {
		if r.Unfinished() {
			pending = append(pending, fmt.Sprintf("%s (%s, %s/%s)", r.Short(), r.Choices.Method, r.Status, r.Stage))
		}
	}
	if len(pending) > 0 {
		m.fail(m.refuse("refuse.unfinished", strings.Join(pending, ", ")))
		return
	}
	selected, ready, allow, method := m.Serial, m.ready(), m.Cfg.AllowUnsigned, m.Method
	m.Banner = nil
	m.do(func() func() {
		serial, refusal, args := chooseDevice(selected, ready)
		if refusal != "" {
			return func() { m.fail(m.refuse(refusal, args...)) }
		}
		chosen, err := m.B.SelectPackage(serial, allow)
		if err != nil {
			return func() { m.fail(err) }
		}
		device, err := m.B.Probe(serial, method)
		if err != nil {
			return func() { m.Package = chosen; m.fail(err) }
		}
		if device.Readiness != "ready" {
			return func() { m.Package, m.Device = chosen, device; m.fail(m.refuse("refuse.ready", device.Readiness)) }
		}
		req := service.PlanRequest{Serial: serial, Choices: choices, HotspotKey: key}
		planned, err := m.B.Plan(req)
		return func() {
			m.Package, m.Device, m.FollowSerial = chosen, device, serial
			m.planned(req, planned, err)
		}
	})
}

// chooseDevice is the command line's chooseDevice over the listed devices: the selected one must be
// authorized; without a selection, the only authorized one. A refusal is its text's key and arguments.
func chooseDevice(selected string, ready []string) (string, string, []any) {
	if selected != "" {
		if !contains(ready, selected) {
			return "", "refuse.device", []any{"••••" + selected[max(0, len(selected)-4):]}
		}
		return selected, "", nil
	}
	if len(ready) == 1 {
		return ready[0], "", nil
	}
	return "", "refuse.one", nil
}

// planned takes the engine's answer to a plan request.
func (m *Model) planned(req service.PlanRequest, planned *service.Planned, err error) {
	if err != nil {
		m.fail(err)
		return
	}
	if confirm := planned.Confirm; confirm != nil {
		if confirm.Kind == "model_mismatch" && !req.ModelConfirmed {
			// a model that differs from the package's is an explicit decision bound to this device (D18)
			m.ModelPrompt, m.ModelTyped, m.pendingPlan = confirm, "", &req
			return
		}
		if m.Mode == "uninstall" && (confirm.Kind == "migrate_third_party" && req.MigrateToken == "" ||
			confirm.Kind == "erase_systems" && req.SystemsToken == "" ||
			confirm.Kind == "tf_card" && req.Choices.EraseCard == nil) {
			// a third-party installation is removed only with a typed MIGRATE, systems other than OpenWrt
			// only with ERASE (INSTALLER-MIGRATION 7.6); a question asked again after its answer is refused
			m.Question, m.QuestionTyped, m.pendingPlan = confirm, "", &req
			return
		}
		if m.Mode == "install" || m.Mode == "uninstall" {
			if confirm.Kind == "format_android" {
				m.fail(m.refuse("refuse.format", confirm.Reason))
				return
			}
		}
		m.fail(m.refuse("refuse.confirm", confirm.Kind, confirm.Reason))
		return
	}
	s, err := DecodeSnapshot(txn.Public(planned.Record))
	if err != nil {
		m.fail(err)
		return
	}
	steps := s.Plan
	switch m.Mode {
	case "install", "uninstall":
		if steps == nil || steps.Wipe || steps.Method != m.Method {
			m.fail(m.refuse("refuse.wipe"))
			return
		}
	default:
		if steps == nil || steps.Method != m.Method {
			m.fail(m.refuse("refuse.method"))
			return
		}
	}
	m.review(s)
}

// review shows the plan of record S for its typed confirmation.
func (m *Model) review(s *Snapshot) {
	m.revisions[s.ID] = s.Revision
	m.Tx, m.Typed, m.Screen = s, "", ScreenPlan
	m.Lines, m.Word = m.summary(s)
}

func (m *Model) acceptModel() {
	req := *m.pendingPlan
	req.ModelConfirmed, req.ModelToken = true, m.ModelPrompt.Token
	m.ModelPrompt, m.pendingPlan, m.ModelTyped = nil, nil, ""
	m.do(func() func() {
		planned, err := m.B.Plan(req)
		return func() { m.planned(req, planned, err) }
	})
}

// answerCard sends the plan request again with the choice for a root on the TF card: kept as it is, or
// erased (then confirmed with ERASE on the plan, D3).
func (m *Model) answerCard(erase bool) {
	req := *m.pendingPlan
	req.Choices.EraseCard = &erase
	m.Question, m.pendingPlan, m.QuestionTyped = nil, nil, ""
	m.do(func() func() {
		planned, err := m.B.Plan(req)
		return func() { m.planned(req, planned, err) }
	})
}

// acceptQuestion sends the plan request again with the removal question's token.
func (m *Model) acceptQuestion() {
	req := *m.pendingPlan
	if m.Question.Kind == "migrate_third_party" {
		req.MigrateToken = m.Question.Token
	} else {
		req.SystemsToken = m.Question.Token
	}
	m.Question, m.pendingPlan, m.QuestionTyped = nil, nil, ""
	m.do(func() func() {
		planned, err := m.B.Plan(req)
		return func() { m.planned(req, planned, err) }
	})
}

// start runs the reviewed plan (the user typed its confirmation word) and follows it.
func (m *Model) start() {
	s := m.Tx
	m.do(func() func() {
		err := m.B.Run(service.RunRequest{ID: s.ID, Start: true, Confirmed: true})
		return func() {
			if err != nil {
				m.fail(err)
				return
			}
			m.follow(s)
		}
	})
}

// follow shows record S on the progress page until its operation ends.
func (m *Model) follow(s *Snapshot) {
	m.Screen, m.Following, m.Tx, m.Stopped, m.Transfer = ScreenProgress, s.ID, s, false, nil
	m.Revealed, m.RebootRequested, m.DecisionHidden, m.DecisionTyped = "", false, false, ""
	m.lastConnect = m.now()
	m.Banner = nil
}

func (m *Model) pause() {
	m.do(func() func() {
		requested, _, err := m.B.Cancel()
		return func() {
			switch {
			case err != nil:
				m.fail(err)
			case requested:
				m.Say("info", "progress.pause.requested")
			default:
				m.Say("info", "progress.pause.nothing")
			}
		}
	})
}

// retryable reports a followed operation that may be continued from the progress page.
func (m *Model) retryable() bool {
	if m.Tx == nil || m.OperationActive() || m.Offer() != nil {
		return false
	}
	switch {
	case m.Tx.Status == "failed":
		return m.Tx.Retryable()
	case m.Tx.Status == "cancelled":
		return true
	}
	return m.Stopped && m.Tx.Resumable()
}

func (m *Model) retry() {
	s, serial, password := m.Tx, m.ReconnectSerial, m.ResumePassword
	m.do(func() func() {
		err := m.B.Run(service.RunRequest{ID: s.ID, Path: s.Package.Path, Serial: serial, Password: password})
		return func() {
			if err != nil {
				m.fail(err)
				return
			}
			m.follow(s)
			m.FollowSerial = serial
		}
	})
}

// continueRecord is the command line's resume of record ID: an erase-data offer first needs its answer;
// a completed operation or a plan never confirmed has nothing to continue; a failure that cannot be
// retried is refused.
func (m *Model) continueRecord(id string) {
	r := m.record(id)
	m.Mode = "resume"
	if kind, _ := r.PendingOffer(); kind != "" {
		m.follow(r)
		m.Stopped = true
		return
	}
	if !r.Resumable() {
		m.fail(m.refuse("refuse.complete", m.statusLabel(r.Status)))
		return
	}
	if r.Status == "failed" && !r.Retryable() {
		message := ""
		if r.Error != nil {
			message = r.Error.Message
		}
		m.fail(m.refuse("refuse.retry", message))
		return
	}
	serial, password := m.ReconnectSerial, m.ResumePassword
	m.do(func() func() {
		err := m.B.Run(service.RunRequest{ID: r.ID, Path: r.Package.Path, Serial: serial, Password: password})
		return func() {
			if err != nil {
				m.fail(err)
				return
			}
			m.follow(r)
			m.FollowSerial = serial
			m.log(m.Lang.T("resume.line", r.Short(), m.methodLabel(r.Choices.Method), m.statusLabel(r.Status),
				m.stageLabel(r.Stage, r.Choices.Method)))
		}
	})
}

// progress page states

// waitingForOpenWrt: the operation waits for OpenWrt to start and be verified.
func (m *Model) waitingForOpenWrt() bool {
	return m.Tx != nil && m.Tx.Stage == "openwrt_boot" && m.Tx.Waiting() && !m.Tx.Unsafe && m.OperationActive()
}

// manualRestart: the installation is written and the user restarts the device (or asks the engine to).
func (m *Model) manualRestart() bool {
	if !m.waitingForOpenWrt() || m.Tx.CancelRequested {
		return false
	}
	r := m.Tx.Details.RebootManually
	method := m.Tx.Choices.Method
	return r != nil && *r && (method == "tf" || method == "part" || method == "reinstall" || method == "boot")
}

// waitingForAndroid: the operation waits for Android, where wireless ADB may be reconnected.
func (m *Model) waitingForAndroid() bool {
	if m.Tx == nil || !m.Tx.Waiting() || m.Tx.Unsafe || !m.OperationActive() {
		return false
	}
	switch m.Tx.Stage {
	case "expand_offline", "uninstall_offline", "android_boot", "android_setup", "usb_debugging",
		"debug_authorization", "magisk", "root_permission":
		return true
	}
	return false
}

// WaitingForOpenWrt, ManualRestart and WaitingForAndroid are the progress page's states for the window.
func (m *Model) WaitingForOpenWrt() bool { return m.waitingForOpenWrt() }
func (m *Model) ManualRestart() bool     { return m.manualRestart() }
func (m *Model) WaitingForAndroid() bool { return m.waitingForAndroid() }

func (m *Model) reboot() {
	id := m.Tx.ID
	m.RebootRequested = true
	m.do(func() func() {
		err := m.B.RebootDevice(id)
		return func() {
			if err != nil {
				m.RebootRequested = false
				m.fail(err)
				return
			}
			m.Say("info", "progress.reboot.queued")
		}
	})
}

func (m *Model) verify() {
	id, host, password := m.Tx.ID, strings.TrimSpace(m.VerifyHost), m.VerifyPassword
	m.do(func() func() {
		err := m.B.VerifyOpenWrt(id, host, password)
		return func() {
			if err != nil {
				m.fail(err)
				return
			}
			m.Say("info", "progress.verify.requested")
		}
	})
}

// pendingOffer is the followed record's erase-data offer that waits for the user.
func (m *Model) Offer() *Offer {
	if m.Tx == nil {
		return nil
	}
	_, offer := m.Tx.PendingOffer()
	return offer
}

// decisionShown: the offer's dialog is open (the worker ended waiting for it).
func (m *Model) decisionShown() bool {
	return m.Offer() != nil && !m.DecisionHidden && !m.OperationActive()
}

// DecisionKind is "online_fallback" or "expand_reset" while an offer waits.
func (m *Model) DecisionKind() string {
	if m.Tx == nil {
		return ""
	}
	kind, _ := m.Tx.PendingOffer()
	return kind
}

// acceptDecision answers the offer with yes: the engine prepares the erase-data plan, which is reviewed
// and confirmed (ERASE) like any other.
func (m *Model) acceptDecision() {
	kind, offer := m.Tx.PendingOffer()
	id := m.Tx.ID
	m.do(func() func() {
		var s *Snapshot
		var err error
		if kind == "online_fallback" {
			s, err = m.B.OnlineFallback(id, offer.Nonce)
		} else {
			s, err = m.B.ExpandReset(id, offer.Nonce)
		}
		return func() {
			if err != nil {
				m.fail(err)
				return
			}
			m.DecisionTyped, m.Following, m.Stopped = "", "", false
			m.transaction(s)
			m.review(s)
		}
	})
}

func (m *Model) diagnostics(id string) {
	m.do(func() func() {
		text, err := m.B.Diagnostics(id)
		return func() {
			if err != nil {
				m.fail(err)
				return
			}
			m.Clipboard = text
			m.Say("success", "copied")
		}
	})
}
