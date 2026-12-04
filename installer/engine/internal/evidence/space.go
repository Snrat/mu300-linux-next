package evidence

import (
	"encoding/binary"
	"fmt"
	"sort"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gpt"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
)

// DescribeSpace is expand_space.describe: every unallocated range of the disk (unaligned GPT holes too)
// and how much of the one right after userdata an expansion can take. A range holding an old filesystem,
// one not adjacent to userdata, or one too small after alignment is not recoverable.
func DescribeSpace(space *gpt.Space, inventory storage.Inventory) (*omap.Map, error) {
	data, err := space.Partition("userdata")
	if err != nil {
		return nil, err
	}
	block := space.SectorSize
	factor := int64(block / 512)
	first := int64(binary.LittleEndian.Uint64(space.First[block+40:])) * factor
	last := (int64(binary.LittleEndian.Uint64(space.First[block+48:])) + 1) * factor
	parts := append([]gpt.Part(nil), space.Parts...)
	sort.SliceStable(parts, func(i, j int) bool { return parts[i].Start < parts[j].Start })
	parts = append(parts, gpt.Part{Start: last, End: last - 1})
	unit := max(8, factor)
	rows := []any{}
	var unallocated, recoverableTotal int64
	at := first
	for _, item := range parts {
		if item.Start > at {
			end := item.Start
			adjacent := at == data.End+1
			occupied := false
			for _, s := range space.GapSignatures {
				occupied = occupied || at <= s.Offset && s.Offset < end
			}
			limit := end / unit * unit
			recoverable := int64(0)
			if adjacent && !occupied {
				recoverable = max(0, limit-at) * 512
			}
			reason := ""
			switch {
			case occupied:
				reason = "filesystem"
			case !adjacent:
				reason = "not_adjacent"
			case recoverable == 0:
				reason = "alignment"
			}
			rows = append(rows, omap.Of("start", at, "sectors", end-at, "start_bytes", at*512, "bytes", (end-at)*512,
				"recoverable_bytes", recoverable, "reason", reason))
			unallocated += (end - at) * 512
			recoverableTotal += recoverable
		}
		at = item.End + 1
	}
	kind, _ := inventory.Get("STORAGE_KIND")
	if kind == nil {
		kind = ""
	}
	return omap.Of("disk_bytes", inventory.Int("DISK_SIZE")*512, "userdata_bytes", (data.End-data.Start+1)*512,
		"unallocated_bytes", unallocated, "recoverable_bytes", recoverableTotal, "gaps", rows,
		"userdata_node", inventory.String("NODE"), "storage_kind", kind), nil
}

// InspectSpace is expand_space.inspect_space: SPACE with the old filesystems an expansion must not
// swallow added to its signatures (upstream MU300 roots, and a filesystem at each unaligned gap start),
// and its description.
func InspectSpace(c *adb.Client, inventory storage.Inventory, space *gpt.Space) (*gpt.Space, *omap.Map, error) {
	info := *space
	info.GapSignatures = append([]gpt.Signature{}, space.GapSignatures...)
	disk, err := storage.DiskNode(inventory.String("NODE"))
	if err != nil {
		return nil, nil, err
	}
	// space recovery never swallows an upstream filesystem at the next boundary after userdata
	found, err := Headers(c, disk, &info)
	if err != nil {
		return nil, nil, err
	}
	for _, h := range found {
		info.GapSignatures = append(info.GapSignatures, gpt.Signature{Offset: h[0], Kind: "ext4"})
	}
	summary, err := DescribeSpace(&info, inventory)
	if err != nil {
		return nil, nil, err
	}
	for _, row := range summary.Value("gaps").([]any) {
		r := row.(*omap.Map)
		at, sectors := r.Value("start").(int64), r.Value("sectors").(int64)
		if at%2048 == 0 || sectors < 4 {
			continue
		}
		raw, err := c.Read(fmt.Sprintf("dd if=/dev/block/%s bs=512 skip=%d count=4 2>/dev/null", disk, at), -1)
		if err != nil {
			return nil, nil, err
		}
		if len(raw) != 2048 {
			return nil, nil, fault.New(fault.Recovery, "Free-space signature read is incomplete / 空闲空间签名读取不完整")
		}
		switch {
		case raw[1080] == 0x53 && raw[1081] == 0xef:
			info.GapSignatures = append(info.GapSignatures, gpt.Signature{Offset: at, Kind: "ext4"})
		case raw[1024] == 0x10 && raw[1025] == 0x20 && raw[1026] == 0xf5 && raw[1027] == 0xf2:
			info.GapSignatures = append(info.GapSignatures, gpt.Signature{Offset: at, Kind: "f2fs"})
		}
	}
	if summary, err = DescribeSpace(&info, inventory); err != nil {
		return nil, nil, err
	}
	return &info, summary, nil
}
