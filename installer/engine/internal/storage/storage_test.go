package storage

import (
	"os"
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/vectortest"
)

type vectors struct {
	Inventory []struct {
		Name   string            `json:"name"`
		Expect vectortest.Expect `json:"expect"`
	} `json:"inventory"`
	Parse []struct {
		Name   string            `json:"name"`
		Text   string            `json:"text"`
		Expect vectortest.Expect `json:"expect"`
	} `json:"parse"`
	DiskNode []struct {
		Name   string            `json:"name"`
		Node   string            `json:"node"`
		Expect vectortest.Expect `json:"expect"`
	} `json:"disk_node"`
	HeaderCommands []struct {
		Name string `json:"name"`
		Info struct {
			Node       string `json:"NODE"`
			DiskSize   int64  `json:"DISK_SIZE"`
			SectorSize *int64 `json:"SECTOR_SIZE"`
		} `json:"info"`
		Expect vectortest.Expect `json:"expect"`
	} `json:"header_commands"`
}

func load(t *testing.T) vectors {
	var v vectors
	vectortest.Load(t, "testdata/vectors.json", &v)
	return v
}

func TestInventoryScript(t *testing.T) {
	source, err := os.ReadFile("../../../runtime/storage-mu300.sh")
	if err != nil {
		t.Fatal(err)
	}
	library, err := Library(string(source))
	if err != nil {
		t.Fatal(err)
	}
	for _, v := range load(t).Inventory {
		vectortest.Check(t, v.Name, v.Expect, InventoryScript(library), nil)
	}
	if _, err := Library("no functions here"); err == nil {
		t.Error("a library without the mu300 functions was accepted")
	}
}

func TestParseInventory(t *testing.T) {
	for _, v := range load(t).Parse {
		got, err := ParseInventory(v.Text)
		vectortest.Check(t, v.Name, v.Expect, got, err)
	}
}

func TestDiskNode(t *testing.T) {
	for _, v := range load(t).DiskNode {
		got, err := DiskNode(v.Node)
		vectortest.Check(t, v.Name, v.Expect, got, err)
	}
}

// TestPartNode checks storage.part_node's answers.
func TestPartNode(t *testing.T) {
	for _, c := range []struct {
		disk   string
		number int
		want   string
	}{{"mmcblk0", 75, "mmcblk0p75"}, {"sda", 12, "sda12"}, {"mmcblk12", 1, "mmcblk12p1"}, {"mmcblk0", 0, ""},
		{"sda", -1, ""}, {"vda", 1, ""}, {"sda1", 2, ""}, {"mmcblk0p1", 2, ""}, {"", 1, ""}} {
		got, err := PartNode(c.disk, c.number)
		if c.want == "" {
			if err == nil || err.Error() != "Invalid disk/partition number / 磁盘或分区号无效" {
				t.Errorf("PartNode(%q, %d) = %q, %v; want the ValueError", c.disk, c.number, got, err)
			}
		} else if err != nil || got != c.want {
			t.Errorf("PartNode(%q, %d) = %q, %v; want %q", c.disk, c.number, got, err, c.want)
		}
	}
}

func TestHeaderCommands(t *testing.T) {
	for _, v := range load(t).HeaderCommands {
		inventory := NewInventory()
		inventory.SetText("NODE", v.Info.Node)
		inventory.SetInt("DISK_SIZE", v.Info.DiskSize)
		if v.Info.SectorSize != nil {
			inventory.SetInt("SECTOR_SIZE", *v.Info.SectorSize)
		}
		primary, backup, err := HeaderCommands(inventory)
		vectortest.Check(t, v.Name, v.Expect, []string{primary, backup}, err)
	}
}

// TestProductLibraryIsTheBackends: the engine runs the product's desktop/storage-lib.sh (packaged from
// rootfs/overlay/opt/mu300/lib/storage.sh); the backend runs installer/runtime/storage-mu300.sh. The
// inventory they send must be the same text, so the two files must be the same (contract D21).
func TestProductLibraryIsTheBackends(t *testing.T) {
	product, err := os.ReadFile("../../../../rootfs/overlay/opt/mu300/lib/storage.sh")
	if err != nil {
		t.Fatal(err)
	}
	backend, err := os.ReadFile("../../../runtime/storage-mu300.sh")
	if err != nil {
		t.Fatal(err)
	}
	if string(product) != string(backend) {
		t.Fatal("rootfs/overlay/opt/mu300/lib/storage.sh and installer/runtime/storage-mu300.sh differ")
	}
}
