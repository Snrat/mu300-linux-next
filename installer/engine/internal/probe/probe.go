// Package probe is the read-only look at an Android device before any plan: installer/backend/
// adapter.py's probe and read_gpt for the MU300 family. It never writes to the device. The result map
// is the protocol's "probe" result, key for key.
package probe

import (
	"bytes"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/evidence"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gpt"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/profile"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pystr"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
)

// Methods are the installation methods a probe prepares for.
var Methods = []string{"tf", "part", "reinstall", "image", "boot", "uninstall", "expand"}

// tfScript finds a single removable card (the adapter appends it to the inventory).
const tfScript = `
cards=""; for p in /sys/class/block/mmcblk*; do k=${p##*/}; case $k in *p[0-9]*|*boot*) continue;; esac; [ "$(cat "$p/device/type" 2>/dev/null)" = SD ] && cards="$cards $k"; done; set -- $cards; if [ "$#" -eq 1 ]; then if [ -b /dev/block/"${1}p1" ]; then echo TF=/dev/block/"${1}p1"; elif [ -b /dev/block/"$1" ]; then echo TF=/dev/block/"$1"; fi; fi; true`

// Device is the probe's result, its keys in the backend's order.
type Device = *omap.Map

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
		return omap.Of("serial", serial, "readiness", "android_boot"), nil
	}
	if entry.State != "device" {
		readiness := "android_boot"
		if entry.State == "unauthorized" {
			readiness = "debug_authorization"
		}
		return omap.Of("serial", serial, "readiness", readiness), nil
	}
	props, err := c.Properties()
	if err != nil {
		return nil, err
	}
	device := omap.Of("serial", serial, "model", props["ro.product.model"], "board", props["ro.product.device"],
		"system", "Android", "slot", props["ro.boot.slot_suffix"], "root", false, "readiness", "android_boot")
	out, err := c.Shell("cat /proc/sys/kernel/random/boot_id", false, adb.DefaultTimeout)
	if err != nil {
		return nil, err
	}
	device.Set("boot_id", pystr.Strip(out))
	if props["sys.boot_completed"] != "1" {
		return device, nil
	}
	if out, err = c.Shell("settings get secure user_setup_complete", false, adb.DefaultTimeout); err != nil {
		return nil, err
	}
	if pystr.Strip(out) == "0" {
		device.Set("readiness", "android_setup")
		return device, nil
	}
	status, err := c.RootStatus()
	if err != nil {
		return nil, err
	}
	device.Set("root", status == "ready")
	device.Set("readiness", status)
	if status != "ready" {
		return device, nil
	}
	device.Set("platform", props["ro.board.platform"])
	name, warning := profile.Android(props["ro.product.model"], props["ro.product.device"], props["ro.board.platform"], p.Profile)
	device.Set("profile", name)
	if warning != nil {
		device.Set("model_mismatch", warning)
	}
	inventory, err := Inventory(c, p)
	if err != nil {
		return nil, err
	}
	state, kind := props["ro.crypto.state"], props["ro.crypto.type"]
	source := inventory.String("SOURCE")
	encrypted := state == "encrypted" || kind == "file" || kind == "block" ||
		strings.HasPrefix(source, "/dev/block/dm-") || strings.HasPrefix(source, "/dev/mapper/")
	device.Set("cid", inventory.Value("CID"))
	device.Set("storage", inventory)
	device.Set("encrypted", encrypted)
	device.Set("encryption_state", state)
	device.Set("encryption_type", kind)
	device.Set("existing", inventory.String("ROOT") != "")
	device.Set("tf", inventory.Value("TF"))
	device.Set("userdata_bytes", inventory.Int("SIZE")*512)
	device.Set("free_bytes", inventory.Int("FREE")*1024)
	if method == "tf" && inventory.String("TF") != "" {
		if err := tfDetails(c, device, inventory.String("TF")); err != nil {
			return nil, err
		}
	}
	if node := inventory.String("ROOT"); node != "" {
		out, err := c.Shell("cat /sys/class/block/"+node+"/start /sys/class/block/"+node+"/size", true, adb.DefaultTimeout)
		if err != nil {
			return nil, err
		}
		fields := pystr.Split(out)
		if len(fields) != 2 {
			return nil, fault.New(fault.Invalid, "not enough values to unpack (expected 2, got %d)", len(fields))
		}
		for i, key := range []string{"ROOT_START", "ROOT_SIZE"} {
			n, err := strconv.ParseInt(fields[i], 10, 64)
			if err != nil {
				return nil, fault.New(fault.Invalid, "invalid literal for int() with base 10: %s", pystr.Repr(fields[i]))
			}
			inventory.Set(key, n)
		}
	}
	if method != "boot" && gptScan {
		space, err := ReadGPT(c, inventory)
		if err != nil {
			return nil, err
		}
		device.Set("gpt", space)
		if method == "uninstall" && inventory.String("ROOT") == "" {
			// upstream MU300's ext4 behind userdata, without a GPT entry
			disk, err := storage.DiskNode(inventory.String("NODE"))
			if err != nil {
				return nil, err
			}
			region, err := evidence.Discover(c, disk, space)
			if err != nil {
				return nil, err
			}
			if region != nil {
				inventory.Set("ROOT", disk)
				inventory.Set("ROOT_LAYOUT", evidence.Layout)
				inventory.Set("ROOT_START", region.Start)
				inventory.Set("ROOT_SIZE", region.End-region.Start+1)
				device.Set("existing", true)
			}
		}
		if method == "expand" {
			// the reclaimable space right after userdata, which the expansion plan offers
			_, summary, err := evidence.InspectSpace(c, inventory, space)
			if err != nil {
				return nil, err
			}
			device.Set("space", summary)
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
	sectors, err := strconv.ParseInt(pystr.Strip(out), 10, 64)
	if err != nil {
		return fault.New(fault.Invalid, "invalid literal for int() with base 10: %s", pystr.Repr(pystr.Strip(out)))
	}
	device.Set("tf_bytes", sectors*512)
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
	device.Set("tf_identity", omap.Of("cid", pystr.Strip(cid), "sectors", sectors, "start", pystr.Strip(start)))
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
		for _, offset := range offsets {
			raw, err := c.Read(fmt.Sprintf("dd if=%s bs=512 skip=%d count=4 2>/dev/null", path, offset), -1)
			if err != nil {
				return nil, err
			}
			if len(raw) != 2048 {
				return nil, fault.New(fault.Invalid, "Incomplete free-space signature read")
			}
			kind := ""
			if bytes.Equal(raw[1080:1082], []byte{0x53, 0xef}) {
				kind = "ext4"
			} else if bytes.Equal(raw[1024:1028], []byte{0x10, 0x20, 0xf5, 0xf2}) {
				kind = "f2fs"
			}
			if kind != "" {
				space.GapSignatures = append(space.GapSignatures, gpt.Signature{Offset: offset, Kind: kind})
				occupied = true
			}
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
