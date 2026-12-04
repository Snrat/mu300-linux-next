package service

import (
	"bytes"
	"os"
	"path/filepath"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/probe"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/removal"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// resetPrompt is the erase-data confirmation a removal plan last offered (service.uninstall_reset_prompt):
// its token and the evidence it is bound to.
type resetPrompt struct{ token, fingerprint string }

// planUninstall is the uninstall branch of the plan command: the removal planned from the device
// (removal.Prepare). When Android data cannot be kept, the answer asks for an explicit erase-data
// confirmation instead; the same plan request with its reset_token then plans the reset.
func (s *Service) planUninstall(params, choices map[string]any, device probe.Device, client *adb.Client,
	approval *omap.Map) (any, error) {
	serial, _ := device.Value("serial").(string)
	cid, _ := device.Value("cid").(string)
	expected := s.uninstallReset
	prepared, err := removal.Prepare(removal.Request{Client: client, Device: device, Package: s.Package,
		Recovery: func() (func(), error) { return s.lockDevices(serial, cid) },
		Notice:   func(code string) { s.Emit("notice", map[string]any{"code": code}, nil) },
		Authorize: func(fingerprint string) bool {
			return expected != nil && params["reset_token"] == expected.token && fingerprint == expected.fingerprint
		}})
	if unavailable, ok := removal.IsPreservationUnavailable(err); ok {
		token := urlsafeToken(24)
		s.uninstallReset = &resetPrompt{token, unavailable.Fingerprint}
		runes := []rune(serial)
		return omap.Of("confirmation_required", "format_android", "reason", unavailable.Reason, "reset_token", token,
			"model", device.Value("model"), "serial_hint", string(runes[max(0, len(runes)-4):])), nil
	}
	if err != nil {
		return nil, err
	}
	s.uninstallReset = nil
	record, err := s.Store.Create(s.Package, device, choices, prepared.Plan)
	if err != nil {
		return nil, err
	}
	if approval != nil {
		record.Data["model_override"] = approval
	}
	directory, _ := s.Store.Directory(record.ID)
	record.Data["data_directory"] = directory
	record.Data["secrets"] = map[string]any{"wifi_key": HotspotKey()}
	if err := s.Store.Save(record); err != nil {
		return nil, err
	}
	// uninstall.persist: the GPT snapshots, and the metadata with their checksums
	folder := filepath.Join(directory, "uninstall")
	if err := os.MkdirAll(folder, 0o700); err != nil {
		return nil, err
	}
	checksums := omap.New()
	for _, f := range prepared.Files {
		path := filepath.Join(folder, f.Name)
		if err := os.WriteFile(path, f.Data, 0o600); err != nil {
			return nil, err
		}
		data, err := os.ReadFile(path)
		if err != nil {
			return nil, err
		}
		checksums.Set(f.Name, sha(data))
	}
	prepared.Metadata.Set("checksums", checksums)
	record.Data["uninstall"] = plain(prepared.Metadata)
	if err := s.Store.Save(record); err != nil {
		return nil, err
	}
	return txn.Public(record), nil
}

// pendingRemoval is uninstall.pending_removal: this device's unfinished removal, found without a record
// picker. Only removal checkpoints count, never installation history; the disk's exact snapshots and the
// hardware identity must match, so that a stale checkpoint cannot adopt a fresh installation.
func (s *Service) pendingRemoval(client *adb.Client, device probe.Device, header []byte) (*txn.Record, error) {
	var candidates []*txn.Record
	for _, item := range s.Store.List() {
		itemDevice, itemPackage := mapOf(item.Data["device"]), mapOf(item.Data["package"])
		if mapOf(item.Data["choices"])["method"] == "uninstall" && item.Status != "completed" &&
			effectDone(item, "uninstall-arm") && itemPackage["adapter"] == s.Package["adapter"] &&
			itemPackage["profile"] == s.Package["profile"] && same(itemDevice["cid"], device.Value("cid")) &&
			same(itemDevice["profile"], device.Value("profile")) && same(itemDevice["slot"], device.Value("slot")) {
			candidates = append(candidates, item)
		}
	}
	if len(candidates) == 0 {
		return nil, nil
	}
	// every installer holds the same storage lock while it writes this checkpoint
	cid, _ := device.Value("cid").(string)
	release, err := s.lockDevices(cid)
	if err != nil {
		return nil, err
	}
	defer release()
	inventory, _ := device.Value("storage").(storage.Inventory)
	space, err := probe.ReadGPT(client, inventory)
	if err != nil {
		return nil, err
	}
	maintenance := uninstallStaged(header)
	disk, _ := storage.DiskNode(inventory.String("NODE"))
	for _, r := range candidates {
		u, err := s.newUninstaller(&txn.Context{Store: s.Store, Record: r})
		if err != nil {
			continue
		}
		savedStorage := mapOf(mapOf(r.Data["device"])["storage"])
		savedNode, _ := savedStorage["NODE"].(string)
		savedDisk, _ := storage.DiskNode(savedNode)
		if savedDisk != disk || planInt(savedStorage["DISK_SIZE"]) != inventory.Int("DISK_SIZE") {
			continue
		}
		after := bytes.Equal(space.First, u.files["after-first"]) && bytes.Equal(space.Last, u.files["after-last"])
		before := bytes.Equal(space.First, u.files["before-first"]) && bytes.Equal(space.Last, u.files["before-last"])
		if !(after && device.Value("existing") != true || before && maintenance) {
			continue
		}
		mapOf(r.Data["device"])["serial"] = device.Value("serial")
		r.Data["package"] = s.Package
		r.Data["uninstall_recheck"] = true
		mapOf(r.Data["plan"])["continuing_removal"] = true
		r.Status, r.Stage, r.Error, r.CancelRequested = "ready", "plan", nil, false
		if err := s.Store.Save(r); err != nil {
			return nil, err
		}
		return r, nil
	}
	return nil, nil
}

// rebindMaintenance is service.rebind_maintenance: an explicit choice, while a removal or expansion is
// paused, of another connection to the same device (USB after wireless, say).
func (s *Service) rebindMaintenance(r *txn.Record, serialValue any, pkgInfo map[string]any) error {
	serial, _ := serialValue.(string)
	if serial == "" || len(serial) > 512 || strings.ContainsRune(serial, 0) {
		return fault.New(fault.Invalid, "Select a connected device / 请选择已连接的设备")
	}
	device := mapOf(r.Data["device"])
	cid, _ := device["cid"].(string)
	release, err := s.lockDevices(serial, cid)
	if err != nil {
		return err
	}
	defer release()
	root, _ := pkgInfo["path"].(string)
	profileName, _ := pkgInfo["profile"].(string)
	client, err := s.Client(root)
	if err != nil {
		return err
	}
	method, _ := mapOf(r.Data["choices"])["method"].(string)
	actual, err := probe.Probe(client.For(serial), probe.Package{Path: root, Profile: profileName}, serial, method, method != "expand")
	if err != nil {
		return err
	}
	if actual.Value("readiness") != "ready" {
		return fault.New(fault.Invalid, "Finish Android setup, debugging and root before selecting the new connection / 请先完成 Android 初始化、调试授权和 root，再选择新连接")
	}
	for _, key := range []string{"cid", "profile", "slot"} {
		if !same(actual.Value(key), device[key]) {
			return fault.New(fault.Recovery, "Selected connection belongs to another device or Android slot / 所选连接并非原设备或 Android 槽位不符")
		}
	}
	history, _ := r.Data["transport_history"].([]any)
	r.Data["transport_history"] = append(history, map[string]any{"serial": device["serial"], "changed_at": txn.Now()})
	device["serial"] = serial
	return s.Store.Save(r)
}
