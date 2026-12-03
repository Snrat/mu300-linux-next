package service

import (
	"os"
	"path/filepath"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/probe"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/removal"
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
		record["model_override"] = approval
	}
	directory, _ := s.Store.Directory(record["id"].(string))
	record["data_directory"] = directory
	record["secrets"] = map[string]any{"wifi_key": HotspotKey()}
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
	record["uninstall"] = plain(prepared.Metadata)
	if err := s.Store.Save(record); err != nil {
		return nil, err
	}
	return txn.Public(record), nil
}
