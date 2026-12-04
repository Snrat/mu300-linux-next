package mu300

import (
	"bytes"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/boot"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gpt"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pystr"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
)

// floorDiv is Python's // for integers.
func floorDiv(a, b int64) int64 {
	q := a / b
	if (a%b != 0) && ((a < 0) != (b < 0)) {
		q--
	}
	return q
}

// legacyGPT is Android.gpt: both copies of the partition table, checked against the running kernel's
// userdata, with every unallocated range left out whose start, or an old MU300 root's raw offset inside
// it, holds an ext4 or F2FS superblock.
func (a *Android) legacyGPT(inventory storage.Inventory) (*gpt.Space, error) {
	node, err := storage.DiskNode(inventory.String("NODE"))
	if err != nil {
		return nil, err
	}
	disk := "/dev/block/" + node
	primaryCommand, backupCommand, err := storage.HeaderCommands(inventory)
	if err != nil {
		return nil, err
	}
	primary, err := a.Read(primaryCommand, -1)
	if err != nil {
		return nil, err
	}
	backup, err := a.Read(backupCommand, -1)
	if err != nil {
		return nil, err
	}
	sectors := inventory.Int("DISK_SIZE")
	front, tail, err := gpt.BackupLayout(primary, backup, sectors)
	if err != nil {
		return nil, err
	}
	first, err := a.Read(fmt.Sprintf("dd if=%s bs=512 count=%d 2>/dev/null", disk, front), -1)
	if err != nil {
		return nil, err
	}
	last, err := a.Read(fmt.Sprintf("dd if=%s bs=512 skip=%d count=%d 2>/dev/null", disk, tail, sectors-tail), -1)
	if err != nil {
		return nil, err
	}
	space, err := gpt.Read(first, last, sectors)
	if err != nil {
		return nil, err
	}
	var userdata []gpt.Part
	for _, p := range space.Parts {
		if p.Name == "userdata" {
			userdata = append(userdata, p)
		}
	}
	if len(userdata) != 1 || userdata[0].Start != inventory.Int("START") || userdata[0].End-userdata[0].Start+1 != inventory.Int("SIZE") {
		return nil, fault.New(fault.Invalid, "GPT userdata differs from the running kernel; reboot Android first")
	}
	if len(space.Parts) == 0 {
		return nil, fault.New(fault.Invalid, "max() arg is an empty sequence")
	}
	end := space.Parts[0].End
	for _, p := range space.Parts {
		end = max(end, p.End)
	}
	set := map[int64]bool{27762098176 / 512: true, (floorDiv(end, 4096) + 1) * 4096: true}
	for _, g := range space.Gaps {
		set[g[0]] = true
	}
	candidates := make([]int64, 0, len(set))
	for offset := range set {
		candidates = append(candidates, offset)
	}
	sort.Slice(candidates, func(i, j int) bool { return candidates[i] < candidates[j] })
	blocked := map[[2]int64]bool{}
	for _, offset := range candidates {
		for _, g := range space.Gaps {
			if g[0] <= offset && offset+4 <= g[0]+g[1] {
				raw, err := a.Read(fmt.Sprintf("dd if=%s bs=512 skip=%d count=4 2>/dev/null", disk, offset), -1)
				if err != nil {
					return nil, err
				}
				if len(raw) != 2048 {
					return nil, fault.New(fault.Invalid, "Incomplete free-space signature read")
				}
				if bytes.Equal(raw[1080:1082], []byte{0x53, 0xef}) || bytes.Equal(raw[1024:1028], []byte{0x10, 0x20, 0xf5, 0xf2}) {
					blocked[g] = true
				}
			}
		}
	}
	space.SafeGaps = [][2]int64{}
	space.Largest = 0
	for _, g := range space.Gaps {
		if !blocked[g] {
			space.SafeGaps = append(space.SafeGaps, g)
			if len(space.Empty) > 0 {
				space.Largest = max(space.Largest, g[1])
			}
		}
	}
	return space, nil
}

// imageSize is image_size: SIZE GiB, between 2 GiB and MAXIMUM MiB, as MiB rounded down to 4 MiB.
func imageSize(size float64, maximum int64) (int64, error) {
	if !(2 <= size && size <= float64(maximum)/1024) {
		return 0, fault.New(fault.Invalid, "%s", fmt.Sprintf("Choose 2–%.2f GiB", float64(maximum)/1024))
	}
	return floorDiv(int64(size*1024), 4) * 4, nil
}

// freeRootRange is free_root_range: the start of the largest usable unallocated range of NEED sectors
// or more (the later one of equal ranges), or -1.
func freeRootRange(space *gpt.Space, need int64) int64 {
	if len(space.Empty) == 0 {
		return -1
	}
	best, start := int64(-1), int64(-1)
	for _, g := range space.SafeGaps {
		if g[1] >= need && (g[1] > best || g[1] == best && g[0] > start) {
			best, start = g[1], g[0]
		}
	}
	return start
}

// envArgs is env_args: each value quoted for the device shell, separated by spaces.
func envArgs(values ...any) string {
	quoted := make([]string, len(values))
	for i, v := range values {
		quoted[i] = pystr.ShlexQuote(fmt.Sprint(v))
	}
	return strings.Join(quoted, " ")
}

// partInstall is install_system for --part: into unallocated space when a large enough range is free
// (Android's userdata is not touched), otherwise by shrinking userdata offline. It reports whether the
// installation is complete; an offline one finishes on the device after the reboot.
func (a *Android) partInstall(p *Package, inventory storage.Inventory, sizeGiB float64) (bool, error) {
	complete, err := a.freeSpace(p, inventory, sizeGiB)
	if errors.Is(err, errNoFreeRange) {
		return a.offlineShrink(p, inventory)
	}
	return complete, err
}

