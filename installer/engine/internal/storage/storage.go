// Package storage is the one topology and identity contract of the eMMC and UFS installation paths:
// installer/backend/storage.py. The shell library it wraps (storage-mu300.sh) comes from the verified
// product (desktop/storage-lib.sh, the same file as installer/runtime/storage-mu300.sh), never from
// this program.
package storage

import (
	"fmt"
	"regexp"
	"strconv"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pystr"
)

var diskNode = regexp.MustCompile(`^(?:(mmcblk[0-9]+)p[1-9][0-9]*|(sd[a-z]+)[1-9][0-9]*)$`)

// DiskNode is the disk of partition NODE (mmcblk0p75 -> mmcblk0, sda12 -> sda).
func DiskNode(node string) (string, error) {
	m := diskNode.FindStringSubmatch(node)
	if m == nil {
		return "", fault.New(fault.Invalid, "%s", "Invalid internal partition / 内置分区节点无效: "+node)
	}
	return m[1] + m[2], nil
}

var diskName = regexp.MustCompile(`^(?:mmcblk[0-9]+|sd[a-z]+)$`)

// PartNode is partition NUMBER of DISK (mmcblk0, 75 -> mmcblk0p75; sda, 12 -> sda12).
func PartNode(disk string, number int) (string, error) {
	if !diskName.MatchString(disk) || number < 1 {
		return "", fault.New(fault.Invalid, "Invalid disk/partition number / 磁盘或分区号无效")
	}
	if strings.HasPrefix(disk, "mmcblk") {
		return disk + "p" + strconv.Itoa(number), nil
	}
	return disk + strconv.Itoa(number), nil
}

var functions = []string{"parent", "part", "disk", "identity", "kind", "sector_size"}

// Library is storage.library for the MU300 family: SOURCE (storage-mu300.sh) and the openwrt_storage_*
// names the inventory uses.
func Library(source string) (string, error) {
	for _, name := range functions {
		if !strings.Contains(source, "mu300_storage_"+name+"()") {
			return "", fault.New(fault.Invalid, "Storage library does not match the selected family")
		}
	}
	lines := make([]string, len(functions))
	for i, name := range functions {
		lines[i] = "openwrt_storage_" + name + "() { mu300_storage_" + name + ` "$@"; }`
	}
	return source + "\n" + strings.Join(lines, "\n") + "\n", nil
}

// inventoryBody is the shell text storage.inventory_script appends for the MU300 family.
const inventoryBody = `
set -e
d=$(readlink -f /dev/block/by-name/userdata)
n=${d##*/}
b=$(openwrt_storage_parent "$n")
[ "$(openwrt_storage_part userdata "$b")" = "$n" ]
echo NODE=$n
echo DISK=$b
echo STORAGE_KIND=$(openwrt_storage_kind "$b")
case $(openwrt_storage_kind "$b") in ufs) echo IDENTITY_KIND=ufs-sysfs-v1 ;; emmc) echo IDENTITY_KIND=mmc-cid ;; esac
echo CID=$(openwrt_storage_identity "$b")
echo SECTOR_SIZE=$(openwrt_storage_sector_size "$b")
echo START=$(cat /sys/class/block/$n/start)
echo SIZE=$(cat /sys/class/block/$n/size)
echo DISK_SIZE=$(cat /sys/class/block/$b/size)
echo FREE=$(df -Pk /data | tail -n1 | awk '{print $4}')
echo STATE=$(getprop ro.crypto.state)
echo TYPE=$(getprop ro.crypto.type)
echo SOURCE=$(awk '$2=="/data" {print $1;exit}' /proc/mounts)
echo MAGIC=$(dd if="$d" bs=1 skip=1024 count=4 2>/dev/null | od -An -tx1 | tr -d ' \n')
echo EXT=$(dd if="$d" bs=1 skip=1080 count=2 2>/dev/null | od -An -tx1 | tr -d ' \n')
for label in mu300root e5root; do
    candidate=$(openwrt_storage_part "$label" "$b") || continue
    [ -z "${root_found:-}" ] || { echo 'Multiple installed OpenWrt roots' >&2; exit 1; }
    root_found=$candidate
    echo ROOT=$candidate
done
`

// InventoryScript is storage.inventory_script for the MU300 family, LIBRARY being Library's result.
func InventoryScript(library string) string {
	return library + "\necho FAMILY=mu300\n" + inventoryBody
}

// Inventory is parse_inventory's result: every KEY=VALUE line in order, the geometry as integers.
type Inventory struct{ *omap.Map }

// NewInventory is an empty inventory.
func NewInventory() Inventory { return Inventory{omap.New()} }

// String returns the text value of KEY ("" when absent or not text).
func (i Inventory) String(key string) string {
	s, _ := i.Value(key).(string)
	return s
}

// Int returns the integer value of KEY.
func (i Inventory) Int(key string) int64 {
	n, _ := i.Value(key).(int64)
	return n
}

func (i Inventory) text(key string) (string, bool) {
	s, ok := i.Value(key).(string)
	return s, ok
}

