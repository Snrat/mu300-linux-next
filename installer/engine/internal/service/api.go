package service

import (
	"bytes"
	"encoding/json"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/profile"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/removal"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// The engine's operations as the command line calls them in this process (and the graphical installer
// will): SelectPackage, Probe, Devices, ConnectADB, Plan, Run, Cancel, CanClose, VerifyOpenWrt and
// RebootDevice, with the events of Events. Protocol 1 (Dispatch) reads its parameters into the same
// requests and writes their answers as JSON.

// idle refuses what must not run beside an operation.
func (s *Service) idle() error {
	if s.run.alive() {
		return fault.New(fault.Invalid, "An operation is active / 任务正在执行")
	}
	return nil
}

// PlanRequest asks for a plan: the device, the user's choices and what the request confirms.
type PlanRequest struct {
	Serial  string
	Choices txn.Choices
	// HotspotKey is the password of the hotspot the choices name, nil when none was given. It is kept among
	// the record's secrets, never in the choices (D28).
	HotspotKey *string
	// ModelConfirmed with ModelToken (the model_mismatch confirmation's token) accepts a model that
	// differs from the package's (D18).
	ModelConfirmed bool
	ModelToken     string
	// ResetToken (the format_android confirmation's token) accepts erasing Android's data for a removal;
	// an expansion also needs ResetConfirmed.
	ResetToken     string
	ResetConfirmed bool
	// SystemsToken (the erase_systems confirmation's token) accepts erasing the systems other than OpenWrt
	// a removal's root holds; MigrateToken (the migrate_third_party confirmation's) removing a third-party
	// installation (INSTALLER-MIGRATION 7.6).
	SystemsToken string
	MigrateToken string
}

// Planned is a plan's answer: the saved ready record, or the confirmation the plan needs first.
type Planned struct {
	Record  *txn.Record
	Confirm *Confirmation
}

// Confirmation is what a plan needs the user to confirm before it is saved: a model that differs from the
// package's ("model_mismatch", its Token the model_token to send back with the plan request), or erasing
// Android's data ("format_android", its Token the reset_token) for a removal or an expansion (Operation
// "expand"), erasing the systems other than OpenWrt a removal's root holds ("erase_systems", its Token
// the systems_token), or removing a third-party installation ("migrate_third_party", its Token the
// migrate_token; INSTALLER-MIGRATION 7.6). Nothing was written.
type Confirmation struct {
	Kind       string
	Token      string
	Warning    *profile.Warning   // model_mismatch: how the model differs
	Operation  string             // format_android: "expand" for an expansion
	Reason     string             // format_android: why Android's data cannot be kept
	Systems    []txn.SystemProof  // erase_systems, migrate_third_party: every system the root holds
	Container  *removal.Container // migrate_third_party: where the installation lies
	Model      string             // format_android, erase_systems, migrate_third_party
	SerialHint string             // the serial's last four characters
}

// MarshalJSON writes the protocol's answer: the keys of its kind, in their order, nothing escaped for HTML.
func (c *Confirmation) MarshalJSON() ([]byte, error) {
	var v any
	switch c.Kind {
	case "model_mismatch":
		v = struct {
			Kind       string           `json:"confirmation_required"`
			Token      string           `json:"model_token"`
			Warning    *profile.Warning `json:"warning"`
			SerialHint string           `json:"serial_hint"`
		}{c.Kind, c.Token, c.Warning, c.SerialHint}
	case "migrate_third_party":
		v = struct {
			Kind       string             `json:"confirmation_required"`
			Container  *removal.Container `json:"container"`
			Systems    []txn.SystemProof  `json:"systems"`
			Token      string             `json:"migrate_token"`
			Model      string             `json:"model"`
			SerialHint string             `json:"serial_hint"`
		}{c.Kind, c.Container, c.Systems, c.Token, c.Model, c.SerialHint}
	case "tf_card":
		// a choice, not a confirmation: the plan request is sent again with erase_card (G9c-3)
		v = struct {
			Kind       string             `json:"confirmation_required"`
			Container  *removal.Container `json:"container"`
			Systems    []txn.SystemProof  `json:"systems"`
			Model      string             `json:"model"`
			SerialHint string             `json:"serial_hint"`
		}{c.Kind, c.Container, c.Systems, c.Model, c.SerialHint}
	case "erase_systems":
		v = struct {
			Kind       string            `json:"confirmation_required"`
			Systems    []txn.SystemProof `json:"systems"`
			Token      string            `json:"systems_token"`
			Model      string            `json:"model"`
			SerialHint string            `json:"serial_hint"`
		}{c.Kind, c.Systems, c.Token, c.Model, c.SerialHint}
	default:
		v = struct {
			Kind       string `json:"confirmation_required"`
			Operation  string `json:"operation,omitempty"`
			Reason     string `json:"reason"`
			Token      string `json:"reset_token"`
			Model      string `json:"model"`
			SerialHint string `json:"serial_hint"`
		}{c.Kind, c.Operation, c.Reason, c.Token, c.Model, c.SerialHint}
	}
	var b bytes.Buffer
	e := json.NewEncoder(&b)
	e.SetEscapeHTML(false)
	if err := e.Encode(v); err != nil {
		return nil, err
	}
	return bytes.TrimSuffix(b.Bytes(), []byte{'\n'}), nil
}

// serialHint is the last four characters of SERIAL.
func serialHint(serial string) string {
	runes := []rune(serial)
	return string(runes[max(0, len(runes)-4):])
}

// RunRequest starts or continues the operation of record ID.
type RunRequest struct {
	ID string
	// Start is the first run of a ready plan, which needs Confirmed: the user confirmed the plan shown. Any
	// other run continues an operation (after a pause, a failure or a restart of the installer).
	Start, Confirmed bool
	// Path is the package to run it with: the selected one when "".
	Path string
	// Serial is another connection of the same device for a paused removal or expansion.
	Serial string
	// Password is OpenWrt's root password for the final verification ("" for root's default).
	Password string
}

// Devices lists the ADB devices.
func (s *Service) Devices() ([]adb.Device, error) {
	client, err := s.Client(s.PackageRoot)
	if err != nil {
		return nil, err
	}
	return client.Devices()
}

// ConnectADB attaches the wireless device at ADDRESS, only while no operation runs or one waits for Android.
func (s *Service) ConnectADB(address string) (adb.Connected, error) {
	e := &s.run
	if e.alive() {
		r := &txn.Record{}
		if e.ctx != nil {
			r = e.ctx.Record
		}
		busy := fault.New(fault.Invalid, "Pause before changing ADB connections / 请先暂停任务，再更改 ADB 连接")
		if r.Unsafe || r.Status != "waiting_user" && r.Status != "waiting_device" {
			return adb.Connected{}, busy
		}
		switch r.Stage {
		case "uninstall_offline", "expand_offline", "android_boot", "android_setup", "usb_debugging",
			"debug_authorization", "magisk", "root_permission":
		default:
			return adb.Connected{}, busy
		}
	}
	client, err := s.Client(s.PackageRoot)
	if err != nil {
		return adb.Connected{}, err
	}
	return client.Connect(address)
}
