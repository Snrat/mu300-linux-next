package txn

import (
	"encoding/json"
	"strings"
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
)

// A removal writes its plan's evidence and its progress in one object; the shared snapshots and growth
// keys sit beside the others, and progress keys only once they are set.
func TestUninstallKeys(t *testing.T) {
	u := Uninstall{Action: "grow-android-f2fs", Snapshots: Snapshots{Total: 1024, Front: 34, Tail: 990,
		Checksums: map[string]string{"before-first": "b"}}, RootStart: 600, RootSize: 200,
		Nodes: map[string]string{"userdata": "mmcblk0p75"}, Volume: omap.Of("uuid", "u", "filesystem_bytes", int64(8)),
		ToolHashes: map[string]string{}}
	want := `{"action":"grow-android-f2fs","reset_authorized":false,"total":1024,"front":34,"tail":990,` +
		`"checksums":{"before-first":"b"},"root_start":600,"root_size":200,"nodes":{"userdata":"mmcblk0p75"},` +
		`"volume":{"uuid":"u","filesystem_bytes":8},"tool_hashes":{}}`
	if data, _ := json.Marshal(u); string(data) != want {
		t.Errorf("written %s\nwant    %s", data, want)
	}
	if u.Region() {
		t.Error("a partition removal is not a region")
	}
	u.RootLayout, u.Armed, u.AndroidSHA256, u.WaitBootID = "upstream", true, "a", "b2"
	u.AndroidGrowth = &AndroidGrowth{Container: "boot", SourceSHA256: "s", SHA256: "p"}
	data, _ := json.Marshal(u)
	for _, key := range []string{`"root_layout":"upstream"`, `"armed":true`, `"android_sha256":"a"`, `"wait_boot_id":"b2"`,
		`"android_growth":{"container":"boot","source_sha256":"s","sha256":"p"}`} {
		if !strings.Contains(string(data), key) {
			t.Errorf("%s not in %s", key, data)
		}
	}
	var back *Uninstall
	if err := strict(data, &back); err != nil || !back.Region() || back.Volume.Value("filesystem_bytes") != json.Number("8") ||
		back.AndroidGrowth.SHA256 != "p" || back.Front != 34 {
		t.Fatalf("read back %+v %v", back, err)
	}
}

// An expansion keeps its reset offer inside its own state; a confirmed offer notes when.
func TestExpandKeys(t *testing.T) {
	x := &Expand{Action: "grow-online-ext4", Snapshots: Snapshots{Total: 10}, UserdataStart: 5, MappingOverhead: 0,
		BCBSHA256: "c", Volume: omap.New(), ToolHashes: map[string]string{"tools/x": "h"}}
	if x.Offer().Awaiting() || (*Expand)(nil).Offer() != nil {
		t.Error("no offer")
	}
	x.Committed, x.ResetOffer = true, &Offer{State: "confirmed", Nonce: "n", Reason: "r", ConfirmedAt: Ref(1.5)}
	data, _ := json.Marshal(x)
	for _, key := range []string{`"mapping_overhead":0`, `"committed":true`,
		`"reset_offer":{"state":"confirmed","nonce":"n","reason":"r","confirmed_at":1.5}`} {
		if !strings.Contains(string(data), key) {
			t.Errorf("%s not in %s", key, data)
		}
	}
	if strings.Contains(string(data), "reset_armed") || strings.Contains(string(data), "android_growth") {
		t.Errorf("unset progress written: %s", data)
	}
}

// A record keeps a removal's and an expansion's state typed; an old flat key or a nested format version is
// a damaged record.
func TestRecordRemoval(t *testing.T) {
	s, _ := Open(t.TempDir())
	r, err := s.Create(Package{Adapter: "mu300"}, readyDevice(), Choices{Method: "uninstall"}, &Plan{Method: "uninstall"})
	if err != nil {
		t.Fatal(err)
	}
	if m := written(t, s, r.ID); m["uninstall"] != nil || m["expand"] != nil {
		t.Errorf("absent state written: %v", m)
	}
	r.Uninstall = &Uninstall{Action: "gap", Volume: omap.Of("filesystem", "f2fs"), Nodes: map[string]string{}}
	r.Uninstall.Recheck = true
	r.Expand = &Expand{Action: "reset", ResetOffer: &Offer{State: "awaiting", Nonce: "n"}}
	if err := s.Save(r); err != nil {
		t.Fatal(err)
	}
	back, err := s.Load(r.ID)
	if err != nil || !back.Uninstall.Recheck || back.Uninstall.Volume.Value("filesystem") != "f2fs" ||
		!back.Expand.Offer().Awaiting() {
		t.Fatalf("loaded %+v %+v %v", back.Uninstall, back.Expand, err)
	}
	for _, key := range []string{"uninstall", "expand"} {
		if _, inData := back.Data[key]; inData {
			t.Errorf("%s in Data", key)
		}
	}
	for _, damaged := range []map[string]any{
		{"uninstall": map[string]any{"version": 3, "action": "gap"}},
		{"uninstall": map[string]any{"action": "gap", "armed": "yes"}},
		{"uninstall": map[string]any{"action": "gap", "android_growth": map[string]any{"attempted": true}}},
		{"expand": map[string]any{"version": 1, "action": "reset"}},
		{"expand": map[string]any{"action": "reset", "mapping_overhead": 1.5}},
		{"expand": map[string]any{"action": "reset", "reset_offer": map[string]any{"state": "awaiting", "other": 1}}},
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
