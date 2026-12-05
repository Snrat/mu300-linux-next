package evidence

import (
	"encoding/binary"
	"fmt"
	"sort"
	"strconv"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gpt"
)

// backend/mu300_region.py: upstream MU300's ext4 in the unallocated space behind userdata (reference:
// dikeckaan/mu300-linux tools/storage.sh and boot/init, 2026-11-01). Offsets are 512-byte sectors.

// Layout names the upstream raw-region layout in storage inventories, plans and records.
const Layout = "mu300-upstream-region-v1"

// LegacyOffset is upstream's fixed early start.
const LegacyOffset = int64(27762098176 / 512)

// Root is the OpenWrt extent a removal works on: a GPT entry (N > 0) or the raw region (N 0, Layout set).
type Root struct {
	N      int    `json:"n"`
	Name   string `json:"name"`
	Start  int64  `json:"start"`
	End    int64  `json:"end"`
	Layout string `json:"layout,omitempty"`
}

func lastEnd(space *gpt.Space) int64 {
	end := int64(0)
	for _, p := range space.Parts {
		end = max(end, p.End+1)
	}
	return end
}

// Geometry proves a bounded raw extent right behind userdata and outside every GPT entry.
func Geometry(space *gpt.Space, start, size int64) (Root, error) {
	var data []gpt.Part
	named := false
	for _, p := range space.Parts {
		if p.Name == "userdata" {
			data = append(data, p)
		}
		named = named || p.Name == "mu300root" || p.Name == "e5root"
	}
	if len(data) != 1 || start%4096 != 0 || size < 4194304 || size%8 != 0 || named {
		return Root{}, fault.New(fault.Recovery, "Unsupported upstream MU300 region / 不支持的上游 MU300 系统区域")
	}
	end := lastEnd(space)
	factor := int64(space.SectorSize / 512)
	usable := (int64(binary.LittleEndian.Uint64(space.First[space.SectorSize+48:])) + 1) * factor
	if data[0].End+1 != end || start != (end/4096+1)*4096 && start != LegacyOffset ||
		!(end <= start && start+size <= usable) {
		return Root{}, fault.New(fault.Recovery, "MU300 region overlaps partitions or GPT / MU300 系统区域与分区或 GPT 重叠")
	}
	return Root{N: 0, Name: "mu300root", Start: start, End: start + size - 1, Layout: Layout}, nil
}

// Headers reads only upstream's two possible starts that lie inside unallocated ranges, and returns the
// (start, sectors) of each ext4 labelled exactly mu300root.
func Headers(c *adb.Client, disk string, space *gpt.Space) ([][2]int64, error) {
	end := lastEnd(space)
	starts := []int64{(end/4096 + 1) * 4096, LegacyOffset}
	if starts[0] == starts[1] {
		starts = starts[:1]
	}
	sort.Slice(starts, func(i, j int) bool { return starts[i] < starts[j] })
	var found [][2]int64
	for _, start := range starts {
		inside := false
		for _, g := range space.Gaps {
			inside = inside || g[0] <= start && start+4 <= g[0]+g[1]
		}
		if !inside {
			continue
		}
		raw, err := c.Read(fmt.Sprintf("dd if=/dev/block/%s bs=512 skip=%d count=4 2>/dev/null", disk, start), -1)
		if err != nil {
			return nil, err
		}
		if len(raw) != 2048 {
			return nil, fault.New(fault.Recovery, "Incomplete MU300 region read / MU300 系统区域读取不完整")
		}
		sb := raw[1024:]
		label := sb[120:136]
		for len(label) > 0 && label[len(label)-1] == 0 {
			label = label[:len(label)-1]
		}
		if sb[56] != 0x53 || sb[57] != 0xef || string(label) != "mu300root" {
			continue
		}
		shift := binary.LittleEndian.Uint32(sb[24:])
		blocks := int64(binary.LittleEndian.Uint32(sb[4:]))
		if binary.LittleEndian.Uint32(sb[96:])&0x80 != 0 {
			blocks |= int64(binary.LittleEndian.Uint32(sb[336:])) << 32
		}
		if shift > 2 {
			return nil, fault.New(fault.Recovery, "Unsupported MU300 filesystem block size / 不支持的 MU300 文件系统块大小")
		}
		found = append(found, [2]int64{start, blocks * (1024 << shift) / 512})
	}
	return found, nil
}

