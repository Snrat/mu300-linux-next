package gui

import (
	"fmt"
	"strings"
	"time"
)

// The texts the pages derive from the state: the plan's summary and confirmation word (the command line's
// summary and otherSummary), and the labels of methods, stages and statuses.

func (m *Model) GiB(bytes int64) string { return m.Lang.T("gib", float64(bytes)/(1<<30)) }

// summary is the plan's lines and its confirmation word: ERASE when Android's data or a TF card is erased
// (D3), yes otherwise.
func (m *Model) summary(s *Snapshot) ([]string, string) {
	l := m.Lang
	plan := s.Plan
	if plan == nil {
		return nil, "yes"
	}
	var before int64
	if m.Device != nil {
		before = m.Device.UserdataBytes
	}
	var lines []string
	word := "yes"
	method := s.Choices.Method
	switch method {
	case "uninstall":
		previous := before
		if plan.PreviousAndroidBytes != nil {
			previous = *plan.PreviousAndroidBytes
		}
		remove := l.T("plan.uninstall.remove", plan.Target, m.GiB(plan.OpenWrtBytes))
		if plan.RootLayout != "" && plan.RootOffsetBytes != nil {
			// an earlier installer's root after userdata, outside any partition: TARGET is the whole disk
			remove = l.T("plan.uninstall.region", plan.Target, m.GiB(*plan.RootOffsetBytes), m.GiB(plan.OpenWrtBytes))
		}
		lines = []string{remove, l.T("plan.uninstall.keep", m.GiB(previous), m.GiB(plan.AndroidBytes)), l.T("plan.restarts")}
		// a root on the TF card or in the userdata image: removed from Android, nothing restarts (G9c-3)
		switch {
		case plan.Container == "image":
			lines = []string{l.T("plan.outside.image", plan.Target, m.GiB(plan.OpenWrtBytes))}
		case plan.Container == "tf" && plan.EraseCard:
			lines, word = []string{l.T("plan.outside.erase", plan.Target, m.GiB(plan.OpenWrtBytes))}, "ERASE"
		case plan.Container == "tf":
			lines = []string{l.T("plan.outside.keep", plan.Target)}
		}
		if plan.Container != "" {
			lines = append(lines, l.T("plan.outside.boot"), l.T("plan.outside.android"))
		}
		// what earlier installers left on Android, cleared once Android is verified (G9c-1)
		for _, left := range plan.Leftovers {
			key := "plan.leftover.file"
			if left.Kind == "module" {
				key = "plan.leftover.module"
			}
			lines = append(lines, l.T(key, left.Path))
		}
		if plan.Wipe {
			lines[1] = l.T("plan.wipe", m.GiB(plan.AndroidBytes))
			word = "ERASE"
		}
	case "expand":
		previous := before
		if plan.PreviousAndroidBytes != nil {
			previous = *plan.PreviousAndroidBytes
		}
		lines = []string{l.T("plan.expand", m.GiB(previous), m.GiB(plan.AndroidBytes))}
		if plan.Wipe {
			lines, word = append(lines, l.T("plan.expand.wipe")), "ERASE"
		} else {
			lines = append(lines, l.T("plan.expand.keep"))
		}
		lines = append(lines, l.T("plan.restarts"))
	case "tf":
		lines, word = []string{l.T("plan.tf.erase", plan.Target), l.T("plan.tf.boot")}, "ERASE"
	case "reinstall":
		lines = []string{l.T("plan.reinstall.erase", plan.Target), l.T("plan.reinstall.keep")}
	case "boot":
		lines = []string{l.T("plan.boot.once"), l.T("plan.boot.default")}
		if bc := plan.BootCheck; bc != nil && bc.Required {
			lines = append(lines, l.T("plan.boot.repair", bc.Reason))
		}
	default:
		lines = []string{l.T("plan.install.new", m.GiB(plan.OpenWrtBytes))}
		switch {
		case plan.Wipe:
			lines = append(lines, l.T("plan.wipe", m.GiB(plan.AndroidBytes)), l.T("plan.restarts"))
			word = "ERASE"
		case plan.GapStart != nil:
			lines = append(lines, l.T("plan.gap"), l.T("plan.gap.overwrite"))
		case plan.ShrinkStrategy == "online-f2fs":
			lines = append(lines, l.T("plan.install.online", m.GiB(before), m.GiB(plan.AndroidBytes)),
				l.T("plan.install.restart"))
		default:
			kept := before
			if kept == 0 {
				kept = plan.AndroidBytes
			}
			lines = append(lines, l.T("plan.install.keep", m.GiB(kept)), l.T("plan.install.restart"))
		}
	}
	for _, e := range s.Extensions {
		lines = append(lines, l.T("plan.extension", e.ID, e.Version))
	}
	if plan.OnlineUnavailable != "" {
		lines = append(lines, l.T("plan.online", plan.OnlineUnavailable))
	}
	return lines, word
}

func (m *Model) methodLabel(method string) string {
	key := "method." + method
	if text := m.Lang.T(key); text != key {
		return text
	}
	return method
}

// stageLabel is a stage's title (a removal names some stages its own way).
func (m *Model) stageLabel(stage, method string) string {
	if method == "uninstall" {
		switch stage {
		case "prepare", "plan", "root_ready":
			return m.Lang.T("stage.uninstall." + stage)
		case "complete":
			return m.Lang.T("done.uninstall")
		}
	}
	key := "stage." + stage
	if text := m.Lang.T(key); text != key {
		return text
	}
	return stage
}

func (m *Model) statusLabel(status string) string {
	key := "status." + status
	if text := m.Lang.T(key); text != key {
		return text
	}
	return status
}

