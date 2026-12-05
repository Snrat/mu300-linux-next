package plan

import (
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// floored is division rounded down, the R2 formula's operator.
func floored(a, b int64) int64 {
	q := a / b
	if a%b != 0 && (a < 0) != (b < 0) {
		q--
	}
	return q
}

// r2Allocation is the R2 formula of the online resize's allocation, with division rounded down: whether it
// fits, and userdata's new sectors and F2FS blocks.
func r2Allocation(size, requested, section, old, used int64) (bool, int64, int64) {
	sectors := floored(size-floored(requested, 512), 2048) * 2048
	budget := floored(sectors*512, 4096)
	blocks := old - floored(old-budget+section-1, section)*section
	if sectors*512 < 2*gib || blocks >= old || blocks*4096 <= used+2*gib {
		return false, 0, 0
	}
	return true, sectors, blocks
}

func onlineDevice(size, start, userdata, free, old, section int64) *txn.Device {
	inventory := storage.NewInventory()
	inventory.Set("SIZE", size)
	inventory.Set("START", start)
	return &txn.Device{Storage: inventory, UserdataBytes: userdata, FreeBytes: free,
		OnlineShrink: omap.Of("available", true, "blocks", old, "section_blocks", section)}
}

// The allocation, written with plain division and its limits checked first, decides as the R2 formula does
// over sizes around each limit, also where the formula's operands are negative (more requested than
// userdata has, a budget beyond the filesystem).
func TestAllocationMatchesR2(t *testing.T) {
	const mib = 1 << 20
	userdata := int64(8 * gib)
	size := userdata / 512
	compared, fitting := 0, 0
	for _, requested := range []int64{1, 512 * mib, 2 * gib, 4*gib - 1, 6 * gib, 6*gib + 1, 8 * gib, 9 * gib, 20 * gib} {
		for _, old := range []int64{1, 1000, (4*gib - 4096) / 4096, 4 * gib / 4096, (6*gib + 4096) / 4096, userdata / 4096, 3 * gib} {
			for _, section := range []int64{1, 512, 4096, 1 << 20} {
				for _, free := range []int64{0, gib, 5 * gib, userdata} {
					d := onlineDevice(size, 4096, userdata, free, old, section)
					got, err := Allocation(d, requested)
					ok, sectors, blocks := r2Allocation(size, requested, section, old, userdata-free)
					compared++
					if ok != (err == nil) {
						t.Fatalf("requested %d old %d section %d free %d: fits %v, got %v", requested, old, section, free, ok, err)
					}
					if !ok {
						continue
					}
					fitting++
					if got.Int("new_sectors") != sectors || got.Int("target_blocks") != blocks ||
						got.Int("gap_start") != 4096+sectors || got.Int("android_bytes") != sectors*512 {
						t.Fatalf("requested %d old %d section %d free %d: %v, want %d %d", requested, old, section, free,
							got.Keys(), sectors, blocks)
					}
				}
			}
		}
	}
	if fitting == 0 || fitting == compared {
		t.Fatalf("%d of %d fit: the grid misses a limit", fitting, compared)
	}
	// a section of no blocks is refused (the R2 formula divided by it)
	if _, err := Allocation(onlineDevice(size, 4096, userdata, 0, userdata/4096, 0), 2*gib); err == nil {
		t.Error("a zero section was allowed")
	}
}
