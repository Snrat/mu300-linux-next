package txn

import (
	"encoding/json"
	"strings"
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
)

// The optional parts of a record are absent until they are set; a flag is written only while it is true.
func TestInstallationPartsAbsent(t *testing.T) {
	s, _ := Open(t.TempDir())
	r, err := s.Create(Package{Adapter: "mu300"}, readyDevice(), Choices{Method: "part"}, &Plan{Method: "part"})
	if err != nil {
		t.Fatal(err)
	}
	r.ADBRebootRequested, r.OpenWrtConfirmed = false, false
	r.Secrets = nil
	if err := s.Save(r); err != nil {
		t.Fatal(err)
	}
	m := written(t, s, r.ID)
	for _, key := range []string{"prepared", "hotspot", "secrets", "model_override", "data_directory", "extensions",
		"generic_device", "backup_staging", "openwrt_confirmed", "adb_reboot_requested", "capacity_check",
		"android_capacity_check", "transport_history"} {
		if _, present := m[key]; present {
			t.Errorf("unset %s written", key)
		}
	}
}

// Every part an installation or a removal keeps is read back as it was written.
func TestInstallationParts(t *testing.T) {
	s, _ := Open(t.TempDir())
	r, err := s.Create(Package{Adapter: "mu300"}, readyDevice(), Choices{Method: "part"}, &Plan{Method: "part"})
	if err != nil {
		t.Fatal(err)
	}
	identity := VendorIdentity{StockSHA256: "s", Build: "b", Profile: "mu300"}
	r.Prepared = &Preparation{State: "prepared-request", Serial: "S1", AndroidSlot: "a",
		Storage: omap.Of("NODE", "mmcblk0", "CID", "c", "START", int64(4096)), Target: 10, Need: 20, Token: "t",
		Package: "p", PayloadIdentity: "i", VendorIdentity: &identity}
	r.Hotspot = &Hotspot{Source: "generated", SSID: "", Model: "U30Air", SSIDPattern: "U30Air-<MAC4>"}
	r.Secrets = &Secrets{WifiKey: "abcdefghjkmn"}
	r.ModelOverride = &ModelApproval{Fingerprint: "f", Confirmation: "yes", ConfirmedAt: 1.5}
	r.DataDirectory = "/data/transactions/x"
	r.Extensions = []Extension{{ID: "nikki", Version: "1", ManifestSHA256: "m", File: "/x/nikki.zip", SHA256: "z"}}
	r.GenericDevice = &identity
	r.BackupStaging = "/data/local/tmp/backup"
	r.OpenWrtConfirmed, r.ADBRebootRequested = true, true
	r.CapacityCheck = &CapacityCheck{Device: "/dev/mmcblk0p80", FilesystemBytes: 8, AllocatedBytes: 8, ExpectedBytes: 8,
		Grow: true, Adapter: "mu300", Model: "U30Air", Method: "part", Status: "verified"}
	r.AndroidCapacityCheck = &AndroidCapacityCheck{Source: "/dev/block/dm-5", MappedBytes: 4, FilesystemBytes: 4,
		Filesystem: "f2fs", MappingOverhead: 0, ExpectedMappedBytes: 4}
	r.TransportHistory = []TransportChange{{Serial: "S0", ChangedAt: 2.5}}
	if err := s.Save(r); err != nil {
		t.Fatal(err)
	}
	m := written(t, s, r.ID)
	for key, want := range map[string]string{
		"prepared": `{"state":"prepared-request","serial":"S1","android_slot":"a","storage":{"NODE":"mmcblk0","CID":"c","START":4096},` +
			`"target":10,"need":20,"token":"t","package":"p","payload_identity":"i",` +
			`"vendor_identity":{"stock_sha256":"s","build":"b","profile":"mu300"}}`,
		"hotspot":                `{"source":"generated","ssid":"","model":"U30Air","ssid_pattern":"U30Air-<MAC4>"}`,
		"secrets":                `{"wifi_key":"abcdefghjkmn"}`,
		"model_override":         `{"fingerprint":"f","confirmation":"yes","confirmed_at":1.5}`,
		"extensions":             `[{"id":"nikki","version":"1","manifest_sha256":"m","file":"/x/nikki.zip","sha256":"z"}]`,
		"generic_device":         `{"stock_sha256":"s","build":"b","profile":"mu300"}`,
		"android_capacity_check": `{"source":"/dev/block/dm-5","mapped_bytes":4,"filesystem_bytes":4,"filesystem":"f2fs","mapping_overhead":0,"expected_mapped_bytes":4}`,
		"transport_history":      `[{"serial":"S0","changed_at":2.5}]`,
	} {
		got, _ := json.Marshal(m[key])
		var wanted any
		json.Unmarshal([]byte(want), &wanted)
		if again, _ := json.Marshal(wanted); string(got) != string(again) {
			t.Errorf("%s written %s\nwant %s", key, got, again)
		}
	}
	if m["openwrt_confirmed"] != true || m["adb_reboot_requested"] != true || m["backup_staging"] != "/data/local/tmp/backup" {
		t.Errorf("written: %v", m)
	}
	back, err := s.Load(r.ID)
	if err != nil {
		t.Fatal(err)
	}
	if back.Prepared.Storage.Value("START") != json.Number("4096") || strings.Join(back.Prepared.Storage.Keys(), ",") != "NODE,CID,START" ||
		*back.Prepared.VendorIdentity != identity || *back.GenericDevice != identity || back.Hotspot.SSIDPattern == "" ||
		back.Secrets.WifiKey != "abcdefghjkmn" || back.ModelOverride.ConfirmedAt != 1.5 || back.Extensions[0].File != "/x/nikki.zip" ||
		!back.OpenWrtConfirmed || !back.ADBRebootRequested || back.CapacityCheck.Status != "verified" ||
		back.AndroidCapacityCheck.Filesystem != "f2fs" || back.TransportHistory[0].Serial != "S0" ||
		back.DataDirectory != r.DataDirectory || back.BackupStaging != r.BackupStaging {
		t.Fatalf("loaded %+v", back)
	}
	ctx := &Context{Store: s, Record: back}
	if got := ctx.Sanitize("key abcdefghjkmn"); strings.Contains(got, "abcdefghjkmn") {
		t.Errorf("hotspot password in a log: %s", got)
	}
	if snapshot := Public(back); snapshot["prepared"] != nil || snapshot["secrets"] != nil || snapshot["hotspot"] == nil {
		t.Errorf("public: %v", snapshot)
	}
	for _, damaged := range []map[string]any{
		{"prepared": map[string]any{"state": "installed", "other": 1}},
		{"prepared": map[string]any{"state": "installed", "target": "10"}},
		{"secrets": map[string]any{"wifi_key": 5}},
		{"hotspot": map[string]any{"source": "user", "password": "x"}},
		{"model_override": map[string]any{"fingerprint": "f", "confirmed_at": "now"}},
		{"extensions": []any{map[string]any{"id": "nikki", "group": "proxy"}}},
		{"generic_device": map[string]any{"stock_sha256": "s", "slot": "a"}},
		{"openwrt_confirmed": "yes"},
		{"adb_reboot_requested": 1},
		{"capacity_check": map[string]any{"status": "verified", "grow": "true"}},
		{"transport_history": map[string]any{"serial": "S0"}},
		{"data_directory": 5},
	} {
		m := written(t, s, r.ID)
		for k, v := range damaged {
			m[k] = v
		}
		data, _ := json.Marshal(m)
		if _, err := Decode(data); err == nil {
			t.Errorf("%v: read", damaged)
		}
	}
}
