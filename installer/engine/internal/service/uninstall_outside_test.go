package service

import (
	"crypto/sha256"
	"encoding/hex"
	"strings"
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

var linuxSum = strings.Repeat("a", 64)

// A record's root outside the partition table is only one a plan could have made: the image with at most
// its earlier copy, or a card's node with its identity; nothing else is deleted or erased (G9c-3). The card's
// number is not fixed (on UFS devices the card is mmcblk0): the run compares it with the card the probe finds.
func TestCheckOutside(t *testing.T) {
	card := &txn.TFIdentity{CID: "0123", Sectors: 16775168, Start: "2048"}
	good := []txn.OutsideRemoval{
		{Outside: txn.Outside{Kind: "image", Path: "/data/mu300linux/openwrt.ext4", Bytes: 2 << 30}, LinuxSHA256: linuxSum,
			Extra: []string{"/data/mu300linux/openwrt.ext4.backup"}},
		{Outside: txn.Outside{Kind: "tf", Path: "/dev/block/mmcblk1p1", Bytes: 16775168 * 512, Card: card}, LinuxSHA256: linuxSum, Erase: true},
		{Outside: txn.Outside{Kind: "tf", Path: "/dev/block/mmcblk1", Bytes: 8 << 30, Card: card}, LinuxSHA256: linuxSum},
	}
	for _, o := range good {
		if err := checkOutside(&o); err != nil {
			t.Errorf("%+v: %v", o, err)
		}
	}
	bad := []txn.OutsideRemoval{
		{Outside: txn.Outside{Kind: "image", Path: "/data/adb/magisk.db", Bytes: 4096}, LinuxSHA256: linuxSum},
		{Outside: txn.Outside{Kind: "image", Path: "/data/mu300linux/openwrt.ext4", Bytes: 4096}, LinuxSHA256: linuxSum,
			Extra: []string{"/data/media/0"}},
		{Outside: txn.Outside{Kind: "image", Path: "/data/mu300linux/openwrt.ext4", Bytes: 4096}, LinuxSHA256: linuxSum, Erase: true},
		{Outside: txn.Outside{Kind: "tf", Path: "/dev/block/sda1", Bytes: 4096, Card: card}, LinuxSHA256: linuxSum},
		{Outside: txn.Outside{Kind: "tf", Path: "/dev/block/mmcblk1p2", Bytes: 4096, Card: card}, LinuxSHA256: linuxSum},
		{Outside: txn.Outside{Kind: "tf", Path: "/dev/block/mmcblk1p1", Bytes: 4096}, LinuxSHA256: linuxSum},
		{Outside: txn.Outside{Kind: "tf", Path: "/dev/block/mmcblk1p1", Bytes: 4096, Card: card}},
		{Outside: txn.Outside{Kind: "region", Path: "/dev/block/mmcblk0", Bytes: 4096}, LinuxSHA256: linuxSum},
	}
	for _, o := range bad {
		if err := checkOutside(&o); err == nil {
			t.Errorf("accepted %+v", o)
		}
	}
}

// The card's erase clears 64 MiB (less on a smaller card) after checking the card and its filesystem, and
// reads them back; the image goes only while idle and still the proven filesystem.
func TestOutsideScripts(t *testing.T) {
	sb := strings.Repeat("b", 64)
	card := &txn.OutsideRemoval{Outside: txn.Outside{Kind: "tf", Path: "/dev/block/mmcblk1p1", Bytes: 8 << 30,
		Card: &txn.TFIdentity{CID: "0123", Sectors: 16 << 20, Start: "2048"}}, Erase: true}
	zeros := func(mib int) string { s := sha256.Sum256(make([]byte, mib<<20)); return hex.EncodeToString(s[:]) }
	script := cardErase(card, sb)
	for _, want := range []string{"n=mmcblk1p1;", "count=64 conv=fsync", "z=" + zeros(64), "= " + sb + " ]",
		"/sys/class/block/mmcblk1/device/cid)\" = 0123 ]", "/sys/class/block/$n/size)\" = 16777216 ]"} {
		if !strings.Contains(script, want) {
			t.Errorf("card erase lacks %q: %s", want, script)
		}
	}
	card.Bytes = 32 << 20
	if script := cardErase(card, sb); !strings.Contains(script, "count=32 conv=fsync") || !strings.Contains(script, "z="+zeros(32)) {
		t.Errorf("small card: %s", script)
	}
	image := &txn.OutsideRemoval{Outside: txn.Outside{Kind: "image", Path: "/data/mu300linux/openwrt.ext4", Bytes: 2 << 30},
		Extra: []string{"/data/mu300linux/openwrt.ext4.backup"}}
	script = imageRemoval(image, sb)
	for _, want := range []string{"f=/data/mu300linux/openwrt.ext4;", "loop/backing_file", "= 2147483648 ]", "= " + sb + " ]",
		"x=/data/mu300linux/openwrt.ext4.backup;", "rmdir /data/mu300linux"} {
		if !strings.Contains(script, want) {
			t.Errorf("image removal lacks %q: %s", want, script)
		}
	}
}
