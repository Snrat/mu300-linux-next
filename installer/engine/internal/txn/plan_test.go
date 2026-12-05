package txn

import (
	"encoding/json"
	"strings"
	"testing"
)

// A plan writes the keys of its kind: the pointer fields also as zero (a removal that reclaims nothing),
// the plain optional ones only when set.
func TestPlanKeys(t *testing.T) {
	for _, c := range []struct {
		plan Plan
		want string
	}{
		{Plan{Method: "part", Target: "GPT unallocated space", OpenWrtBytes: 4, AndroidBytes: 8, Grow: true, DataImpact: "part",
			GapStart: Ref(int64(2048))},
			`{"method":"part","target":"GPT unallocated space","wipe":false,"two_stage":false,"openwrt_bytes":4,` +
				`"android_bytes":8,"grow":true,"data_impact":"part","gap_start":2048}`},
		{Plan{Method: "uninstall", Target: "mmcblk0p76", TwoStage: true, Offline: Ref(true), DataAction: "keep",
			PreservationError: Ref(""), PreviousAndroidBytes: Ref(int64(8)), ReclaimedBytes: Ref(int64(0)),
			LayoutSource: "device", ReleasedUnallocatedBytes: Ref(int64(0))},
			`{"method":"uninstall","target":"mmcblk0p76","wipe":false,"two_stage":true,"openwrt_bytes":0,"android_bytes":0,` +
				`"grow":false,"offline":true,"data_action":"keep","preservation_error":"","previous_android_bytes":8,` +
				`"reclaimed_bytes":0,"layout_source":"device","released_unallocated_bytes":0}`},
		{Plan{Method: "expand", Offline: Ref(false), Space: &Space{Gaps: []SpaceGap{}, UserdataNode: "mmcblk0p75"}},
			`{"method":"expand","target":"","wipe":false,"two_stage":false,"openwrt_bytes":0,"android_bytes":0,"grow":false,` +
				`"offline":false,"space":{"disk_bytes":0,"userdata_bytes":0,"unallocated_bytes":0,"recoverable_bytes":0,` +
				`"gaps":[],"userdata_node":"mmcblk0p75","storage_kind":""}}`},
	} {
		data, err := json.Marshal(c.plan)
		if err != nil || string(data) != c.want {
			t.Errorf("written %s %v\nwant    %s", data, err, c.want)
		}
		back, err := decodePlan(data)
		if err != nil {
			t.Fatal(err)
		}
		if again, _ := json.Marshal(back); string(again) != c.want {
			t.Errorf("read back: %s", again)
		}
	}
}

// A record without a plan writes {} and reads it back as none; a plan with an unknown key is refused.
func TestRecordPlan(t *testing.T) {
	s, _ := Open(t.TempDir())
	r, err := s.Create(Package{Adapter: "mu300"}, Device{Serial: "S1", Readiness: "android_boot"}, Choices{Method: "backup"}, nil)
	if err != nil {
		t.Fatal(err)
	}
	if plan := written(t, s, r.ID)["plan"].(map[string]any); len(plan) != 0 {
		t.Errorf("no plan written as %v", plan)
	}
	back, err := s.Load(r.ID)
	if err != nil || back.Plan != nil {
		t.Fatalf("no plan read as %+v %v", back.Plan, err)
	}
	back.Plan = &Plan{Method: "tf", Target: "/dev/block/mmcblk1p1", TargetIdentity: &TFIdentity{CID: "c", Sectors: 1, Start: "0"}}
	if err := s.Save(back); err != nil {
		t.Fatal(err)
	}
	if again, err := s.Load(r.ID); err != nil || again.Plan.TargetIdentity.CID != "c" {
		t.Fatalf("plan: %+v %v", again, err)
	}
	for _, text := range []string{`{"method": "uninstall", "source_transaction": null}`, `{"method": "part", "wipe": "no"}`,
		`{"method": "part", "gap_start": "1"}`, `[]`} {
		if _, err := decodePlan(json.RawMessage(text)); err == nil {
			t.Errorf("%s: read", text)
		}
	}
	if strings.Contains(string(mustJSON(t, back)), "source_transaction") {
		t.Error("source_transaction written")
	}
}

func mustJSON(t *testing.T, v any) []byte {
	t.Helper()
	data, err := json.Marshal(v)
	if err != nil {
		t.Fatal(err)
	}
	return data
}
