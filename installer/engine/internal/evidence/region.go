package evidence

import (
	"encoding/binary"
	"fmt"
	"sort"
	"strconv"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gpt"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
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

// header is an ext4 superblock read where a container may start: its label, and its size in 512-byte
// sectors.
type header struct {
	start, sectors int64
	label          string
}

// superblock is the ext4 superblock SB's label and size, ok false when SB is not ext4. LABELLED, when set,
// is the only label whose block size is checked (upstream's root).
func superblock(sb []byte, labelled string) (header, bool, error) {
	label := sb[120:136]
	for len(label) > 0 && label[len(label)-1] == 0 {
		label = label[:len(label)-1]
	}
	if sb[56] != 0x53 || sb[57] != 0xef || labelled != "" && string(label) != labelled {
		return header{}, false, nil
	}
	shift := binary.LittleEndian.Uint32(sb[24:])
	blocks := int64(binary.LittleEndian.Uint32(sb[4:]))
	if binary.LittleEndian.Uint32(sb[96:])&0x80 != 0 {
		blocks |= int64(binary.LittleEndian.Uint32(sb[336:])) << 32
	}
	if shift > 2 {
		return header{}, false, fault.New(fault.Recovery, "Unsupported MU300 filesystem block size / 不支持的 MU300 文件系统块大小")
	}
	return header{sectors: blocks * (1024 << shift) / 512, label: string(label)}, true, nil
}

// PreparedMarker begins the first 4 KiB of a region upstream's installer is still making room for (its
// resume.py MARKER; INSTALLER-MIGRATION 7.6, M3).
const PreparedMarker = "MU300-PREPARED-V1 "

// regionHeaders reads only upstream's two possible starts that lie inside unallocated ranges, and returns
// each ext4 there (with LABELLED, only that label's) and each start that holds upstream's unfinished
// preparation (PreparedMarker).
func regionHeaders(c *adb.Client, disk string, space *gpt.Space, labelled string) ([]header, []int64, error) {
	end := lastEnd(space)
	starts := []int64{(end/4096 + 1) * 4096, LegacyOffset}
	if starts[0] == starts[1] {
		starts = starts[:1]
	}
	sort.Slice(starts, func(i, j int) bool { return starts[i] < starts[j] })
	var found []header
	var prepared []int64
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
			return nil, nil, err
		}
		if len(raw) != 2048 {
			return nil, nil, fault.New(fault.Recovery, "Incomplete MU300 region read / MU300 系统区域读取不完整")
		}
		if strings.HasPrefix(string(raw), PreparedMarker) {
			prepared = append(prepared, start)
			continue
		}
		h, ok, err := superblock(raw[1024:], labelled)
		if err != nil {
			return nil, nil, err
		}
		if ok {
			h.start = start
			found = append(found, h)
		}
	}
	return found, prepared, nil
}

// Headers returns the (start, sectors) of each ext4 labelled exactly mu300root at upstream's two possible
// starts inside unallocated ranges.
func Headers(c *adb.Client, disk string, space *gpt.Space) ([][2]int64, error) {
	found, _, err := regionHeaders(c, disk, space, "mu300root")
	if err != nil {
		return nil, err
	}
	var out [][2]int64
	for _, h := range found {
		out = append(out, [2]int64{h.start, h.sectors})
	}
	return out, nil
}

// Candidate is a container a removal may prove on a disk without a mu300root or e5root entry
// (INSTALLER-MIGRATION 7.6): an ext4 of any label at one of upstream's raw-region starts (N 0), or in a
// GPT entry behind userdata, with its label and filesystem size in sectors.
type Candidate struct {
	Root
	Label   string
	Sectors int64
}

// Containers are what the disk holds where a container may lie (Candidates): the candidates, the region
// starts upstream's unfinished preparation holds (Prepared), and the start of a leftover ext4 header that
// lies inside upstream's region at the computed start (Leftover, 0 for none: INSTALLER-MIGRATION 7.6, M2).
type Containers struct {
	Candidates []Candidate
	Prepared   []int64
	Leftover   int64
}

