package service

import (
	"bytes"
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/hex"
	"math/big"
	"regexp"
	"strings"
	"unicode/utf8"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/plan"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/probe"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pyjson"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// HotspotKeyChars is the alphabet of the device's hotspot-start, without I O l 0 1.
const HotspotKeyChars = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"

// HotspotKey is the MU300 default hotspot password: 12 characters of HotspotKeyChars.
func HotspotKey() string {
	var b strings.Builder
	limit := big.NewInt(int64(len(HotspotKeyChars)))
	for i := 0; i < 12; i++ {
		n, err := rand.Int(rand.Reader, limit)
		if err != nil {
			panic(err)
		}
		b.WriteByte(HotspotKeyChars[n.Int64()])
	}
	return b.String()
}

// apnPattern is the APN R2's command-line installer accepted (desktop settings).
var apnPattern = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9.-]{0,99}$`)

// installSettings checks the device settings an installation's plan may carry (D28): the choices
// hotspot_ssid and apn, and the hotspot password GIVEN (nil when none was), which never enters the choices
// (it is kept among the record's secrets). Returns that password, "" without a hotspot name. The rules are
// R2's settings().
func installSettings(choices txn.Choices, given *string) (string, error) {
	method, ssid, apn := choices.Method, choices.HotspotSSID, choices.APN
	key, keyGiven := "", given != nil
	if keyGiven {
		key = *given
	}
	if ssid == "" && apn == "" && !keyGiven {
		return "", nil
	}
	if method != "part" && method != "tf" && method != "reinstall" {
		return "", fault.New(fault.Invalid, "The hotspot and APN apply to installations only / 热点和 APN 只用于安装")
	}
	if ssid == "" && keyGiven {
		return "", fault.New(fault.Invalid, "A hotspot password needs a hotspot name / 热点密码需要热点名称")
	}
	if ssid != "" {
		if !ValidSSID(ssid) {
			return "", fault.New(fault.Invalid, SSIDRule)
		}
		if !ValidHotspotKey(key) {
			return "", fault.New(fault.Invalid, HotspotKeyRule)
		}
	}
	if apn != "" && !ValidAPN(apn) {
		return "", fault.New(fault.Invalid, APNRule)
	}
	return key, nil
}

// The rules of the device settings an installation carries (R2's settings()), with their messages.
const (
	SSIDRule       = "SSID must be 1–32 UTF-8 bytes / 热点名称须为 1–32 字节 UTF-8"
	HotspotKeyRule = "Wi-Fi key must be 8–63 ASCII characters / 热点密码须为 8–63 个可见 ASCII 字符"
	APNRule        = "Invalid APN / APN 格式不对"
)

// ValidSSID reports a hotspot name of 1–32 bytes of UTF-8 without a line break.
func ValidSSID(ssid string) bool {
	return ssid != "" && len(ssid) <= 32 && !strings.ContainsAny(ssid, "\r\n") && utf8.ValidString(ssid)
}

// ValidHotspotKey reports a hotspot password of 8–63 printable ASCII characters.
func ValidHotspotKey(key string) bool {
	if len(key) < 8 || len(key) > 63 {
		return false
	}
	for i := 0; i < len(key); i++ {
		if key[i] < 32 || key[i] > 126 {
			return false
		}
	}
	return true
}

// ValidAPN reports an APN of R2's form: a letter or digit, then up to 99 letters, digits, dots or hyphens.
func ValidAPN(apn string) bool { return apnPattern.MatchString(apn) }

// modelFingerprint is model_compat.fingerprint: what a model-mismatch approval is bound to.
func modelFingerprint(id txn.Package, device probe.Device, method string) (string, error) {
	payloads := map[string]any{}
	for name, sum := range id.Payloads {
		payloads[name] = sum
	}
	packaged := map[string]any{"adapter": id.Adapter, "profile": id.Profile, "kernel": id.Kernel, "layout": id.Layout,
		"payloads": payloads}
	// what the device's stage of the probe reported (null for what it did not reach)
	described := map[string]any{"serial": device.Serial, "cid": nil, "model": nil, "board": nil, "system": nil,
		"model_mismatch": nil}
	if device.Listed {
		described["model"], described["board"], described["system"] = device.Model, device.Board, device.System
	}
	if device.Ready() {
		described["cid"], described["platform"] = device.CID, device.Platform
	}
	if device.ModelMismatch != nil {
		described["model_mismatch"] = device.ModelMismatch
	}
	value, err := pyjson.FromGo(map[string]any{"package": packaged, "device": described, "method": method})
	if err != nil {
		return "", err
	}
	text, err := pyjson.DumpsSpaced(value)
	if err != nil {
		return "", err
	}
	sum := sha256.Sum256([]byte(text))
	return hex.EncodeToString(sum[:]), nil
}

// modelDecision is model_compat.decision: nothing for a matching model; for a mismatch, the approval
// when the request carries the confirmation for this exact package, device and method, otherwise the
// confirmation that asks for it.
func modelDecision(id txn.Package, device probe.Device, method string, req PlanRequest) (*Confirmation, *txn.ModelApproval, error) {
	warning := device.ModelMismatch
	if warning == nil {
		return nil, nil, nil
	}
	token, err := modelFingerprint(id, device, method)
	if err != nil {
		return nil, nil, err
	}
	if req.ModelConfirmed && subtle.ConstantTimeCompare([]byte(req.ModelToken), []byte(token)) == 1 {
		return nil, &txn.ModelApproval{Fingerprint: token, Confirmation: "yes", ConfirmedAt: txn.Now()}, nil
	}
	return &Confirmation{Kind: "model_mismatch", Token: token, Warning: warning, SerialHint: serialHint(device.Serial)}, nil, nil
}

// uninstallStaged reports the boot marker of a staged removal in a boot image header's command line.
func uninstallStaged(header []byte) bool {
	area := header[44:min(1580, len(header))]
	if i := bytes.IndexByte(area, 0); i >= 0 {
		area = area[:i]
	}
	for _, word := range bytes.Fields(area) {
		if string(word) == "openwrt.uninstall=1" {
			return true
		}
	}
	return false
}

// effectDone reports a write the ledger has an entry for, started or done.
func effectDone(record *txn.Record, name string) bool {
	return record.Effects[name] != nil
}

// planCommand is the protocol's plan command: its parameters checked in the protocol's order, then Plan.
// The answer is the confirmation the plan needs, or the saved record's public snapshot.
func (s *Service) planCommand(params map[string]any) (any, error) {
	if s.Package == nil {
		return nil, fault.New(fault.Invalid, "Verify package first")
	}
	rawChoices, present := params["choices"]
	if !present {
		return nil, fault.MissingKey("choices")
	}
	request, ok := rawChoices.(map[string]any)
	if !ok {
		return nil, fault.New(fault.Attribute, "the choices are not an object")
	}
	method, _ := request["method"].(string)
	serial, _ := params["serial"].(string)
	if err := s.planTarget(method, serial); err != nil {
		return nil, err
	}
	if _, present := params["serial"]; !present {
		return nil, fault.MissingKey("serial")
	}
	if _, present := request["method"]; !present {
		return nil, fault.MissingKey("method")
	}
	// the choices as a whole are checked before the device is probed (D36)
	choices, err := txn.ParseChoices(rawChoices)
	if err != nil {
		return nil, err
	}
	req := PlanRequest{Serial: serial, Choices: choices, ModelConfirmed: params["model_confirmation"] == "yes",
		ResetConfirmed: params["reset_confirmation"] == "yes"}
	req.ModelToken, _ = params["model_token"].(string)
	req.ResetToken, _ = params["reset_token"].(string)
	if req.HotspotKey, err = hotspotKeyParam(params); err != nil {
		return nil, err
	}
	planned, err := s.Plan(req)
	if err != nil {
		return nil, err
	}
	if planned.Confirm != nil {
		return planned.Confirm, nil
	}
	return txn.Public(planned.Record), nil
}

// hotspotKeyParam is the plan request's hotspot_key: nil when it is absent, refused when it is not text.
func hotspotKeyParam(params map[string]any) (*string, error) {
	value, present := params["hotspot_key"]
	if !present {
		return nil, nil
	}
	key, ok := value.(string)
	if !ok {
		return nil, fault.New(fault.Invalid, "hotspot_key must be text / hotspot_key 必须是文本")
	}
	return &key, nil
}

// planTarget refuses a plan the selected package cannot make: an update with a Fusion release, or a
// device other than the one the bundle's product was composed for.
func (s *Service) planTarget(method, serial string) error {
	if s.Package.Generic() && method == "update" {
		return fault.New(fault.Invalid, "Use Reinstall with this Fusion release / 此融合版请使用重装入口")
	}
	if selected := s.Package.SelectionSerial; selected != "" && method != "update" && selected != serial {
		return fault.New(fault.Invalid, "Select the Fusion bundle again for this Android device")
	}
	return nil
}

// Plan probes the device again, decides and saves the plan as a new ready record (or continues the record
// of this device's unfinished removal), unless the plan needs a confirmation first. Nothing is written to
// the device.
func (s *Service) Plan(req PlanRequest) (*Planned, error) {
	if err := s.idle(); err != nil {
		return nil, err
	}
	if s.Package == nil {
		return nil, fault.New(fault.Invalid, "Verify package first")
	}
	choices := req.Choices
	method := choices.Method
	if err := s.planTarget(method, req.Serial); err != nil {
		return nil, err
	}
	// the choices, and the device settings an installation carries (D28), are checked before the device is
	// probed
	if err := choices.Check(); err != nil {
		return nil, err
	}
	hotspotKey, err := installSettings(choices, req.HotspotKey)
	if err != nil {
		return nil, err
	}
	extensions, err := s.planExtensions(choices)
	if err != nil {
		return nil, err
	}
	device, client, err := s.Probe(req.Serial, method)
	if err != nil {
		return nil, err
	}
	confirm, approval, err := modelDecision(*s.Package, device, method, req)
	if err != nil {
		return nil, err
	}
	if confirm != nil {
		return &Planned{Confirm: confirm}, nil
	}
	if device.Readiness == "ready" {
		recovered, err := s.noPendingMaintenance(client, device, method)
		if err != nil {
			return nil, err
		}
		if recovered != nil {
			// the record of this device's unfinished removal continues; a model approval given now applies
			if approval != nil {
				recovered.ModelOverride = approval
				if err := s.Store.Save(recovered); err != nil {
					return nil, err
				}
			}
			return &Planned{Record: recovered}, nil
		}
	}
	if method == "uninstall" {
		return s.planUninstall(req, device, client, approval)
	}
	if method == "expand" {
		return s.planExpand(req, device, client, approval)
	}
	var bootInfo *omap.Map
	if method == "boot" {
		// the installed boot is checked now; the reviewed digest binds the later trial selection to it
		if bootInfo, err = bootCheck(client, *s.Package, device, choices.RepairBoot); err != nil {
			return nil, err
		}
	}
	if plan.NeedsOnlineInspection(device, choices) {
		online, err := plan.InspectOnline(client, device)
		if err != nil {
			return nil, err
		}
		device.OnlineShrink = online
	}
	decided, err := plan.Install(device, choices)
	if err != nil {
		return nil, err
	}
	if bootInfo != nil {
		decided.BootCheck = bootInfo
	}
	record, err := s.Store.Create(*s.Package, *device, choices, decided)
	if err != nil {
		return nil, err
	}
	record.ModelOverride = approval
	record.DataDirectory, _ = s.Store.Directory(record.ID)
	record.Extensions = extensions
	// the password of a hotspot the user named, or one the installation may use when it generates the
	// hotspot; either leaves the record when the installation completes (D6)
	if hotspotKey == "" {
		hotspotKey = HotspotKey()
	}
	record.Secrets = &txn.Secrets{WifiKey: hotspotKey}
	if err := s.Store.Save(record); err != nil {
		return nil, err
	}
	return &Planned{Record: record}, nil
}

// noPendingMaintenance refuses a new plan while a removal or expansion of the same storage is armed:
// in a record here, or staged in the opposite slot's boot command line (even when its record was lost).
func (s *Service) noPendingMaintenance(client *adb.Client, device probe.Device, method string) (*txn.Record, error) {
	slot := device.Slot
	if slot != "_a" && slot != "_b" {
		return nil, fault.New(fault.Invalid, "Cannot identify current Android slot")
	}
	other := "b"
	if slot == "_b" {
		other = "a"
	}
	header, err := client.Read("dd if=/dev/block/by-name/boot_"+other+" bs=512 count=8 2>/dev/null", -1)
	if err != nil {
		return nil, err
	}
	if len(header) != 4096 {
		return nil, fault.New(fault.Invalid, "Incomplete opposite boot header / 另一启动槽读取不完整")
	}
	if method == "uninstall" {
		// pending_removal: a removal of this device armed by an earlier run continues from its record
		recovered, err := s.pendingRemoval(client, device, header)
		if err != nil || recovered != nil {
			return recovered, err
		}
	}
	pending := false
	for _, item := range s.Store.List() {
		itemDevice := &item.Device
		if itemDevice.CID != device.CID || item.Status == "completed" {
			continue
		}
		if method != "uninstall" && item.Choices.Method == "uninstall" && effectDone(item, "uninstall-arm") ||
			item.Choices.Method == "expand" && effectDone(item, "expand-gpt") {
			pending = true
		}
	}
	profileName := s.Package.Profile
	freshNative := method == "uninstall" && (profileName == "u30pro" || profileName == "f50pro") && device.Existing
	if pending || uninstallStaged(header) && !freshNative {
		return nil, fault.New(fault.Recovery, "Storage maintenance is already pending. Resume/import its saved record; do not create another operation. / "+
			"已有未完成的存储维护，请继续或导入原记录，不要创建新操作。")
	}
	return nil, nil
}