// pyInt is int(text) of a str: surrounding whitespace allowed, an optional sign, decimal digits.
func pyInt(text string) (int64, error) {
	s := pystr.Strip(text)
	digits := strings.TrimLeft(s, "+-")
	if len(s)-len(digits) > 1 || digits == "" || strings.Trim(digits, "0123456789_") != "" ||
		strings.HasPrefix(digits, "_") || strings.HasSuffix(digits, "_") || strings.Contains(digits, "__") {
		return 0, fault.New(fault.Invalid, "invalid literal for int() with base 10: %s", pystr.Repr(text))
	}
	n, err := strconv.ParseInt(strings.ReplaceAll(s, "_", ""), 10, 64)
	if err != nil {
		return 0, fault.New(fault.Invalid, "invalid literal for int() with base 10: %s", pystr.Repr(text))
	}
	return n, nil
}

// ParseInventory checks an inventory's output: its identity, topology and geometry.
func ParseInventory(text string) (Inventory, error) {
	result := NewInventory()
	for _, line := range pystr.SplitLines(text) {
		if key, value, ok := strings.Cut(line, "="); ok {
			result.Set(key, value)
		}
	}
	node, ok := result.text("NODE")
	if !ok {
		return Inventory{}, fault.MissingKey("NODE")
	}
	disk, err := DiskNode(node)
	if err != nil {
		return Inventory{}, err
	}
	cid, _ := result.text("CID")
	if d, present := result.text("DISK"); present && d != disk || !regexp.MustCompile(`^[a-f0-9]{32}$`).MatchString(cid) {
		return Inventory{}, fault.New(fault.Invalid, "Cannot establish storage identity / 无法确认存储身份")
	}
	kind := "emmc"
	if k, present := result.text("STORAGE_KIND"); present {
		kind = k
	}
	if kind != "emmc" && kind != "ufs" || (kind == "emmc") != strings.HasPrefix(disk, "mmcblk") {
		return Inventory{}, fault.New(fault.Invalid, "Storage type/topology differs / 存储类型与拓扑不匹配")
	}
	result.Set("DISK", disk)
	result.Set("STORAGE_KIND", kind)
	family := "e5"
	if f, present := result.text("FAMILY"); present {
		family = f
	}
	if kind == "ufs" && family == "e5" && result.Value("IDENTITY_KIND") != "ufs-descriptor-v1" {
		return Inventory{}, fault.New(fault.Invalid, "UFS raw descriptor identity is required / UFS 必须使用原始描述符身份")
	}
	sector := int64(512)
	if s, present := result.text("SECTOR_SIZE"); present {
		if sector, err = pyInt(s); err != nil {
			return Inventory{}, err
		}
	}
	result.Set("SECTOR_SIZE", sector)
	if sector != 512 && sector != 4096 {
		return Inventory{}, fault.New(fault.Invalid, "Unsupported storage logical block size / 不支持的存储逻辑块大小")
	}
	for _, key := range []string{"START", "SIZE", "DISK_SIZE", "FREE"} {
		s, present := result.text(key)
		if !present {
			return Inventory{}, fault.MissingKey(key)
		}
		n, err := pyInt(s)
		if err != nil {
			return Inventory{}, err
		}
		result.Set(key, n)
		if n < 0 {
			return Inventory{}, fault.New(fault.Invalid, "Invalid storage geometry / 存储范围无效")
		}
	}
	factor := sector / 512
	for _, key := range []string{"START", "SIZE", "DISK_SIZE"} {
		if result.Int(key)%factor != 0 {
			return Inventory{}, fault.New(fault.Invalid, "Storage alignment differs / 存储对齐不匹配")
		}
	}
	if result.Int("SIZE") == 0 || result.Int("START")+result.Int("SIZE") > result.Int("DISK_SIZE") {
		return Inventory{}, fault.New(fault.Invalid, "Partition exceeds its disk / 分区超出所在磁盘范围")
	}
	if root, present := result.text("ROOT"); present && root != "" {
		rootDisk, err := DiskNode(root)
		if err != nil {
			return Inventory{}, err
		}
		if rootDisk != disk {
			return Inventory{}, fault.New(fault.Invalid, "Root is on another disk / 根分区不在同一磁盘")
		}
	}
	return result, nil
}

// HeaderCommands are the reads of the primary (LBA 1) and backup (last LBA) GPT headers.
func HeaderCommands(inventory Inventory) (string, string, error) {
	disk, err := DiskNode(inventory.String("NODE"))
	if err != nil {
		return "", "", err
	}
	block := int64(512)
	if s, ok := inventory.Value("SECTOR_SIZE").(int64); ok {
		block = s
	}
	path := "/dev/block/" + disk
	return fmt.Sprintf("dd if=%s bs=%d skip=1 count=1 2>/dev/null", path, block),
		fmt.Sprintf("dd if=%s bs=%d skip=%d count=1 2>/dev/null", path, block, inventory.Int("DISK_SIZE")/(block/512)-1), nil
}
