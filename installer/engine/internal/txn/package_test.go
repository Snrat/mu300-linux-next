package txn

import (
	"encoding/json"
	"strings"
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
)

// The record keeps the package's identity typed: a bundle's product with its device and signer, a generic
// boot payload's descriptor; an unsigned or extracted package writes no signer (D37).
func TestRecordPackage(t *testing.T) {
	s, _ := Open(t.TempDir())
	id := Package{Adapter: "mu300", Profile: "u30air", Layout: "mu300root-container", Kernel: "6.18.54", Name: "p",
		Path: "/p", Payloads: map[string]string{"a": "00"}, Protocol: 1, ReleaseVersion: "fusion-1.2.0",
		SelectionSerial: "S1", BootPayload: &BootPayload{Format: 1, Path: "payload/boot-components.bin"}}
	r, err := s.Create(id, Device{Serial: "S1", Readiness: "android_boot"}, Choices{Method: "part"}, map[string]any{})
	if err != nil {
		t.Fatal(err)
	}
	data, _ := json.Marshal(r)
	want := `"package":{"adapter":"mu300","boot_payload":{"format":1,"path":"payload/boot-components.bin"},"kernel":"6.18.54",` +
		`"layout":"mu300root-container","name":"p","path":"/p","payloads":{"a":"00"},"profile":"u30air","protocol":1,` +
		`"release_version":"fusion-1.2.0","selection_serial":"S1"}`
	if !strings.Contains(string(data), want) {
		t.Errorf("written: %s", data)
	}
	back, err := s.Load(r.ID)
	if err != nil || !back.Package.Generic() || back.Package.Payloads["a"] != "00" || back.Package.SelectionSerial != "S1" ||
		back.Package.Signer != "" {
		t.Fatalf("loaded: %+v %v", back, err)
	}
	if _, inData := back.Data["package"]; inData {
		t.Error("package in Data")
	}
}

// A record's package decodes strictly; the null signer an earlier record wrote reads as none.
func TestDecodePackage(t *testing.T) {
	id, err := DecodePackage(decoded(t, `{"adapter": "mu300", "profile": "f50", "protocol": 1, "signer": null,
		"payloads": {"x": "11"}}`))
	if err != nil || id.Profile != "f50" || id.Signer != "" || id.Generic() {
		t.Fatalf("%+v %v", id, err)
	}
	for _, text := range []string{
		`{"profile": "f50"}`,
		`{"adapter": "mu300", "extra": 1}`,
		`{"adapter": "mu300", "protocol": "1"}`,
		`{"adapter": "mu300", "payloads": {"x": 1}}`,
		`{"adapter": "mu300", "boot_payload": {"format": 1, "path": "x", "member": "y"}}`,
	} {
		if _, err := DecodePackage(decoded(t, text)); fault.Of(err) != fault.Invalid {
			t.Errorf("%s: %v", text, err)
		}
	}
	if _, err := DecodePackage("mu300"); fault.Of(err) != fault.Invalid {
		t.Errorf("not an object: %v", err)
	}
}
