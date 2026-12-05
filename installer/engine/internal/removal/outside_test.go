package removal

import (
	"encoding/binary"
	"hash/crc32"
	"strings"
	"testing"
)

// bootControl is misc's AOSP boot control with Android in SLOT (its byte ANDROID) and the other slot's
// byte OTHER.
func bootControl(slot string, android, other byte) []byte {
	bc := make([]byte, 32)
	copy(bc, "_"+slot)
	copy(bc[4:], "BCAB")
	bc[8], bc[9] = 1, 2
	current, opposite := 12, 14
	if slot == "b" {
		current, opposite = 14, 12
	}
	bc[current], bc[opposite] = android, other
	binary.LittleEndian.PutUint32(bc[28:], crc32.ChecksumIEEE(bc[:28]))
	return bc
}

// A removal from Android needs Android's slot healthy and the Linux slot not chosen before it: OpenF50's
// lock (the Linux slot successful at a higher priority) is refused with what to do (G9c-3).
func TestAndroidSelectable(t *testing.T) {
	for _, slot := range []string{"a", "b"} {
		if err := AndroidSelectable(bootControl(slot, 0x8f, 0x31), slot); err != nil {
			t.Errorf("%s: Linux slot below Android: %v", slot, err)
		}
		if err := AndroidSelectable(bootControl(slot, 0x8e, 0x1f), slot); err != nil {
			t.Errorf("%s: a trial of the Linux slot with its last try: %v", slot, err)
		}
		// OpenF50's lock: the Linux slot successful at a higher priority than Android's
		locked := AndroidSelectable(bootControl(slot, 0x8e, 0x9f), slot)
		if locked == nil || !strings.Contains(locked.Error(), "switch to Android") {
			t.Errorf("%s: locked Linux slot: %v", slot, locked)
		}
	}
	damaged := bootControl("a", 0x8f, 0x31)
	damaged[20] ^= 1
	if err := AndroidSelectable(damaged, "a"); err == nil || !strings.Contains(err.Error(), "not healthy") {
		t.Errorf("checksum: %v", err)
	}
	unsuccessful := bootControl("a", 0x8f, 0x31)
	unsuccessful[12] = 0x0f
	binary.LittleEndian.PutUint32(unsuccessful[28:], crc32.ChecksumIEEE(unsuccessful[:28]))
	if err := AndroidSelectable(unsuccessful, "a"); err == nil {
		t.Error("Android's slot not marked successful was accepted")
	}
	if err := AndroidSelectable(bootControl("a", 0x8f, 0x31)[:31], "a"); err == nil {
		t.Error("a short read was accepted")
	}
}

// The scan lists the image and its earlier copy, and the card only when the probe found one.
func TestOutsideScript(t *testing.T) {
	plain := OutsideScript("", "")
	if !strings.Contains(plain, "/data/mu300linux/openwrt.ext4 /data/mu300linux/openwrt.ext4.backup") || strings.Contains(plain, "card") {
		t.Errorf("without a card: %s", plain)
	}
	card := OutsideScript("mmcblk1p1", "mmcblk1")
	if !strings.Contains(card, "n=mmcblk1p1;") || !strings.Contains(card, "/sys/class/block/mmcblk1/device/cid") {
		t.Errorf("with a card: %s", card)
	}
}
