package txn

import (
	"encoding/json"
	"testing"
)

// A resize writes its keys as the engine reads them back; the reclaimed headers only once there are some.
func TestOnlineShrinkKeys(t *testing.T) {
	j := OnlineShrink{State: "prepared", Front: 34, Tail: 990, Sectors: 1024, OldBlocks: 100, UUID: "u",
		BootID: "b1", OriginalPlan: &Plan{Method: "part"}, Files: map[string]string{"old-last": "2", "old-first": "1"},
		NewSectors: 512, TargetBlocks: 60, GapStart: 600, AndroidBytes: 262144}
	want := `{"state":"prepared","front":34,"tail":990,"sectors":1024,"old_blocks":100,"uuid":"u",` +
		`"boot_id":"b1","original_plan":{"method":"part","target":"","wipe":false,"two_stage":false,"openwrt_bytes":0,` +
		`"android_bytes":0,"grow":false},"files":{"old-first":"1","old-last":"2"},"new_sectors":512,"target_blocks":60,` +
		`"gap_start":600,"android_bytes":262144}`
	if data, _ := json.Marshal(j); string(data) != want {
		t.Errorf("written %s\nwant    %s", data, want)
	}
	if j.CommittedIn() != "b1" {
		t.Error("committed in the planning boot")
	}
	j.CommitBootID, j.ReclaimedHeaders = "b2", map[string]ReclaimedHeader{"640": {SHA256: "s", Kind: "ext4", Bytes: 8192}}
	data, _ := json.Marshal(j)
	var back *OnlineShrink
	if err := strict(data, &back); err != nil || back.CommittedIn() != "b2" || back.ReclaimedHeaders["640"].Kind != "ext4" {
		t.Fatalf("read back %+v %v", back, err)
	}
	var none *OnlineShrink
	var offer *Offer
	if none.Phase() != "" || offer.Awaiting() || !(&Offer{State: "awaiting"}).Awaiting() {
		t.Error("nil state")
	}
}

// A record keeps its resize and its fallback offer typed; a damaged one is refused.
func TestRecordOnlineShrink(t *testing.T) {
	s, _ := Open(t.TempDir())
	r, err := s.Create(Package{Adapter: "mu300"}, readyDevice(), Choices{Method: "part"}, &Plan{Method: "part"})
	if err != nil {
		t.Fatal(err)
	}
	if written := written(t, s, r.ID); written["online_shrink"] != nil || written["online_fallback"] != nil {
		t.Errorf("absent state written: %v", written)
	}
	r.OnlineShrink = &OnlineShrink{State: "started", Files: map[string]string{"old-first": "1"}}
	r.OnlineFallback = &Offer{State: "awaiting", Nonce: "n", Reason: "r"}
	if err := s.Save(r); err != nil {
		t.Fatal(err)
	}
	back, err := s.Load(r.ID)
	if err != nil || back.OnlineShrink.Phase() != "started" || back.OnlineShrink.Files["old-first"] != "1" ||
		!back.OnlineFallback.Awaiting() || back.OnlineFallback.Nonce != "n" {
		t.Fatalf("loaded %+v %+v %v", back.OnlineShrink, back.OnlineFallback, err)
	}
	if _, inData := back.Data["online_shrink"]; inData {
		t.Error("resize in Data")
	}
	for _, damaged := range []map[string]any{
		{"online_shrink": map[string]any{"state": "started", "other": 1}},
		{"online_shrink": map[string]any{"state": "started", "sectors": "1024"}},
		{"online_shrink": map[string]any{"reclaimed_headers": map[string]any{"640": map[string]any{"bytes": "8192"}}}},
		{"online_shrink": []any{}},
		{"online_shrink": map[string]any{"version": 1, "state": "started"}},
		{"online_fallback": map[string]any{"state": "awaiting", "confirmed_at": "now"}},
		{"online_fallback": "awaiting"},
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
