package mu300

import (
	"encoding/binary"
	"encoding/hex"
	"fmt"
	"hash/crc32"
	"os"
	"path/filepath"
	"strings"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/boot"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
)

// encryptedData is the installer's encrypted(): whether Android's userdata is encrypted (file- or
// metadata-based, or mapped through dm). A readable filesystem signature alone never permits keeping
// encrypted files; an unknown state refuses a shrink that keeps them.
func encryptedData(inventory storage.Inventory) (bool, error) {
	state, kind, source := inventory.String("STATE"), inventory.String("TYPE"), inventory.String("SOURCE")
	magic := inventory.String("MAGIC")
	if inventory.String("EXT") == "53ef" {
		magic = "53ef"
	}
	if state == "encrypted" || kind == "file" || kind == "block" || strings.Contains(source, "/dm-") || strings.Contains(source, "/mapper/") {
		return true, nil
	}
	if state == "unencrypted" && (magic == "1020f5f2" || magic == "53ef") {
		return false, nil
	}
	return false, fault.New(fault.Invalid, "Encryption state is unknown; refusing a preserving shrink")
}

// allocation is the installer's allocation: userdata's new size (aligned down to 1 MiB) and the root's,
// in sectors, each at least 2 GiB.
func allocation(before, partMiB int64) (int64, int64, error) {
	need := partMiB * 2048
	target := floorDiv(before-need, 2048) * 2048
	if target < 4194304 || need < 4194304 {
		return 0, 0, fault.New(fault.Invalid, "At least 2 GiB is required for each system")
	}
	return target, need, nil
}

// prepareErase is the first stage of an installation that erases Android data: the desktop boot in
// prepare mode carries the request (a fresh token, the storage identity and geometry, userdata's new size,
// the root's, and the A/B record that selects Android again); offline it shrinks and resets userdata and
// prepares the root with the token. The resumable transaction is saved beside the copied backup first.
func (a *Android) prepareErase(p *Package, inventory storage.Inventory, live []byte, backup string, target, need int64) error {
	token := tokenHex(16)
	android := append([]byte(nil), live...)
	copy(android[:4], []byte{'_', a.Slot[0], 0, 0})
	android[12], android[14] = 0x9f, 0x1e
	if a.Slot == "b" {
		android[12], android[14] = 0x1e, 0x9f
	}
	binary.LittleEndian.PutUint32(android[28:], crc32.ChecksumIEEE(android[:28]))
	request := fmt.Sprintf("%s:%s:%s:%d:%d:%d:%d:%s", token, inventory.String("CID"), inventory.String("NODE"),
		inventory.Int("START"), inventory.Int("SIZE"), target, need, hex.EncodeToString(android))
	manifest, err := os.ReadFile(p.desktop("manifest.json"))
	if err != nil {
		return err
	}
	record := omap.Of("format", 1, "state", "prepared-request", "serial", a.Serial, "android_slot", a.Slot,
		"storage", inventory, "target", target, "need", need, "token", token, "package", hexDigest(manifest))
	record.Set("vendor_identity", omap.Of("stock_sha256", a.VendorIdentity["stock_sha256"], "build", a.VendorIdentity["build"],
		"profile", a.VendorIdentity["profile"]))
	legacy := &Legacy{Path: filepath.Join(backup, "transaction.json"), Record: record}
	if err := a.bindResumePackage(p, legacy); err != nil {
		return err
	}
	if err := a.preparePayload(p, false, false); err != nil {
		return err
	}
	image, err := boot.DesktopBuild(a.GenericBase, p.desktop("files/boot"), "prepare", live, a.Slot, request, "")
	if err != nil {
		return err
	}
	bc, err := boot.DesktopBootControl(live, a.Slot)
	if err != nil {
		return err
	}
	if err := a.Flash(image, bc); err != nil {
		return err
	}
	a.log("Saved resume transaction / 续装记录: %s", legacy.Path)
	a.log("Rebooting to offline partition preparation and stock recovery. Complete Android setup, USB debugging and su; then resume / 重置后重新启用 USB 调试和 root，再续装。")
	return a.reboot()
}

