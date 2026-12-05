package txn

import (
	"encoding/json"
	"testing"
)

// A boot check writes the native containers and the trial's partitions only on a native device; a plan
// holding one with an unknown key, or a space whose gap has one, is not read.
func TestBootCheckAndSpace(t *testing.T) {
	plain := &BootCheck{Version: 1, Target: "/dev/block/by-name/boot_b", Slot: "b", AndroidSlot: "a", BeforeSHA256: "s"}
	want := `{"version":1,"required":false,"target":"/dev/block/by-name/boot_b","slot":"b","android_slot":"a","before_sha256":"s"}`
	if data, _ := json.Marshal(plain); string(data) != want {
		t.Errorf("written %s\nwant    %s", data, want)
	}
	native := *plain
	native.NativeBefore = &NativeBoot{VendorBoot: "v", InitBoot: "i", DTBO: "d"}
	native.Targets = []string{"boot_b", "vendor_boot_b", "init_boot_b", "dtbo_b"}
	data, _ := json.Marshal(&native)
	if want := want[:len(want)-1] + `,"native_before":{"vendor_boot":"v","init_boot":"i","dtbo":"d"},` +
		`"targets":["boot_b","vendor_boot_b","init_boot_b","dtbo_b"]}`; string(data) != want {
		t.Errorf("native %s\nwant   %s", data, want)
	}
	back, err := decodePlan([]byte(`{"method":"boot","boot_check":` + string(data) + `}`))
	if err != nil || back.BootCheck.NativeBefore.DTBO != "d" || back.BootCheck.Targets[3] != "dtbo_b" {
		t.Fatalf("read back %+v %v", back, err)
	}
	for _, text := range []string{
		`{"method":"boot","boot_check":{"version":1,"repair":true}}`,
		`{"method":"boot","boot_check":{"version":"1"}}`,
		`{"method":"expand","space":{"gaps":[{"start":1,"label":"x"}]}}`,
	} {
		if _, err := decodePlan([]byte(text)); err == nil {
			t.Errorf("%s: read", text)
		}
	}
}
