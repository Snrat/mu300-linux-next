package txn

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
)

func written(t *testing.T, s *Store, id string) map[string]any {
	t.Helper()
	dir, _ := s.Directory(id)
	data, err := os.ReadFile(filepath.Join(dir, "transaction.json"))
	if err != nil {
		t.Fatal(err)
	}
	var m map[string]any
	if err := json.Unmarshal(data, &m); err != nil {
		t.Fatal(err)
	}
	return m
}

// A record is written as one object: the typed shell beside the operation's data, format 2.
func TestRecordRoundTrip(t *testing.T) {
	s, err := Open(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	r, err := s.Create(Package{Adapter: "mu300"}, Device{Serial: "S1", Readiness: "android_boot"}, Choices{Method: "part"},
		map[string]any{"method": "part"})
	if err != nil {
		t.Fatal(err)
	}
	m := written(t, s, r.ID)
	if m["version"] != float64(2) || m["revision"] != float64(1) || m["status"] != "ready" || m["stage"] != "plan" ||
		m["error"] != nil || m["result"] != nil || m["unsafe"] != false {
		t.Fatalf("written: %v", m)
	}
	if _, present := m["details"]; present {
		t.Error("details written before the first stage")
	}
	ctx := &Context{Store: s, Record: r}
	if err := ctx.Stage("prepare", "running", map[string]any{"tool": "x"}); err != nil {
		t.Fatal(err)
	}
	if _, err := ctx.Effect("write", false, func() (any, error) { return "OK", nil }); err != nil {
		t.Fatal(err)
	}
	if _, err := ctx.Effect("none", true, func() (any, error) { return nil, nil }); err != nil {
		t.Fatal(err)
	}
	r.Data["extra"] = "kept"
	if err := s.Save(r); err != nil {
		t.Fatal(err)
	}
	m = written(t, s, r.ID)
	effects := m["effects"].(map[string]any)
	if done := effects["write"].(map[string]any); done["state"] != "done" || done["result"] != "OK" {
		t.Errorf("done effect: %v", done)
	}
	if none, present := effects["none"].(map[string]any)["result"]; !present || none != nil {
		t.Error("a done effect without a result is written with a null result")
	}
	back, err := s.Load(r.ID)
	if err != nil {
		t.Fatal(err)
	}
	if back.Revision != r.Revision || back.Stage != "prepare" || back.Status != "running" || back.Details["tool"] != "x" ||
		back.StageStartedAt == nil || back.StageFinishedAt != nil || len(back.Completed) != 2 || !back.Done("write") ||
		back.Data["extra"] != "kept" || back.Device.Serial != "S1" {
		t.Errorf("loaded: %+v", back)
	}
	for key := range shell {
		if _, inData := back.Data[key]; inData {
			t.Errorf("shell key %s in Data", key)
		}
	}
	if list := s.List(); len(list) != 1 || list[0].ID != r.ID {
		t.Errorf("list: %v", list)
	}
}

// A started write that is not retry-safe is refused on the next run; a done one is skipped.
func TestLedger(t *testing.T) {
	s, _ := Open(t.TempDir())
	r, _ := s.Create(Package{Adapter: "mu300"}, Device{Serial: "S1", Readiness: "android_boot"}, Choices{Method: "part"}, map[string]any{})
	ctx := &Context{Store: s, Record: r}
	r.Effects["root"] = &Effect{State: "started", Time: Now()}
	if _, err := ctx.Effect("root", false, func() (any, error) { t.Fatal("ran"); return nil, nil }); fault.Of(err) != fault.Recovery {
		t.Errorf("started, not retry-safe: %v", err)
	}
	r.Effects["root"] = &Effect{State: "done", Time: Now(), Result: "R"}
	if got, err := ctx.Effect("root", false, func() (any, error) { t.Fatal("ran"); return nil, nil }); err != nil || got != "R" {
		t.Errorf("done: %v %v", got, err)
	}
	r.CancelRequested = true
	if _, err := ctx.Effect("next", true, func() (any, error) { t.Fatal("ran"); return nil, nil }); fault.Of(err) != fault.Cancelled {
		t.Errorf("cancelled: %v", err)
	}
}

// Records of format 1 (the Python backend's) and damaged shells are not read.
func TestRefused(t *testing.T) {
	s, _ := Open(t.TempDir())
	id := "0123456789abcdef0123456789abcdef"
	dir, _ := s.Directory(id)
	os.MkdirAll(dir, 0o700)
	good := `{"version": 2, "id": "` + id + `", "created": 1, "updated": 2, "revision": 3, "status": "ready", "stage": "plan",
		"completed": [], "effects": {}, "unsafe": false, "cancel_requested": false, "error": null, "result": null,
		"device": {"serial": "S1", "readiness": "android_boot"}, "package": {"adapter": "mu300"}, "choices": {"method": "part"}, "plan": {}}`
	os.WriteFile(filepath.Join(dir, "transaction.json"), []byte(good), 0o600)
	if _, err := s.Load(id); err != nil {
		t.Fatalf("format 2: %v", err)
	}
	for what, text := range map[string]string{
		"format 1":         `{"version": 1, "id": "` + id + `"}`,
		"no revision":      `{"version": 2, "id": "` + id + `", "created": 1, "updated": 2, "status": "ready", "stage": "plan", "completed": [], "effects": {}, "unsafe": false, "cancel_requested": false}`,
		"completed object": `{"version": 2, "id": "` + id + `", "created": 1, "updated": 2, "revision": 1, "status": "ready", "stage": "plan", "completed": {}, "effects": {}, "unsafe": false, "cancel_requested": false}`,
		"other id":         `{"version": 2, "id": "fedcba9876543210fedcba9876543210", "created": 1, "updated": 2, "revision": 1, "status": "ready", "stage": "plan", "completed": [], "effects": {}, "unsafe": false, "cancel_requested": false}`,
		"not json":         `{`,
	} {
		os.WriteFile(filepath.Join(dir, "transaction.json"), []byte(text), 0o600)
		if _, err := s.Load(id); fault.Of(err) != fault.Invalid {
			t.Errorf("%s: %v", what, err)
		}
	}
}