// reboot restarts Android into the boot stage the installation armed (Android.reboot under the GUI: the
// record waits for the device first; a lost connection during the request is expected).
func (a *Android) reboot() error {
	if err := a.Host.Reboot(); err != nil {
		return err
	}
	if _, err := a.Client.LegacyCall(30*time.Second, "reboot"); err != nil {
		switch fault.Of(err) {
		case fault.Failed, fault.Connection, fault.EOF:
		default:
			return err
		}
	}
	a.log("Reboot request sent / 已发送重启请求。")
	return nil
}

// offlineShrink is the installation by shrinking userdata (install_system after no free range was
// found). Keeping Android data: the image waits in Android data and the desktop boot shrinks userdata and
// installs it offline after the reboot. It reports false: the installation completes on the device.
func (a *Android) offlineShrink(p *Package, inventory storage.Inventory) (bool, error) {
	size := a.shrinkMiB
	encrypted, err := encryptedData(inventory)
	if err != nil {
		return false, err
	}
	if inventory.Int("START")%2048 != 0 {
		return false, fault.New(fault.Invalid, "userdata starts at an unsupported unaligned sector")
	}
	target, _, err := allocation(inventory.Int("SIZE"), size)
	if err != nil {
		return false, err
	}
	destructive := encrypted || a.Args.FormatUserdata
	if err := a.Host.ValidatePlan("userdata shrink", destructive, size*1048576, nil); err != nil {
		return false, err
	}
	if !destructive && floorDiv(target, 2) < floorDiv(inventory.Int("SIZE"), 2)-inventory.Int("FREE")+1048576 {
		return false, fault.New(fault.Invalid, "Android data + 1 GiB reserve does not fit the selected smaller userdata")
	}
	// "Shrink userdata offline while preserving Android data" / "Userdata will be formatted"
	if err := a.Host.Boundary(); err != nil {
		return false, err
	}
	backup, err := a.Host.LegacyBackup(inventory, a.Serial, a.Slot)
	if err != nil {
		return false, err
	}
	live, err := a.Live()
	if err != nil {
		return false, err
	}
	if destructive {
		return false, a.prepareErase(p, inventory, live, backup, target, size*2048)
	}
	// a small, fully verified initial image; the offline resize fills all of the space
	if err := a.preparePayload(p, false, true); err != nil {
		return false, err
	}
	settings, err := a.settings(2048, "part-stage", p.kernel())
	if err != nil {
		return false, err
	}
	if _, err := a.Put([]byte(settings), "desktop-settings.env"); err != nil {
		return false, err
	}
	if _, err := a.Run(`"$BB" sh "$P/android-image.sh"`, ""); err != nil {
		return false, err
	}
	grow := 0
	if a.Args.GrowFS {
		grow = 1
	}
	if _, err := a.Run(fmt.Sprintf(`printf "PART_MIB=%d\nDATA_MIB=%d\nGROW_FS=%d\nFORMAT_DATA=0\n" > /data/mu300linux/part-install.conf`+"\nsync",
		size, floorDiv(target, 2048), grow), ""); err != nil {
		return false, err
	}
	identity := fmt.Sprintf("%s:%s:%d:%d:%d", inventory.String("CID"), inventory.String("NODE"), inventory.Int("START"),
		inventory.Int("SIZE"), target)
	image, err := boot.DesktopBuild(a.GenericBase, p.desktop("files/boot"), "install-part", live, a.Slot, "", identity)
	if err != nil {
		return false, err
	}
	bc, err := boot.DesktopBootControl(live, a.Slot)
	if err != nil {
		return false, err
	}
	if err := a.Flash(image, bc); err != nil {
		return false, err
	}
	a.log("Offline shrink/install starts after reboot; progress at http://192.168.77.1:8089/progress.txt. / 重启后开始离线安装。")
	if err := a.reboot(); err != nil {
		return false, err
	}
	return false, nil
}
