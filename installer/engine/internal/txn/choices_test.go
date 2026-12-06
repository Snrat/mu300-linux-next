package txn

import (
	"encoding/json"
	"strings"
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
)

func decoded(t *testing.T, text string) map[string]any {
	t.Helper()
	d := json.NewDecoder(strings.NewReader(text))
	d.UseNumber()
	var m map[string]any
	if err := d.Decode(&m); err != nil {
		t.Fatal(err)
	}
	return m
}

// Every choice has a type; an unknown key or a value of another type is refused (D36).
func TestParseChoices(t *testing.T) {
	c, err := ParseChoices(decoded(t, `{"method": "part", "size_gib": 2.5, "wipe": true, "grow": false, "apn": "cmnet",
		"hotspot_ssid": "AP", "host": "10.0.0.1", "shrink_strategy": "format", "repair_boot": false,
		"extensions": ["a.zip"], "allow_unsigned_extensions": true, "extension_ids": ["proxy-a", "tool_2"]}`))
	if err != nil || c.Method != "part" || c.Size() != 2.5 || !c.Wipe || c.Grows() || c.APN != "cmnet" || c.HotspotSSID != "AP" ||
		c.Host != "10.0.0.1" || c.ShrinkStrategy != "format" || c.RepairBoot || len(c.Extensions) != 1 || !c.AllowUnsignedExtensions ||
		strings.Join(c.ExtensionIDs, ",") != "proxy-a,tool_2" {
		t.Fatalf("%+v %v", c, err)
	}
	if err := c.Check(); err != nil {
		t.Fatal(err)
	}
	if err := (Choices{Method: "part", ExtensionIDs: []string{"a", "a"}}).Check(); err == nil {
		t.Error("an id twice")
	}
	if c, err := ParseChoices(decoded(t, `{"method": "tf"}`)); err != nil || c.Size() != 4 || !c.Grows() || c.EraseCard != nil {
		t.Fatalf("defaults: %+v %v", c, err)
	}
	// a removal's decision about the TF card, kept also when it is false (G9c-3)
	if c, err := ParseChoices(decoded(t, `{"method": "uninstall", "erase_card": false}`)); err != nil || c.EraseCard == nil || *c.EraseCard {
		t.Fatalf("erase_card: %+v %v", c, err)
	}
	for text, want := range map[string]string{
		`{"size_gib": 4}`:                                        "'method'",
		`{"method": 5}`:                                          "method must be text",
		`{"method": "part", "size_gib": "4"}`:                    "Size must be a positive number",
		`{"method": "part", "size_gib": 0}`:                      "Size must be a positive number",
		`{"method": "part", "size_gib": -1}`:                     "Size must be a positive number",
		`{"method": "part", "size_gib": 1e400}`:                  "Size must be a positive number",
		`{"method": "part", "wipe": 1}`:                          "wipe must be true or false",
		`{"method": "part", "grow": "no"}`:                       "grow must be true or false",
		`{"method": "boot", "repair_boot": null}`:                "repair_boot must be true or false",
		`{"method": "part", "apn": 5}`:                           "apn must be text",
		`{"method": "part", "extensions": "a.zip"}`:              "extensions must list",
		`{"method": "part", "allow_unsigned_extensions": false}`: "accepts only true",
		`{"method": "part", "extension_ids": "a"}`:               "extension_ids must list different extension ids",
		`{"method": "part", "extension_ids": [1]}`:               "extension_ids must list different extension ids",
		`{"method": "part", "extension_ids": ["A"]}`:             "extension_ids must list different extension ids",
		`{"method": "part", "extension_ids": ["a", "a"]}`:        "extension_ids must list different extension ids",
		`{"method": "part", "extension_ids": [""]}`:              "extension_ids must list different extension ids",
		`{"method": "part", "reset_android": true}`:              "Unknown choice / 未知的选项: reset_android",
		`{"method": "uninstall", "erase_card": "yes"}`:           "erase_card must be true or false",
		`{"method": "tf", "erase_card": true}`:                   "erase_card applies to a removal only",
	} {
		_, err := ParseChoices(decoded(t, text))
		if err == nil || !strings.Contains(err.Error(), want) {
			t.Errorf("%s: %v", text, err)
		}
	}
	if _, err := ParseChoices([]any{}); fault.Of(err) != fault.Attribute {
		t.Errorf("not an object: %v", err)
	}
}

// The record writes the choices as given: an unchosen option left out, grow's explicit false and the
// size's text kept; a record whose choices do not parse is not read.
func TestRecordChoices(t *testing.T) {
	s, _ := Open(t.TempDir())
	off := false
	r, err := s.Create(Package{Adapter: "mu300"}, Device{Serial: "S1", Readiness: "android_boot"}, Choices{Method: "part", SizeGiB: "4.0", Grow: &off}, nil)
	if err != nil {
		t.Fatal(err)
	}
	choices := written(t, s, r.ID)["choices"].(map[string]any)
	if len(choices) != 3 || choices["method"] != "part" || choices["size_gib"] != 4.0 || choices["grow"] != false {
		t.Fatalf("written: %v", choices)
	}
	data, _ := json.Marshal(r)
	if !strings.Contains(string(data), `"choices":{"grow":false,"method":"part","size_gib":4.0}`) {
		t.Errorf("text: %s", data)
	}
	back, err := s.Load(r.ID)
	if err != nil || back.Choices.Size() != 4 || back.Choices.Grows() || back.Choices.SizeGiB != "4.0" {
		t.Fatalf("loaded: %+v %v", back, err)
	}
	dir, _ := s.Directory(r.ID)
	m := written(t, s, r.ID)
	m["choices"] = map[string]any{"method": "part", "other": 1}
	data, _ = json.Marshal(m)
	if err := AtomicJSON(dir+"/transaction.json", json.RawMessage(data)); err != nil {
		t.Fatal(err)
	}
	if _, err := s.Load(r.ID); fault.Of(err) != fault.Invalid {
		t.Errorf("unknown choice: %v", err)
	}
	if len(s.List()) != 0 {
		t.Error("listed")
	}
}