var errNoFreeRange = errors.New("no free range")

// freeSpace is the installation into unallocated space. Without a free range large enough it returns
// errNoFreeRange, with the chosen size kept for the shrink, before anything is written.
func (a *Android) freeSpace(p *Package, inventory storage.Inventory, sizeGiB float64) (bool, error) {
	if inventory.String("ROOT") != "" {
		return false, fault.New(fault.Invalid, "mu300root exists; choose reinstall or update")
	}
	space, err := a.legacyGPT(inventory)
	if err != nil {
		return false, err
	}
	for _, part := range space.Parts {
		if part.Name == "mu300root" {
			return false, fault.New(fault.Invalid, "GPT already has mu300root; reboot Android to refresh partition nodes, then choose reinstall/update")
		}
	}
	if len(space.Empty) == 0 {
		return false, fault.New(fault.Invalid, "GPT has no unused partition entry; nothing was changed")
	}
	freeMax := floorDiv(floorDiv(space.Largest, 2048), 4) * 4
	shrinkMax := floorDiv(floorDiv(inventory.Int("SIZE"), 2048)-2048, 4) * 4
	a.log("Internal storage / 内置存储: %.2f GiB; GPT unused / 未分配可用: %.2f GiB", float64(inventory.Int("DISK_SIZE"))/2097152,
		float64(freeMax)/1024)
	size, err := imageSize(sizeGiB, max(freeMax, shrinkMax))
	if err != nil {
		return false, err
	}
	offset := freeRootRange(space, size*2048)
	if offset < 0 {
		a.shrinkMiB = size
		return false, errNoFreeRange
	}
	if err := a.Host.ValidatePlan("GPT unallocated space", false, size*1048576, &offset); err != nil {
		return false, err
	}
	// "Use the unallocated internal storage; Android userdata is preserved"
	if err := a.Host.Boundary(); err != nil {
		return false, err
	}
	directory, err := a.Host.LegacyBackup(inventory, a.Serial, a.Slot)
	if err != nil {
		return false, err
	}
	first, err := os.ReadFile(filepath.Join(directory, "gpt-first.bin"))
	if err != nil {
		return false, err
	}
	last, err := os.ReadFile(filepath.Join(directory, "gpt-last.bin"))
	if err != nil {
		return false, err
	}
	if !bytes.Equal(first, space.First) || !bytes.Equal(last, space.Last) {
		return false, fault.New(fault.Invalid, "GPT changed during preflight; nothing was installed")
	}
	if err := a.preparePayload(p, false, true); err != nil {
		return false, err
	}
	return true, a.freeWrite(p, inventory, space, offset, size*2048)
}

// freeWrite adds the root to both table copies, builds the image on the device and lets
// android-write-free.sh write it into the range and commit the table (the root-free-write effect); the
// table is read back before the boot selection changes.
func (a *Android) freeWrite(p *Package, inventory storage.Inventory, space *gpt.Space, offset, sectors int64) error {
	disks := inventory.Int("DISK_SIZE")
	first, last, err := gpt.AddRoot(space.First, space.Last, disks, offset, sectors, "mu300root", gpt.NewGUID())
	if err != nil {
		return err
	}
	for _, f := range []struct {
		name string
		data []byte
	}{{"gpt-before-first.bin", space.First}, {"gpt-before-last.bin", space.Last}, {"gpt-new-first.bin", first},
		{"gpt-new-last.bin", last}} {
		if _, err := a.Put(f.data, f.name); err != nil {
			return err
		}
	}
	settings, err := a.settings(2048, "part", p.kernel())
	if err != nil {
		return err
	}
	if _, err := a.Put([]byte(settings), "desktop-settings.env"); err != nil {
		return err
	}
	if _, err := a.Run(`"$BB" sh "$P/android-image.sh"`, ""); err != nil {
		return err
	}
	out, err := a.Shell("sha256sum "+a.T+"/openwrt.ext4.new", true)
	if err != nil {
		return err
	}
	checksum, err := firstField(out)
	if err != nil {
		return err
	}
	if !sha256Hex.MatchString(checksum) {
		return fault.New(fault.Invalid, "Invalid image checksum")
	}
	node, err := storage.DiskNode(inventory.String("NODE"))
	if err != nil {
		return err
	}
	disk := "/dev/block/" + node
	if _, err := a.Run(`"$BB" sh "$P/android-write-free.sh" `+envArgs(disk, inventory.String("CID"), disks, offset, sectors,
		checksum, space.Front, space.Tail), "root-free-write"); err != nil {
		return err
	}
	// independent verification after the device-side comparison, before the boot or slot changes
	readFirst, err := a.Read(fmt.Sprintf("dd if=%s bs=512 count=%d 2>/dev/null", disk, space.Front), -1)
	if err != nil {
		return err
	}
	if !bytes.Equal(readFirst, first) {
		return fault.New(fault.Invalid, "GPT readback failed; boot selection was not changed")
	}
	readLast, err := a.Read(fmt.Sprintf("dd if=%s bs=512 skip=%d count=%d 2>/dev/null", disk, space.Tail, disks-space.Tail), -1)
	if err != nil {
		return err
	}
	if !bytes.Equal(readLast, last) {
		return fault.New(fault.Invalid, "GPT readback failed; boot selection was not changed")
	}
	live, err := a.Live()
	if err != nil {
		return err
	}
	image, err := a.desktopBoot(p, "part", live)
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
	a.log("Installed in unallocated internal storage: %.2f GiB; Android preserved / 未分配空间安装完成，Android 数据保留。", float64(sectors)/2097152)
	return nil
}