// Candidates are the disk's containers: every ext4 at upstream's two starts inside unallocated ranges,
// then every ext4 in a GPT entry that starts behind userdata (read through its own node). Nothing else is
// read. Upstream looks at the computed start first: an ext4 header at the old fixed start that lies inside
// the mu300root filesystem found there is that filesystem's data (a leftover of upstream's making room),
// not a second candidate. The reverse, and any other label, stays two candidates. A region labelled
// mu5358root is none: no removal proves that system, the plan names it (FindMU5358).
func Candidates(c *adb.Client, disk string, space *gpt.Space) (Containers, error) {
	var none Containers
	regions, prepared, err := regionHeaders(c, disk, space, "")
	if err != nil {
		return none, err
	}
	computed := (lastEnd(space)/4096 + 1) * 4096
	leftover := int64(0)
	for _, h := range regions {
		if h.start == computed && h.label == "mu300root" && computed < LegacyOffset && LegacyOffset+4 <= computed+h.sectors {
			for _, inner := range regions {
				if inner.start == LegacyOffset {
					leftover = LegacyOffset
				}
			}
		}
	}
	found := Containers{Prepared: prepared, Leftover: leftover}
	for _, h := range regions {
		if h.start == leftover || h.label == mu5358Label {
			continue
		}
		found.Candidates = append(found.Candidates, Candidate{Root: Root{Name: h.label, Start: h.start,
			End: h.start + h.sectors - 1, Layout: Layout}, Label: h.label, Sectors: h.sectors})
	}
	data, err := space.Partition("userdata")
	if err != nil {
		return none, err
	}
	for _, p := range space.Parts {
		if p.Start <= data.End {
			continue
		}
		node, err := storage.PartNode(disk, p.N)
		if err != nil {
			return none, err
		}
		raw, err := c.Read(fmt.Sprintf("dd if=/dev/block/%s bs=512 skip=2 count=2 2>/dev/null", node), -1)
		if err != nil {
			return none, err
		}
		if len(raw) != 1024 {
			return none, fault.New(fault.Recovery, "Incomplete partition read / 分区读取不完整: %s", p.Name)
		}
		h, ok, err := superblock(raw, "")
		if err != nil {
			return none, err
		}
		if ok {
			found.Candidates = append(found.Candidates, Candidate{Root: Root{N: p.N, Name: p.Name, Start: p.Start,
				End: p.End}, Label: h.label, Sectors: h.sectors})
		}
	}
	return found, nil
}

// reserved are the labels of this project's and upstream's own containers.
var reserved = []string{"mu300root", "mu300sd", "e5root"}

// ThirdPartyLabel refuses a container label a third-party installation cannot have: empty, one of
// this project's or upstream's own, or one that only begins like them (INSTALLER-MIGRATION 7.6).
func ThirdPartyLabel(label string) error {
	if label == "" {
		return Unsupported("The container's filesystem has no label / 候选系统的文件系统没有标签，无法与启动镜像对应")
	}
	for _, r := range reserved {
		if label == r {
			return Unsupported("The container is labelled %s but is not that installation's / 容器标签为 %s，但不是那种安装", r, r)
		}
		if strings.HasPrefix(label, r) {
			return Unsupported("The container's label only begins like %s: %s / 容器标签只是以 %s 开头，无法确认来源: %s", r, label, r, label)
		}
	}
	return nil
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

// guidance is what a user does with an installation migration cannot remove (INSTALLER-MIGRATION 7.5).
const guidance = "Fusion cannot remove it safely; uninstall it with its own tool, or restore stock firmware, then install Fusion / " +
	"Fusion 无法安全卸载它：请先用它自己的卸载工具卸载，或恢复原厂系统，再安装 Fusion"

// Unsupported refuses an installation migration cannot remove: what was seen, then what the user does.
func Unsupported(format string, args ...any) error {
	return fault.New(fault.Recovery, "%s. %s", fmt.Sprintf(format, args...), guidance)
}

// CheckContainer refuses a container this release does not remove (INSTALLER-MIGRATION 7.5–7.6): a raw
// region or a third-party container on storage whose logical block is not 512 bytes (C5), and a label a
// third party cannot have (ThirdPartyLabel; upstream's own mu300root region passes).
func CheckContainer(sector int64, f Candidate) error {
	upstream := f.N == 0 && f.Label == "mu300root"
	if sector != 512 {
		return Unsupported("A raw region or third-party container on %d-byte logical blocks / %d 字节逻辑块存储上的裸区域或第三方容器", sector, sector)
	}
	if !upstream {
		return ThirdPartyLabel(f.Label)
	}
	return nil
}
