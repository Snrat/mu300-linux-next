package txn

import (
	"encoding/json"
	"strings"
	"testing"
)

// A volume writes all six keys, its growth evidence only when there is one; the online eligibility writes
// the reason when it is unavailable and the volume and geometry when it is available.
func TestVolumeKeys(t *testing.T) {
	v := &Volume{Source: "/dev/block/dm-5", MappedBytes: 8, FilesystemBytes: 7, Filesystem: "f2fs", UUID: "u"}
	want := `{"source":"/dev/block/dm-5","mapped_bytes":8,"filesystem_bytes":7,"filesystem":"f2fs","uuid":"u","mapping_overhead":0}`
	if data, _ := json.Marshal(v); string(data) != want {
		t.Errorf("written %s\nwant    %s", data, want)
	}
	v.AndroidGrowth = &GrowthProof{Version: 1, Slave: "mmcblk0p75", Manager: "/system/bin/vold", ManagerSHA256: "m", ResizerSHA256: "r"}
	if data, _ := json.Marshal(v); !strings.HasSuffix(string(data), `"android_growth":{"version":1,"slave":"mmcblk0p75",`+
		`"manager":"/system/bin/vold","manager_sha256":"m","resizer_sha256":"r"}}`) {
		t.Errorf("growth: %s", data)
	}
	other := *v.AndroidGrowth
	if !SameGrowth(v.AndroidGrowth, &other) || SameGrowth(v.AndroidGrowth, nil) || !SameGrowth(nil, nil) {
		t.Error("same growth")
	}
	other.MappingKind = "raw"
	if SameGrowth(v.AndroidGrowth, &other) {
		t.Error("a raw mapping is other evidence")
	}
	for e, want := range map[*OnlineEligibility]string{
		{Reason: "encrypted"}: `{"available":false,"reason":"encrypted"}`,
		{Available: true, Volume: &Volume{UUID: "u"}, Blocks: 100, SectionBlocks: 512, UUID: "u"}: `{"available":true,"volume":` +
			`{"source":"","mapped_bytes":0,"filesystem_bytes":0,"filesystem":"","uuid":"u","mapping_overhead":0},` +
			`"blocks":100,"section_blocks":512,"uuid":"u"}`,
	} {
		if data, _ := json.Marshal(e); string(data) != want {
			t.Errorf("written %s\nwant    %s", data, want)
		}
	}
}

// A record's volume and a device's online eligibility are read strictly: an unknown key or a value of
// another type makes the record damaged.
func TestRecordVolumeStrict(t *testing.T) {
	s, _ := Open(t.TempDir())
	r, err := s.Create(Package{Adapter: "mu300"}, readyDevice(), Choices{Method: "uninstall"}, &Plan{Method: "uninstall"})
	if err != nil {
		t.Fatal(err)
	}
	r.Uninstall = &Uninstall{Action: "gap", Volume: &Volume{Filesystem: "unknown"}, Nodes: map[string]string{}}
	if err := s.Save(r); err != nil {
		t.Fatal(err)
	}
	if back, err := s.Load(r.ID); err != nil || back.Uninstall.Volume.Filesystem != "unknown" {
		t.Fatalf("loaded %v", err)
	}
	for _, damaged := range []map[string]any{
		{"uninstall": map[string]any{"action": "gap", "volume": map[string]any{"filesystem": "f2fs", "label": "x"}}},
		{"uninstall": map[string]any{"action": "gap", "volume": map[string]any{"mapped_bytes": "8"}}},
		{"uninstall": map[string]any{"action": "gap", "volume": map[string]any{"android_growth": map[string]any{"version": "1"}}}},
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
	device := map[string]any{"serial": "S1", "readiness": "ready", "online_shrink": map[string]any{"available": true, "extra": 1}}
	data, _ := json.Marshal(device)
	var d Device
	if err := json.Unmarshal(data, &d); err == nil {
		t.Error("an online eligibility with an unknown key was read")
	}
}
