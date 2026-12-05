package txn

import (
	"encoding/json"
	"strings"
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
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
		Storage: preparedStorage(), Target: 10, Need: 20, Token: "t",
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
	if back.Prepared.Storage.Int("START") != 4096 || strings.Join(back.Prepared.Storage.Keys(), ",") != "NODE,CID,START" ||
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

// An installation proof writes its source and systems, and its optional parts only when they are there; a
// removal holding a proof with an unknown key or a value of another type is a damaged record. Systems
// other than OpenWrt are the ones a removal erases only with the user's ERASE.
func TestInstallationProof(t *testing.T) {
	proof := &InstallationProof{Version: 2, Source: "upstream", BootHeaderSHA256: "b", RamdiskSHA256: "r",
		SuperblockSHA256: "s", Markers: map[string]string{"openwrt/etc/openwrt_release": "o", ".mu300/boot-os": "m"},
		Systems: []SystemProof{{Directory: "/openwrt", Name: "OpenWrt", ID: "openwrt", Version: "25.12.6",
			File: "etc/openwrt_release", SHA256: "o"}}}
	want := `{"version":2,"source":"upstream","boot_header_sha256":"b","ramdisk_sha256":"r","superblock_sha256":"s",` +
		`"markers":{".mu300/boot-os":"m","openwrt/etc/openwrt_release":"o"},"systems":[{"directory":"/openwrt",` +
		`"name":"OpenWrt","id":"openwrt","version":"25.12.6","file":"etc/openwrt_release","sha256":"o"}]}`
	if data, _ := json.Marshal(proof); string(data) != want {
		t.Errorf("written %s\nwant    %s", data, want)
	}
	if others := proof.Others(); len(others) != 0 {
		t.Errorf("others %v", others)
	}
	ubuntu := SystemProof{Directory: "/ubuntu", Name: "Ubuntu", ID: "ubuntu", Version: "24.04", File: "usr/lib/os-release", SHA256: "u"}
	withUbuntu := *proof
	withUbuntu.Systems = append(append([]SystemProof{}, proof.Systems...), ubuntu, SystemProof{Directory: "/", Name: "Other"})
	if others := withUbuntu.Others(); len(others) != 2 || others[0] != ubuntu || others[1].Directory != "/" {
		t.Errorf("others %v", others)
	}
	proof.Maintenance, proof.UpstreamOS, proof.RegionHeaderSHA256 = true, "openwrt-luci", "h"
	if data, _ := json.Marshal(proof); !strings.HasSuffix(string(data), `"maintenance":true,"upstream_os":"openwrt-luci","region_header_sha256":"h"}`) {
		t.Errorf("optional parts: %s", data)
	}
	s, _ := Open(t.TempDir())
	r, err := s.Create(Package{Adapter: "mu300"}, readyDevice(), Choices{Method: "uninstall"}, &Plan{Method: "uninstall"})
	if err != nil {
		t.Fatal(err)
	}
	r.Uninstall = &Uninstall{Action: "gap", Volume: &Volume{}, Nodes: map[string]string{}, InstallationEvidence: proof}
	if err := s.Save(r); err != nil {
		t.Fatal(err)
	}
	if back, err := s.Load(r.ID); err != nil || back.Uninstall.InstallationEvidence.Markers[".mu300/boot-os"] != "m" ||
		!back.Uninstall.InstallationEvidence.Maintenance {
		t.Fatalf("loaded %v", err)
	}
	for _, evidence := range []map[string]any{{"version": 2, "markers": map[string]any{"a": 5}},
		{"version": 2, "partition": "mmcblk0p76"}, {"version": "2"}, {"version": 2, "systems": []any{map[string]any{"os": "x"}}},
		{"version": 2, "systems": "openwrt"}} {
		m := written(t, s, r.ID)
		m["uninstall"].(map[string]any)["installation_evidence"] = evidence
		data, _ := json.Marshal(m)
		if _, err := Decode(data); err == nil {
			t.Errorf("%v: read", evidence)
		}
	}
}

// preparedStorage is the inventory a preparation keeps in the tests.
func preparedStorage() storage.Inventory {
	inventory := storage.NewInventory()
	inventory.SetText("NODE", "mmcblk0")
	inventory.SetText("CID", "c")
	inventory.SetInt("START", 4096)
	return inventory
}