// StageLabel and StatusLabel are the labels for the window.
func (m *Model) StageLabel(stage, method string) string { return m.stageLabel(stage, method) }
func (m *Model) StatusLabel(status string) string       { return m.statusLabel(status) }
func (m *Model) MethodLabel(method string) string       { return m.methodLabel(method) }

func (m *Model) doneKey(method string) string {
	switch method {
	case "uninstall", "boot", "expand":
		return "done." + method
	}
	return "done.install"
}

// Title is the page's heading.
func (m *Model) Title() string {
	l := m.Lang
	switch m.Screen {
	case ScreenOptions:
		return l.T("purpose." + m.Mode)
	case ScreenPlan:
		if m.Tx != nil && m.Tx.Choices.Method == "uninstall" {
			return l.T("plan.review.uninstall")
		}
		return l.T("plan.review")
	case ScreenProgress:
		if m.Tx == nil {
			return ""
		}
		if m.Tx.Status == "completed" {
			return l.T(m.doneKey(m.Tx.Choices.Method))
		}
		return m.stageLabel(m.Tx.Stage, m.Tx.Choices.Method)
	case ScreenResume:
		return l.T("resume.title")
	case ScreenRemote:
		return l.T("remote." + m.Remote.Mode + ".title")
	case ScreenRecords:
		return l.T("records.title")
	}
	return l.T("home.title")
}

// Phase is the stage's place among the five steps (0-4): the React interface's stateGroup.
func Phase(stage string) int {
	switch stage {
	case "plan", "package", "device", "environment":
		return 0
	case "online_shrink", "online_fallback", "backup", "boot_repair_backup", "expand_prepare", "prepare",
		"uninstall_prepare", "uninstall_check", "firmware_extract", "firmware_convert":
		return 1
	case "expand_offline", "expand_android_prepare", "uninstall_offline", "android_boot", "android_setup",
		"usb_debugging", "debug_authorization", "magisk", "root_permission", "root_ready", "recheck":
		return 2
	case "expand_format", "boot_repair_write", "transfer_install", "verify_capacity", "verify_android",
		"uninstall_restore_boot", "uninstall_clear", "openwrt_boot":
		return 3
	}
	return 4
}

// Steps are the five steps' names of the followed operation.
func (m *Model) Steps() []string {
	key := "steps.install"
	if m.Tx != nil {
		switch m.Tx.Choices.Method {
		case "uninstall":
			key = "steps.uninstall"
		case "expand":
			key = "steps.expand"
		}
	}
	return strings.Split(m.Lang.T(key), "|")
}

// Elapsed is the time the record's current stage has taken.
func (m *Model) Elapsed(now time.Time) int {
	s := m.Tx
	if s == nil || s.StageStartedAt == nil {
		return 0
	}
	end := float64(now.UnixNano()) / 1e9
	if s.StageFinishedAt != nil {
		end = *s.StageFinishedAt
	} else if !s.Waiting() && s.Status != "running" {
		end = s.Updated
	}
	return max(0, int(end-*s.StageStartedAt))
}

// Duration is SECONDS as the progress page shows them.
func (m *Model) Duration(seconds int) string {
	switch {
	case seconds < 60:
		return m.Lang.T("duration.s", seconds)
	case seconds < 3600:
		return m.Lang.T("duration.ms", seconds/60, seconds%60)
	}
	return m.Lang.T("duration.hm", seconds/3600, seconds%3600/60)
}

// WaitingHelp is the progress page's guidance while the operation waits.
func (m *Model) WaitingHelp() string {
	s := m.Tx
	if s == nil || !s.Waiting() {
		return ""
	}
	switch {
	case s.Stage == "magisk":
		return m.Lang.T("progress.waiting.magisk")
	case s.Stage == "root_permission":
		return m.Lang.T("progress.waiting.root")
	case s.Choices.Method == "expand":
		return m.Lang.T("progress.waiting.expand")
	case s.Choices.Method == "uninstall" && s.Stage == "uninstall_offline":
		return m.Lang.T("progress.waiting.uninstall")
	case s.Stage == "openwrt_boot":
		switch {
		case s.Details.BootConfirmed:
			return m.Lang.T("progress.boot.confirmed")
		case m.manualRestart():
			return m.Lang.T("progress.reboot.manual")
		case s.Details.RebootManually != nil && !*s.Details.RebootManually && s.Choices.Method != "boot":
			return m.Lang.T("progress.reboot.automatic")
		}
		return m.Lang.T("progress.waiting.openwrt")
	}
	return m.Lang.T("progress.waiting.android")
}

// TransferLine is the running transfer's progress line.
func (m *Model) TransferLine() string {
	t := m.Transfer
	if t == nil {
		return ""
	}
	return m.Lang.T("progress.transfer", ByteSize(t.Bytes), ByteSize(t.Total), t.BytesPerSec/1048576)
}

// byteSize is BYTES in the largest unit that keeps a whole part.
func ByteSize(n int64) string {
	switch {
	case n >= 1<<30:
		return fmt.Sprintf("%.2f GiB", float64(n)/(1<<30))
	case n >= 1<<20:
		return fmt.Sprintf("%.1f MiB", float64(n)/(1<<20))
	}
	return fmt.Sprintf("%.1f KiB", float64(n)/1024)
}

// RecordLine is a record as the lists show it: device, method and state.
func (m *Model) RecordLine(r *Snapshot) string {
	model := r.Device.Model
	if model == "" {
		model = m.Lang.ProductModels(r.Package.Profile)
	}
	return m.Lang.T("record.line", model, m.methodLabel(r.Choices.Method),
		m.stageLabel(r.Stage, r.Choices.Method)+" · "+m.statusLabel(r.Status))
}
