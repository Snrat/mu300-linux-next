package service

import (
	"bytes"
	"os"
	"path/filepath"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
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
func (s *Service) planUninstall(req PlanRequest, device probe.Device, client *adb.Client,
	approval *txn.ModelApproval) (*Planned, error) {
	choices := req.Choices
	serial := device.Serial
	cid := device.CID
	expected := s.uninstallReset
	asked := s.uninstallQuestions
	answers := map[string]string{"erase_systems": req.SystemsToken, "migrate_third_party": req.MigrateToken}
	prepared, err := removal.Prepare(removal.Request{Client: client, Device: device, Package: *s.Package,
		EraseCard: choices.EraseCard,
		Recovery:  func() (func(), error) { return s.lockDevices(serial, cid) },
		Notice:    func(code string) { s.Emit("notice", map[string]any{"code": code}, nil) },
		Authorize: func(fingerprint string) bool {
			return expected != nil && req.ResetToken == expected.token && fingerprint == expected.fingerprint
		},
		Confirmed: func(kind, fingerprint string) bool {
			prompt, ok := asked[kind]
			return ok && answers[kind] != "" && answers[kind] == prompt.token && fingerprint == prompt.fingerprint
		}})
	if unavailable, ok := removal.IsPreservationUnavailable(err); ok {
		token := urlsafeToken(24)
		s.uninstallReset = &resetPrompt{token, unavailable.Fingerprint}
		return &Planned{Confirm: &Confirmation{Kind: "format_android", Reason: unavailable.Reason, Token: token,
			Model: device.Model, SerialHint: serialHint(serial)}}, nil
	}
	if question, ok := removal.IsNeedsConfirmation(err); ok && question.Kind == "tf_card" {
		// a choice, not a confirmation: the same plan request with erase_card answers it (G9c-3)
		return &Planned{Confirm: &Confirmation{Kind: question.Kind, Systems: question.Systems,
			Container: question.Container, Model: device.Model, SerialHint: serialHint(serial)}}, nil
	}
	if question, ok := removal.IsNeedsConfirmation(err); ok {
		// each question's token is kept until the plan is saved: the next question asks for its own
		token := urlsafeToken(24)
		if s.uninstallQuestions == nil {
			s.uninstallQuestions = map[string]resetPrompt{}
		}
		s.uninstallQuestions[question.Kind] = resetPrompt{token, question.Fingerprint}
		return &Planned{Confirm: &Confirmation{Kind: question.Kind, Token: token, Systems: question.Systems,
			Container: question.Container, Model: device.Model, SerialHint: serialHint(serial)}}, nil
	}
	if err != nil {
		return nil, err
	}
	s.uninstallReset, s.uninstallQuestions = nil, nil
	record, err := s.Store.Create(*s.Package, *device, choices, prepared.Plan)
	if err != nil {
		return nil, err
	}
	record.ModelOverride = approval
	directory, _ := s.Store.Directory(record.ID)
	record.DataDirectory = directory
	if err := s.Store.Save(record); err != nil {
		return nil, err
	}
	// the GPT snapshots, and the removal's state with their checksums
	folder := filepath.Join(directory, "uninstall")
	if err := os.MkdirAll(folder, 0o700); err != nil {
		return nil, err
	}
	checksums := map[string]string{}
	for _, f := range prepared.Files {
		path := filepath.Join(folder, f.Name)
		if err := os.WriteFile(path, f.Data, 0o600); err != nil {
			return nil, err
		}
		data, err := os.ReadFile(path)
		if err != nil {
			return nil, err
		}
		checksums[f.Name] = sha(data)
	}
	prepared.Uninstall.Checksums = checksums
	record.Uninstall = prepared.Uninstall
	if err := s.Store.Save(record); err != nil {
		return nil, err
	}
	return &Planned{Record: record}, nil
}

// pendingRemoval is uninstall.pending_removal: this device's unfinished removal, found without a record
// picker. Only removal checkpoints count, never installation history; the disk's exact snapshots and the
// hardware identity must match, so that a stale checkpoint cannot adopt a fresh installation.
func (s *Service) pendingRemoval(client *adb.Client, device probe.Device, header []byte) (*txn.Record, error) {
	var candidates []*txn.Record
	for _, item := range s.Store.List() {
		itemDevice := &item.Device
		if item.Choices.Method == "uninstall" && item.Status != "completed" &&
			effectDone(item, "uninstall-arm") && item.Package.Adapter == s.Package.Adapter &&
			item.Package.Profile == s.Package.Profile && itemDevice.CID == device.CID &&
			itemDevice.Profile == device.Profile && itemDevice.Slot == device.Slot {
			candidates = append(candidates, item)
		}
	}
	if len(candidates) == 0 {
		return nil, nil
	}
	// every installer holds the same storage lock while it writes this checkpoint
	cid := device.CID
	release, err := s.lockDevices(cid)
	if err != nil {
		return nil, err
	}
	defer release()
	inventory := device.Storage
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
		savedStorage := r.Device.Storage
		savedNode, _ := savedStorage.Value("NODE").(string)
		savedDisk, _ := storage.DiskNode(savedNode)
		if savedDisk != disk || savedStorage.Int("DISK_SIZE") != inventory.Int("DISK_SIZE") {
			continue
		}
		after := bytes.Equal(space.First, u.files["after-first"]) && bytes.Equal(space.Last, u.files["after-last"])
		before := bytes.Equal(space.First, u.files["before-first"]) && bytes.Equal(space.Last, u.files["before-last"])
		if !(after && device.Existing != true || before && maintenance) {
			continue
		}
		r.Device.Serial = device.Serial
		r.Package = *s.Package
		r.Uninstall.Recheck = true
		r.Plan.ContinuingRemoval = true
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
func (s *Service) rebindMaintenance(r *txn.Record, serial string, id txn.Package) error {
	if serial == "" || len(serial) > 512 || strings.ContainsRune(serial, 0) {
		return fault.New(fault.Invalid, "Select a connected device / 请选择已连接的设备")
	}
	release, err := s.lockDevices(serial, r.Device.CID)
	if err != nil {
		return err
	}
	defer release()
	root, profileName := id.Path, id.Profile
	client, err := s.Client(root)
	if err != nil {
		return err
	}
	method := r.Choices.Method
	actual, err := probe.Probe(client.For(serial), probe.Package{Path: root, Profile: profileName}, serial, method, method != "expand")
	if err != nil {
		return err
	}
	if actual.Readiness != "ready" {
		return fault.New(fault.Invalid, "Finish Android setup, debugging and root before selecting the new connection / 请先完成 Android 初始化、调试授权和 root，再选择新连接")
	}
	device := &r.Device
	if actual.CID != device.CID || actual.Profile != device.Profile || actual.Slot != device.Slot {
		return fault.New(fault.Recovery, "Selected connection belongs to another device or Android slot / 所选连接并非原设备或 Android 槽位不符")
	}
	r.TransportHistory = append(r.TransportHistory, txn.TransportChange{Serial: device.Serial, ChangedAt: txn.Now()})
	device.Serial = serial
	return s.Store.Save(r)
}
