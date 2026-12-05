package service

import (
	"encoding/json"
	"strings"
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/profile"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// A plan's confirmation is written as the protocol's answer of its kind: its keys, in their order.
func TestConfirmationJSON(t *testing.T) {
	board := "B"
	for _, c := range []struct {
		confirm *Confirmation
		want    string
	}{
		{&Confirmation{Kind: "model_mismatch", Token: "t", SerialHint: "1234", Warning: &profile.Warning{ExpectedProfile: "mu300",
			ExpectedModels: []string{"MU300"}, ExpectedBoard: &board, ActualModel: "X<1>", ActualBoard: "Y", ActualPlatform: "Z"}},
			`{"confirmation_required":"model_mismatch","model_token":"t","warning":{"expected_profile":"mu300",` +
				`"expected_models":["MU300"],"expected_board":"B","actual_model":"X<1>","actual_board":"Y","actual_platform":"Z"},` +
				`"serial_hint":"1234"}`},
		{&Confirmation{Kind: "format_android", Token: "r", Reason: "encrypted", Model: "M", SerialHint: "5678"},
			`{"confirmation_required":"format_android","reason":"encrypted","reset_token":"r","model":"M","serial_hint":"5678"}`},
		{&Confirmation{Kind: "format_android", Operation: "expand", Token: "r", Reason: "why", Model: "M", SerialHint: "9"},
			`{"confirmation_required":"format_android","operation":"expand","reason":"why","reset_token":"r","model":"M","serial_hint":"9"}`},
	} {
		var b strings.Builder
		e := json.NewEncoder(&b)
		e.SetEscapeHTML(false)
		if err := e.Encode(c.confirm); err != nil || strings.TrimSpace(b.String()) != c.want {
			t.Errorf("written %s %v\nwant    %s", b.String(), err, c.want)
		}
	}
	if serialHint("ab") != "ab" || serialHint("0123456789") != "6789" {
		t.Error("serial hint")
	}
}

// A plan the command line asks for directly is checked as the protocol's is, before the device is probed.
func TestPlanChecksChoices(t *testing.T) {
	s := &Service{Package: &txn.Package{Adapter: "mu300"}}
	for _, c := range []struct {
		choices txn.Choices
		want    string
	}{
		{txn.Choices{Method: "part", SizeGiB: txn.SizeChoice(0)}, "Size must be a positive number"},
		{txn.Choices{Method: "part", SizeGiB: "NaN"}, "Size must be a positive number"},
		{txn.Choices{Method: "part", Extensions: []string{""}}, "extensions must list"},
		{txn.Choices{Method: "boot", APN: "cmnet"}, "apply to installations only"},
	} {
		if _, err := s.Plan(PlanRequest{Serial: "S1", Choices: c.choices}); err == nil || !strings.Contains(err.Error(), c.want) {
			t.Errorf("%+v: %v", c.choices, err)
		}
	}
	if _, err := (&Service{}).Plan(PlanRequest{Choices: txn.Choices{Method: "part"}}); err == nil ||
		!strings.Contains(err.Error(), "Verify package first") {
		t.Errorf("no package: %v", err)
	}
	if txn.SizeChoice(4) != "4" || txn.SizeChoice(2.5) != "2.5" {
		t.Error("size choice")
	}
}

// Without a running operation there is nothing to cancel, the installer may close, and the questions of
// OpenWrt's start are refused; the protocol refuses a password of another type only after that.
func TestOperationCommandsWhenIdle(t *testing.T) {
	s := &Service{}
	if requested, deferred, err := s.Cancel(); requested || deferred || err != nil || !s.CanClose() {
		t.Errorf("cancel %v %v %v", requested, deferred, err)
	}
	for _, err := range []error{s.RebootDevice("x"), s.VerifyOpenWrt("x", "192.168.77.1", "")} {
		if fault.Of(err) != fault.Invalid || !strings.Contains(err.Error(), "unavailable at this stage") {
			t.Errorf("idle: %v", err)
		}
	}
	answer := func(command string, params map[string]any) (any, error) {
		return s.Dispatch(map[string]any{"protocol": json.Number("1"), "command": command, "params": params})
	}
	if result, err := answer("cancel", nil); err != nil || result.(map[string]any)["accepted"] != false {
		t.Errorf("cancel: %v %v", result, err)
	}
	if result, err := answer("can_close", nil); err != nil || result != true {
		t.Errorf("can_close: %v %v", result, err)
	}
	if _, err := answer("verify_openwrt", map[string]any{"transaction": "x", "host": "192.168.77.1", "password": json.Number("5")}); err == nil ||
		!strings.Contains(err.Error(), "unavailable at this stage") {
		t.Errorf("verify_openwrt: %v", err)
	}
	if _, err := answer("start", map[string]any{}); err == nil || fault.Of(err) != fault.Of(fault.MissingKey("transaction")) {
		t.Errorf("start without a transaction: %v", err)
	}
}

// A temporary boot accepts the device restart whenever it waits for its trial OpenWrt (D55); an
// installation only while it waits for the user's restart; nothing else, and never an unsafe or cancelled
// operation.
func TestCanRebootDevice(t *testing.T) {
	record := func(method, status string, manual bool) *txn.Record {
		return &txn.Record{Choices: txn.Choices{Method: method}, Stage: "openwrt_boot", Status: status,
			Details: map[string]any{"reboot_manually": manual}}
	}
	for _, c := range []struct {
		r    *txn.Record
		want bool
	}{
		{record("boot", "waiting_device", false), true},
		{record("boot", "waiting_user", false), true},
		{record("part", "waiting_user", true), true},
		{record("part", "waiting_device", false), false},
		{record("tf", "waiting_user", true), true},
		{record("uninstall", "waiting_user", true), false},
		{record("boot", "running", false), false},
	} {
		if got := canRebootDevice(c.r); got != c.want {
			t.Errorf("%s %s manual=%v: %v", c.r.Choices.Method, c.r.Status, c.r.Details["reboot_manually"], got)
		}
	}
	unsafe := record("boot", "waiting_device", false)
	unsafe.Unsafe = true
	cancelled := record("boot", "waiting_device", false)
	cancelled.CancelRequested = true
	elsewhere := record("boot", "waiting_device", false)
	elsewhere.Stage = "prepare"
	for _, r := range []*txn.Record{unsafe, cancelled, elsewhere} {
		if canRebootDevice(r) {
			t.Errorf("accepted: %+v", r)
		}
	}
}
