package txn

import (
	"encoding/json"
	"strings"
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gpt"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/profile"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
)

func readyDevice() Device {
	inventory := storage.NewInventory()
	inventory.Set("NODE", "mmcblk0p75")
	inventory.Set("CID", "c1")
	inventory.Set("START", int64(2048))
	inventory.Set("SIZE", int64(4096))
	return Device{Serial: "S1", Listed: true, Model: "U30Air", Board: "U30Air", System: "Android", Slot: "_a", Root: true,
		Readiness: "ready", BootID: "b1", Platform: "ums9230", Profile: "mu300-family", CID: "c1", Storage: inventory,
		EncryptionState: "unencrypted", UserdataBytes: 4096 * 512, FreeBytes: 1024}
}

// Each stage of the probe writes its own keys, in the order the probe learns them.
func TestDeviceStages(t *testing.T) {
	for _, c := range []struct {
		device Device
		want   string
	}{
		{Device{Serial: "S1", Readiness: "debug_authorization"}, `{"serial":"S1","readiness":"debug_authorization"}`},
		{Device{Serial: "S1", Listed: true, Model: "M", Board: "B", System: "Android", Slot: "_b", Readiness: "android_setup",
			BootID: "b"}, `{"serial":"S1","model":"M","board":"B","system":"Android","slot":"_b","root":false,` +
			`"readiness":"android_setup","boot_id":"b"}`},
		{readyDevice(), `{"serial":"S1","model":"U30Air","board":"U30Air","system":"Android","slot":"_a","root":true,` +
			`"readiness":"ready","boot_id":"b1","platform":"ums9230","profile":"mu300-family","cid":"c1",` +
			`"storage":{"NODE":"mmcblk0p75","CID":"c1","START":2048,"SIZE":4096},"encrypted":false,` +
			`"encryption_state":"unencrypted","encryption_type":"","existing":false,"tf":null,"userdata_bytes":2097152,` +
			`"free_bytes":1024}`},
	} {
		data, err := json.Marshal(c.device)
		if err != nil || string(data) != c.want {
			t.Errorf("written %s %v\nwant    %s", data, err, c.want)
		}
		var back Device
		if err := json.Unmarshal(data, &back); err != nil {
			t.Fatal(err)
		}
		again, _ := json.Marshal(back)
		if string(again) != c.want {
			t.Errorf("read back: %s", again)
		}
	}
	d := readyDevice()
	board := "U30Air"
	d.ModelMismatch = &profile.Warning{ExpectedProfile: "mu300-family", ExpectedModels: []string{"U30Air"},
		ExpectedBoard: &board, ActualModel: "X"}
	d.TF, d.TFBytes, d.TFIdentity = "/dev/block/mmcblk1p1", 1024, &TFIdentity{CID: "t", Sectors: 2, Start: "0"}
	d.GPT = &gpt.Space{SectorSize: 512, Parts: []gpt.Part{}, Empty: []int{3}}
	d.Space = omap.Of("disk_bytes", json.Number("10"), "gaps", []any{omap.Of("start", json.Number("1"))})
	d.OnlineShrink = &OnlineEligibility{Available: true, Volume: &Volume{Source: "/dev/block/dm-5", Filesystem: "f2fs"},
		Blocks: 100, SectionBlocks: 512, UUID: "u"}
	data, _ := json.Marshal(d)
	order := []string{`"profile"`, `"model_mismatch"`, `"cid"`, `"tf":"/dev/block/mmcblk1p1"`, `"free_bytes"`, `"tf_bytes"`,
		`"tf_identity":{"cid":"t","sectors":2,"start":"0"}`, `"gpt"`, `"space":{"disk_bytes":10,"gaps":[{"start":1}]}`,
		`"online_shrink"`}
	at := 0
	for _, key := range order {
		i := strings.Index(string(data[at:]), key)
		if i < 0 {
			t.Fatalf("%s not after %d in %s", key, at, data)
		}
		at += i
	}
	var back Device
	if err := json.Unmarshal(data, &back); err != nil {
		t.Fatal(err)
	}
	if again, _ := json.Marshal(back); string(again) != string(data) {
		t.Errorf("read back:\n%s\n%s", again, data)
	}
	if back.Storage.Int("START") != 2048 || back.ModelMismatch == nil || *back.ModelMismatch.ExpectedBoard != "U30Air" {
		t.Errorf("typed: %+v", back)
	}
}

// A record keeps its device typed: saved and loaded again, the storage keeps its order and integers.
func TestRecordDevice(t *testing.T) {
	s, _ := Open(t.TempDir())
	r, err := s.Create(Package{Adapter: "mu300"}, readyDevice(), Choices{Method: "part"}, nil)
	if err != nil {
		t.Fatal(err)
	}
	for range 2 {
		if r, err = s.Load(r.ID); err != nil {
			t.Fatal(err)
		}
		if err := s.Save(r); err != nil {
			t.Fatal(err)
		}
	}
	if keys := r.Device.Storage.Keys(); strings.Join(keys, ",") != "NODE,CID,START,SIZE" || r.Device.Storage.Int("SIZE") != 4096 {
		t.Errorf("storage: %v", keys)
	}
}

// A device that does not read back exactly is refused.
func TestDecodeDevice(t *testing.T) {
	for _, text := range []string{
		`{"readiness": "ready"}`,
		`{"serial": "S1"}`,
		`{"serial": "S1", "readiness": "ready", "other": 1}`,
		`{"serial": "S1", "readiness": "ready", "root": "yes"}`,
		`{"serial": "S1", "readiness": "ready", "userdata_bytes": 1.5}`,
		`{"serial": "S1", "readiness": "ready", "storage": {"SIZE": 1.5}}`,
		`{"serial": "S1", "readiness": "ready", "tf_identity": {"cid": "t", "extra": 1}}`,
		`{"serial": "S1", "readiness": "ready", "gpt": []}`,
		`[]`,
	} {
		var d Device
		if err := json.Unmarshal([]byte(text), &d); err == nil {
			t.Errorf("%s: read", text)
		}
	}
}
