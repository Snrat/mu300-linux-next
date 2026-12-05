// Package probe is the read-only look at an Android device before any plan: installer/backend/
// adapter.py's probe and read_gpt for the MU300 family. It never writes to the device. The result is the
// protocol's "probe" result (txn.Device).
package probe

import (
	"bytes"
	"encoding/hex"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/decimal"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/evidence"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gpt"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/profile"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// Methods are the installation methods a probe prepares for.
var Methods = []string{"tf", "part", "reinstall", "boot", "uninstall", "expand"}

// tfScript finds a single removable card (the adapter appends it to the inventory).
const tfScript = `
cards=""; for p in /sys/class/block/mmcblk*; do k=${p##*/}; case $k in *p[0-9]*|*boot*) continue;; esac; [ "$(cat "$p/device/type" 2>/dev/null)" = SD ] && cards="$cards $k"; done; set -- $cards; if [ "$#" -eq 1 ]; then if [ -b /dev/block/"${1}p1" ]; then echo TF=/dev/block/"${1}p1"; elif [ -b /dev/block/"$1" ]; then echo TF=/dev/block/"$1"; fi; fi; true`

// Device is the probe's result.
type Device = *txn.Device

// Package is what the probe needs of a verified package (pkg.Inspect's result).
type Package struct {
	Path    string // the composed product
	Profile string // "mu300-family", "u30pro" or "f50pro"
}

// Inventory runs the storage inventory of PACKAGE's library on the device (root shell).
func Inventory(c *adb.Client, p Package) (storage.Inventory, error) {
	source, err := os.ReadFile(filepath.Join(p.Path, "desktop", "storage-lib.sh"))
	if err != nil {
		return storage.Inventory{}, err
	}
	library, err := storage.Library(string(source))
	if err != nil {
		return storage.Inventory{}, err
	}
	text, err := c.Shell(storage.InventoryScript(library)+tfScript, true, adb.DefaultTimeout)
	if err != nil {
		return storage.Inventory{}, err
	}
	return storage.ParseInventory(text)
}

// Probe looks at the device SERIAL for METHOD. GPTScan reads and checks both partition tables.
func Probe(c *adb.Client, p Package, serial, method string, gptScan bool) (Device, error) {
	known := false
	for _, m := range Methods {
		known = known || m == method
	}
	if !known {
		return nil, fault.New(fault.Invalid, "Unsupported Android installation method / 不支持的 Android 安装方式")
	}
	if c.Serial != serial {
		c = c.For(serial)
	}
	// C keeps the verified root shell for the caller's next reads (the adapter's bound Adb).
	devices, err := c.Devices()
	if err != nil {
		return nil, err
	}
	var entry *adb.Device
	for i := range devices {
		if devices[i].Serial == serial {
			entry = &devices[i]
			break
		}
	}
	if entry == nil {
		return &txn.Device{Serial: serial, Readiness: "android_boot"}, nil
	}
	if entry.State != "device" {
		readiness := "android_boot"
		if entry.State == "unauthorized" {
			readiness = "debug_authorization"
		}
		return &txn.Device{Serial: serial, Readiness: readiness}, nil
	}
	props, err := c.Properties()
	if err != nil {
		return nil, err
	}
	device := &txn.Device{Serial: serial, Listed: true, Model: props["ro.product.model"], Board: props["ro.product.device"],
		System: "Android", Slot: props["ro.boot.slot_suffix"], Readiness: "android_boot"}
	out, err := c.Shell("cat /proc/sys/kernel/random/boot_id", false, adb.DefaultTimeout)
	if err != nil {
		return nil, err
	}
	device.BootID = strings.TrimSpace(out)
	if props["sys.boot_completed"] != "1" {
		return device, nil
	}
	if out, err = c.Shell("settings get secure user_setup_complete", false, adb.DefaultTimeout); err != nil {
		return nil, err
	}
	if strings.TrimSpace(out) == "0" {
		device.Readiness = "android_setup"
		return device, nil
	}
	status, err := c.RootStatus()
	if err != nil {
		return nil, err
	}
	device.Root, device.Readiness = status == "ready", status
	if status != "ready" {
		return device, nil
	}
	device.Platform = props["ro.board.platform"]
	device.Profile, device.ModelMismatch = profile.Android(props["ro.product.model"], props["ro.product.device"],
		props["ro.board.platform"], p.Profile)
	inventory, err := Inventory(c, p)
	if err != nil {
		return nil, err
	}
	state, kind := props["ro.crypto.state"], props["ro.crypto.type"]
	source := inventory.String("SOURCE")
	device.Encrypted = state == "encrypted" || kind == "file" || kind == "block" ||
		strings.HasPrefix(source, "/dev/block/dm-") || strings.HasPrefix(source, "/dev/mapper/")
	device.CID, device.Storage, device.EncryptionState, device.EncryptionType = inventory.String("CID"), inventory, state, kind
	device.Existing, device.TF = inventory.String("ROOT") != "", inventory.String("TF")
	device.UserdataBytes, device.FreeBytes = inventory.Int("SIZE")*512, inventory.Int("FREE")*1024
	if method == "tf" && inventory.String("TF") != "" {
		if err := tfDetails(c, device, inventory.String("TF")); err != nil {
			return nil, err
		}
	}
	if node := inventory.String("ROOT"); node != "" {
		if err := rootExtent(c, inventory, node); err != nil {
			return nil, err
		}
	}
	if method != "boot" && gptScan {
		space, err := ReadGPT(c, inventory)
		if err != nil {
			return nil, err
		}
		device.GPT = space
		if method == "part" || method == "expand" {
			if err := UnfinishedPreparation(space); err != nil {
				return nil, err
			}
		}
		if method == "uninstall" && inventory.String("ROOT") == "" {
			if err := container(c, inventory, space); err != nil {
				return nil, err
			}
			device.Existing = inventory.String("ROOT") != ""
		}
		if method == "expand" {
			// the reclaimable space right after userdata, which the expansion plan offers
			_, summary, err := evidence.InspectSpace(c, inventory, space)
			if err != nil {
				return nil, err
			}
			device.Space = summary
		}
	}
	return device, nil
}

func tfDetails(c *adb.Client, device Device, tf string) error {
	node := tf[strings.LastIndex(tf, "/")+1:]
	out, err := c.Shell("cat /sys/class/block/"+node+"/size", true, adb.DefaultTimeout)
	if err != nil {
		return err
	}
	sectors, err := decimal.Int(out)
	if err != nil {
		return err
	}
	device.TFBytes = sectors * 512
	disk := node
	if i := strings.LastIndexByte(node, 'p'); i > 0 && i < len(node)-1 && strings.Trim(node[i+1:], "0123456789") == "" {
		disk = node[:i]
	}
	cid, err := c.Shell("cat /sys/class/block/"+disk+"/device/cid", true, adb.DefaultTimeout)
	if err != nil {
		return err
	}
	start, err := c.Shell("cat /sys/class/block/"+node+"/start 2>/dev/null || echo 0", true, adb.DefaultTimeout)
	if err != nil {
		return err
	}
	device.TFIdentity = &txn.TFIdentity{CID: strings.TrimSpace(cid), Sectors: sectors, Start: strings.TrimSpace(start)}
	return nil
}

// ReadGPT reads both partition tables of the inventory's disk through verified binary reads and checks
// each unallocated range for an old ext4 or F2FS superblock (an unlisted filesystem is not free space).
func ReadGPT(c *adb.Client, inventory storage.Inventory) (*gpt.Space, error) {
	disk, err := storage.DiskNode(inventory.String("NODE"))
	if err != nil {
		return nil, err
	}
	path := "/dev/block/" + disk
	sectors := inventory.Int("DISK_SIZE")
	primaryCommand, backupCommand, err := storage.HeaderCommands(inventory)
	if err != nil {
		return nil, err
	}
	primary, err := c.Read(primaryCommand, -1)
	if err != nil {
		return nil, err
	}
	backup, err := c.Read(backupCommand, -1)
	if err != nil {
		return nil, err
	}
	front, tail, err := gpt.BackupLayout(primary, backup, sectors)
	if err != nil {
		return nil, err
	}
	first, err := c.Read(fmt.Sprintf("dd if=%s bs=512 count=%d 2>/dev/null", path, front), -1)
	if err != nil {
		return nil, err
	}
	last, err := c.Read(fmt.Sprintf("dd if=%s bs=512 skip=%d count=%d 2>/dev/null", path, tail, sectors-tail), -1)
	if err != nil {
		return nil, err
	}
	space, err := gpt.Read(first, last, sectors)
	if err != nil {
		return nil, err
	}
	for _, g := range space.Gaps {
		start, size := g[0], g[1]
		candidates := map[int64]bool{start: true}
		// Match Android.gpt: old MU300 roots may sit at a raw offset inside a gap.
		if len(space.Parts) == 0 {
			return nil, fault.New(fault.Invalid, "max() arg is an empty sequence")
		}
		end := space.Parts[0].End
		for _, p := range space.Parts {
			end = max(end, p.End)
		}
		for _, offset := range []int64{27762098176 / 512, (end/4096 + 1) * 4096} {
			if start <= offset && offset+4 <= start+size {
				candidates[offset] = true
			}
		}
		offsets := make([]int64, 0, len(candidates))
		for o := range candidates {
			offsets = append(offsets, o)
		}
		sort.Slice(offsets, func(i, j int) bool { return offsets[i] < offsets[j] })
		occupied := false
		note := func(offset int64, raw []byte) {
			if kind := signature(raw); kind != "" {
				space.GapSignatures = append(space.GapSignatures, gpt.Signature{Offset: offset, Kind: kind})
				occupied = true
			}
		}
		for _, offset := range offsets {
			raw, err := c.Read(fmt.Sprintf("dd if=%s bs=512 skip=%d count=4 2>/dev/null", path, offset), -1)
			if err != nil {
				return nil, err
			}
			if len(raw) != 2048 {
				return nil, fault.New(fault.Invalid, "Incomplete free-space signature read")
			}
			note(offset, raw)
		}
		// upstream's own region start counts from the last partition's end, its start plus size
		// (tools/storage.sh: (last_end/4096+1)*4096); the starts above, as R2's, count from its last sector and
		// miss it whenever that end is 4096-aligned. It is read as text, after the others (INSTALLER-MIGRATION
		// 7.6, G9c-2): a raw region there is not free space, and upstream's unfinished making of room is seen
		if region := ((end+1)/4096 + 1) * 4096; !candidates[region] && start <= region && region+4 <= start+size {
			out, err := c.Shell(fmt.Sprintf("dd if=%s bs=512 skip=%d count=4 2>/dev/null | od -An -tx1 -v", path, region), true, adb.DefaultTimeout)
			if err != nil {
				return nil, err
			}
			raw, err := hex.DecodeString(strings.Join(strings.Fields(out), ""))
			if err != nil || len(raw) != 2048 {
				return nil, fault.New(fault.Invalid, "Incomplete free-space signature read")
			}
			note(region, raw)
		}
		if !occupied {
			space.SafeGaps = append(space.SafeGaps, g)
		}
	}
	space.Largest = 0
	if len(space.Empty) > 0 {
		for _, g := range space.SafeGaps {
			space.Largest = max(space.Largest, g[1])
		}
	}
	return space, nil
}

// rootExtent is the kernel's view of the root partition NODE: ROOT_START and ROOT_SIZE.
func rootExtent(c *adb.Client, inventory storage.Inventory, node string) error {
	out, err := c.Shell("cat /sys/class/block/"+node+"/start /sys/class/block/"+node+"/size", true, adb.DefaultTimeout)
	if err != nil {
		return err
	}
	fields := strings.Fields(out)
	if len(fields) != 2 {
		return fault.New(fault.Invalid, "not enough values to unpack (expected 2, got %d)", len(fields))
	}
	for i, key := range []string{"ROOT_START", "ROOT_SIZE"} {
		n, err := decimal.Int(fields[i])
		if err != nil {
			return err
		}
		inventory.SetInt(key, n)
	}
	return nil
}

// container finds the root of a removal on a disk without a mu300root or e5root entry (INSTALLER-MIGRATION
// 7.6): upstream MU300's raw region, or a third-party container (a raw region of another label, or an ext4
// in a GPT entry behind userdata). More than one is refused; a region's extent must be upstream's. The
// installation proof then decides what it is.
func container(c *adb.Client, inventory storage.Inventory, space *gpt.Space) error {
	disk, err := storage.DiskNode(inventory.String("NODE"))
	if err != nil {
		return err
	}
	all, err := evidence.Candidates(c, disk, space)
	if err != nil {
		return err
	}
	if len(all.Prepared) > 0 {
		// upstream's installer is still making room there: nothing else is proven (INSTALLER-MIGRATION 7.6, M3)
		return fault.New(fault.Recovery, "Upstream's installer has not finished making room for its system (MU300-PREPARED-V1 at sector %d). "+
			"Resume it with upstream's installer, or abandon it there, then migrate / 上游安装器的腾空间还没完成（第 %d 扇区有 MU300-PREPARED-V1 标记）。"+
			"请先用上游安装器续装，或在上游安装器里放弃，再来迁移", all.Prepared[0], all.Prepared[0])
	}
	found := all.Candidates
	if len(found) > 1 {
		var names []string
		for _, f := range found {
			names = append(names, fmt.Sprintf("%s@%d", f.Label, f.Start))
		}
		return evidence.Unsupported("Several possible systems were found; none is chosen automatically / "+
			"检测到多个可能的系统，无法自动选择: %s", strings.Join(names, ", "))
	}
	if len(found) == 0 {
		return nil
	}
	f := found[0]
	if err := evidence.CheckContainer(inventory.Int("SECTOR_SIZE"), f); err != nil {
		return err
	}
	if f.N == 0 {
		region, err := evidence.Geometry(space, f.Start, f.Sectors)
		if err != nil {
			return err
		}
		inventory.SetText("ROOT", disk)
		inventory.SetText("ROOT_LAYOUT", evidence.Layout)
		inventory.SetInt("ROOT_START", region.Start)
		inventory.SetInt("ROOT_SIZE", region.End-region.Start+1)
		if all.Leftover != 0 {
			// an old header inside this region's filesystem (M2): recorded with the proof, never a candidate
			inventory.SetInt("ROOT_LEFTOVER", all.Leftover)
		}
		return nil
	}
	node, err := storage.PartNode(disk, f.N)
	if err != nil {
		return err
	}
	inventory.SetText("ROOT", node)
	inventory.SetText("ROOT_NAME", f.Name)
	return rootExtent(c, inventory, node)
}

// signature is what an unallocated range's start RAW (2 KiB) holds: upstream's unfinished making of room
// ("upstream-prepared", evidence.PreparedMarker), an old ext4 or F2FS superblock, or nothing ("").
func signature(raw []byte) string {
	switch {
	case bytes.HasPrefix(raw, []byte(evidence.PreparedMarker)):
		return "upstream-prepared"
	case bytes.Equal(raw[1080:1082], []byte{0x53, 0xef}):
		return "ext4"
	case bytes.Equal(raw[1024:1028], []byte{0x10, 0x20, 0xf5, 0xf2}):
		return "f2fs"
	}
	return ""
}

// UnfinishedPreparation refuses a new internal installation or an expansion over upstream's unfinished
// making of room (INSTALLER-MIGRATION 7.6, M3, G9c-2): both could write or clear that space.
func UnfinishedPreparation(space *gpt.Space) error {
	for _, s := range space.GapSignatures {
		if s.Kind == "upstream-prepared" {
			return fault.New(fault.Recovery, "Upstream's installer has not finished making room for its system (MU300-PREPARED-V1 at sector %d); "+
				"nothing was written. Resume it with upstream's installer, or abandon it there, then install Fusion / "+
				"上游安装器的腾空间还没完成（第 %d 扇区有 MU300-PREPARED-V1 标记），设备未做改动。请先用上游安装器续装，或在上游安装器里放弃，再安装 Fusion",
				s.Offset, s.Offset)
		}
	}
	return nil
}
