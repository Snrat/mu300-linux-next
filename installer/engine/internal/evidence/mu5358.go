package evidence

import (
	"fmt"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gpt"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
)

// dikeckaan/mu5358-linux on a UMS9632 model (INSTALLER-MIGRATION 4.2, C6; reference: its boot/init and
// installer/mu5358-install.sh at 1820c8bc, 2026-11-03). Its boot_b keeps the stock header and command line and
// has no ramdisk, so nothing there tells it; its root's label does. This release only recognizes it: it has
// been read, never removed from a device.

// mu5358Label is its root filesystem's ext4 label.
const mu5358Label = "mu5358root"

// MU5358Guidance is what a user does with that system, in English and in Chinese: its own web installer
// removes it and gives its space back to userdata, which Android grows into at its next start.
var MU5358Guidance = [2]string{
	"Uninstall it with that project's own web installer, restart Android once, then install Fusion",
	"请先用该项目自己的网页安装器卸载，重启一次 Android，再安装 Fusion"}

// FindMU5358 looks, read only, for that system's root on DISK in the two places its init does, in its order:
// the stock partition fulldumpdb, then the unallocated space behind the last partition, from the first
// 4096-sector boundary at or after that partition's end (upstream MU300 takes the one after it, so an aligned
// end tells the two apart). N is 0 for that region. Not found is nil.
func FindMU5358(c *adb.Client, disk string, space *gpt.Space) (*Root, error) {
	labelled := func(node string, start int64) (header, bool, error) {
		raw, err := c.Read(fmt.Sprintf("dd if=/dev/block/%s bs=512 skip=%d count=2 2>/dev/null", node, start+2), -1)
		if err != nil {
			return header{}, false, err
		}
		if len(raw) != 1024 {
			return header{}, false, fault.New(fault.Recovery, "Incomplete partition read / 分区读取不完整: %s", node)
		}
		return superblock(raw, mu5358Label)
	}
	for _, p := range space.Parts {
		if p.Name != "fulldumpdb" {
			continue
		}
		node, err := storage.PartNode(disk, p.N)
		if err != nil {
			return nil, err
		}
		if _, ok, err := labelled(node, 0); err != nil {
			return nil, err
		} else if ok {
			return &Root{N: p.N, Name: p.Name, Start: p.Start, End: p.End}, nil
		}
	}
	start := (lastEnd(space) + 4095) / 4096 * 4096
	for _, s := range space.GapSignatures {
		// the scan of the unallocated space has read that start: only an ext4 there is read again for its label
		if s.Offset != start || s.Kind != "ext4" {
			continue
		}
		if h, ok, err := labelled(disk, start); err != nil {
			return nil, err
		} else if ok {
			return &Root{Start: start, End: start + h.sectors - 1}, nil
		}
	}
	return nil, nil
}

// RefuseMU5358 refuses the removal of that system (FindMU5358) at ROOT: where it is, then what the user does.
func RefuseMU5358(root *Root) error {
	en, zh := fmt.Sprintf("in the unallocated space behind userdata, sector %d", root.Start), fmt.Sprintf("userdata 之后的空间，第 %d 扇区", root.Start)
	if root.N != 0 {
		en, zh = "in the stock partition "+root.Name, "原厂分区 "+root.Name
	}
	return fault.New(fault.Recovery, "dikeckaan/mu5358-linux is installed on this device (%s). Fusion recognizes it but does not remove it; nothing was changed. %s / "+
		"这台设备装着 dikeckaan/mu5358-linux（%s）。Fusion 能认出它，但不代为卸载；设备未做改动。%s", en, MU5358Guidance[0], zh, MU5358Guidance[1])
}