// Discover is the upstream root of a disk without a mu300root entry, or nil.
func Discover(c *adb.Client, disk string, space *gpt.Space) (*Root, error) {
	headers, err := Headers(c, disk, space)
	if err != nil {
		return nil, err
	}
	var found []Root
	for _, h := range headers {
		root, err := Geometry(space, h[0], h[1])
		if err != nil {
			return nil, err
		}
		found = append(found, root)
	}
	if len(found) > 1 {
		return nil, fault.New(fault.Recovery, "Multiple upstream MU300 roots found / 检测到多个上游 MU300 系统，无法自动选择")
	}
	if len(found) == 0 {
		return nil, nil
	}
	return &found[0], nil
}

// RegionLayout is mu300_region.layout: userdata extended up to the proven filesystem's end, nothing more.
// It returns both new GPT copies, userdata's new extent and the root.
func RegionLayout(first, last []byte, total, start, size int64) ([2][]byte, gpt.Part, Root, error) {
	var none [2][]byte
	space, err := gpt.Read(first, last, total)
	if err != nil {
		return none, gpt.Part{}, Root{}, err
	}
	root, err := Geometry(space, start, size)
	if err != nil {
		return none, gpt.Part{}, Root{}, err
	}
	data, err := space.Partition("userdata")
	if err != nil {
		return none, gpt.Part{}, Root{}, err
	}
	target := data
	target.End = root.End
	updated, err := gpt.Table(first)
	if err != nil {
		return none, gpt.Part{}, Root{}, err
	}
	factor := int64(space.SectorSize / 512)
	binary.LittleEndian.PutUint64(updated[(data.N-1)*128+40:], uint64((target.End+1)/factor-1))
	a, b, err := gpt.WithTable(first, last, updated, total)
	if err != nil {
		return none, gpt.Part{}, Root{}, err
	}
	return [2][]byte{a, b}, target, root, nil
}

// MarkerPaths are the upstream system's markers for its boot-os value OS. Ubuntu's identity is its entry
// among the proof's systems (INSTALLER-MIGRATION 7.6, B5).
func MarkerPaths(os string) ([]string, error) {
	switch os {
	case "openwrt", "openwrt-luci":
		return []string{".mu300/boot-os", os + "/etc/openwrt_release"}, nil
	case "ubuntu":
		return []string{".mu300/boot-os"}, nil
	}
	return nil, fault.New(fault.Recovery, "Unsupported upstream system / 不支持的上游系统身份")
}

// IdleScript prints IDLE when no loop device is backed by DISK (upstream's normal root) and nothing holds it.
func IdleScript(disk string) string {
	return "set -e; for f in /sys/class/block/loop*/loop/backing_file; do " +
		"[ -r \"$f\" ] || continue; b=$(cat \"$f\"); " +
		"case \"$b\" in /dev/" + disk + "|/dev/block/" + disk + ") echo BUSY; exit 0;; esac; done; " +
		"[ -z \"$(ls -A /sys/class/block/" + disk + "/holders)\" ]; echo IDLE"
}

// JournalScript replays only a previously identified idle region ext4, through a bounded loop device.
func JournalScript(disk string, start, capacity int64) string {
	offset := strconv.FormatInt(start*512, 10)
	return "set -eu; [ \"$(" + IdleScript(disk) + ")\" = IDLE ]; " +
		"[ -x /system/bin/e2fsck ]; loop=$(losetup -f); " +
		"case \"$loop\" in /dev/block/loop[0-9]*|/dev/loop[0-9]*) ;; *) exit 1;; esac; " +
		"losetup -o " + offset + " -S " + strconv.FormatInt(capacity, 10) + " \"$loop\" /dev/block/" + disk + "; " +
		"trap 'losetup -d \"$loop\"' EXIT; n=${loop##*/}; " +
		"[ \"$(cat /sys/class/block/$n/loop/offset)\" = " + offset + " ]; " +
		"[ \"$(cat /sys/class/block/$n/size)\" = " + strconv.FormatInt(capacity/512, 10) + " ]; " +
		"case \"$(cat /sys/class/block/$n/loop/backing_file)\" in /dev/" + disk + "|/dev/block/" + disk + ") ;; *) exit 1;; esac; " +
		"rc=0; /system/bin/e2fsck -p -E journal_only \"$loop\" </dev/null || rc=$?; " +
		"[ \"$rc\" = 0 ] || [ \"$rc\" = 1 ]; sync"
}
