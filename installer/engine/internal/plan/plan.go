// Package plan decides an installation from a probe: installer/backend/service.py's plan_install, the
// read-only online F2FS eligibility of online_shrink.py (inspect, allocation, superblocks) and
// uninstall.android_volume, for the MU300 family. Nothing here writes to the device.
package plan

import (
	"bytes"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"math"
	"regexp"
	"strconv"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gpt"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/probe"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pystr"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
)

// Methods are service.METHODS.
var Methods = []string{"tf", "part", "reinstall", "image", "boot", "update", "uninstall", "expand"}

const gib = int64(1) << 30

func known(method string) bool {
	for _, m := range Methods {
		if m == method {
			return true
		}
	}
	return false
}

// Truthy is Python's bool() of a JSON value.
func Truthy(v any) bool {
	switch t := v.(type) {
	case nil:
		return false
	case bool:
		return t
	case string:
		return t != ""
	case json.Number:
		f, err := t.Float64()
		return err != nil || f != 0
	case float64:
		return t != 0
	case int64:
		return t != 0
	case int:
		return t != 0
	case []any:
		return len(t) > 0
	case map[string]any:
		return len(t) > 0
	}
	return true
}

// Size is choices["size_gib"] as plan_install accepts it: an int or float (not a bool), finite and
// positive; OK false otherwise. Absent, it is 4.
func Size(choices map[string]any) (float64, bool) {
	v, present := choices["size_gib"]
	if !present {
		return 4, true
	}
	n, ok := v.(json.Number)
	if !ok {
		return 0, false
	}
	f, err := strconv.ParseFloat(n.String(), 64)
	if err != nil || math.IsInf(f, 0) || math.IsNaN(f) || f <= 0 {
		return 0, false
	}
	return f, true
}

// SizeBytes is math.ceil(size*1024/4)*4*(1 << 20).
func SizeBytes(size float64) int64 {
	return int64(math.Ceil(size*1024/4)) * 4 * (1 << 20)
}

func intValue(v any) int64 {
	switch t := v.(type) {
	case int64:
		return t
	case int:
		return int64(t)
	case json.Number:
		n, _ := t.Int64()
		return n
	}
	return 0
}

// Ext4Capacity is service.verify_ext4_capacity: the size of the ext4 filesystem whose superblock is
// SUPERBLOCK; with EXPECTED, it must lie within 4 MiB below it.
func Ext4Capacity(superblock []byte, expected int64) (int64, error) {
	if len(superblock) < 340 || !bytes.Equal(superblock[56:58], []byte{0x53, 0xef}) {
		return 0, fault.New(fault.Invalid, "Installed filesystem is not ext4 / 已安装文件系统不是 ext4")
	}
	blocks := uint64(binary.LittleEndian.Uint32(superblock[4:])) | uint64(binary.LittleEndian.Uint32(superblock[336:]))<<32
	shift := binary.LittleEndian.Uint32(superblock[24:])
	if shift > 6 {
		return 0, fault.New(fault.Invalid, "Invalid ext4 block size")
	}
	capacity := int64(blocks * (1024 << shift))
	if capacity <= 0 {
		return 0, fault.New(fault.Invalid, "Invalid ext4 filesystem capacity / ext4 文件系统容量无效")
	}
	if expected != 0 && !(expected-(4<<20) <= capacity && capacity <= expected) {
		return 0, fault.New(fault.CapacityMismatch, "%s", fmt.Sprintf(
			"Filesystem capacity differs from allocation / 文件系统容量与分配不符: %d != %d. "+
				"Actual / 实际 %.2f GiB; expected / 预期 %.2f GiB. "+
				"OpenWrt has started, but capacity verification is incomplete. Keep the system and backups; "+
				"copy diagnostics for review. Retrying only rechecks capacity. / "+
				"OpenWrt 已启动，但容量校验未通过。请保留当前系统和备份，复制诊断日志；重试只复核容量。",
			capacity, expected, float64(capacity)/float64(gib), float64(expected)/float64(gib)))
	}
	return capacity, nil
}

var mappingSource = regexp.MustCompile(`^/dev/(?:block/)?(?:mmcblk\d+p\d+|sd[a-z]+[1-9][0-9]*|dm-\d+)$`)

func parseInt(text string) (int64, error) {
	n, err := strconv.ParseInt(pystr.Strip(text), 10, 64)
	if err != nil {
		return 0, fault.New(fault.Invalid, "invalid literal for int() with base 10: %s", pystr.Repr(pystr.Strip(text)))
	}
	return n, nil
}

// AndroidVolume is uninstall.android_volume: the filesystem Android mounts on /data and its mapping.
func AndroidVolume(c *adb.Client, device probe.Device, allowSmall bool) (*omap.Map, error) {
	inventory, _ := device.Value("storage").(storage.Inventory)
	out, err := c.Shell("readlink -f "+pystr.ShlexQuote(inventory.String("SOURCE")), true, adb.DefaultTimeout)
	if err != nil {
		return nil, err
	}
	source := pystr.Strip(out)
	if !mappingSource.MatchString(source) {
		return nil, fault.New(fault.Recovery, "Cannot identify Android data mapping / 无法确认 Android data 映射设备")
	}
	node := source[strings.LastIndex(source, "/")+1:]
	out, err = c.Shell("cat /sys/class/block/"+node+"/size", true, adb.DefaultTimeout)
	if err != nil {
		return nil, err
	}
	sectors, err := parseInt(out)
	if err != nil {
		return nil, err
	}
	mapped := sectors * 512
	raw, err := c.Read("dd if="+source+" bs=1024 skip=1 count=1 2>/dev/null", -1)
	if err != nil {
		return nil, err
	}
	if len(raw) != 1024 {
		return nil, fault.New(fault.Recovery, "Incomplete Android filesystem superblock / Android 文件系统超级块读取不完整")
	}
	var size int64
	kind := ""
	switch {
	case bytes.Equal(raw[56:58], []byte{0x53, 0xef}):
		if size, err = Ext4Capacity(raw, 0); err != nil {
			return nil, err
		}
		kind = "ext4"
	case bytes.Equal(raw[:4], []byte{0x10, 0x20, 0xf5, 0xf2}):
		shift := binary.LittleEndian.Uint32(raw[16:])
		if shift != 12 {
			return nil, fault.New(fault.Recovery, "Unsupported Android F2FS block size")
		}
		size, kind = int64(binary.LittleEndian.Uint64(raw[36:])<<shift), "f2fs"
	default:
		return nil, fault.New(fault.Recovery, "Android data is not a readable ext4/F2FS filesystem / 无法读取 Android data 的 ext4/F2FS 文件系统")
	}
	userdata := intValue(device.Value("userdata_bytes"))
	if !(0 < size && size <= mapped && mapped <= userdata) || !allowSmall && mapped-size > 4<<20 {
		return nil, fault.New(fault.Recovery, "Android filesystem/mapping capacity differs / Android 文件系统或映射容量不符: "+
			"filesystem=%d, mapped=%d, userdata=%d bytes", size, mapped, userdata)
	}
	at := 108
	if kind == "ext4" {
		at = 104
	}
	return omap.Of("source", source, "mapped_bytes", mapped, "filesystem_bytes", size, "filesystem", kind,
		"uuid", hex.EncodeToString(raw[at:at+16]), "mapping_overhead", userdata-mapped), nil
}

// F2FS superblock layout (online_shrink.py).
const (
	sbVersion, sbVersionEnd, sbCRC = 0x684, 0x784, 3072 - 4
	sbFeature, sbChecksum          = 0x884, 0x800
)

func validChecksum(sb []byte) bool {
	if binary.LittleEndian.Uint32(sb[sbFeature:])&sbChecksum == 0 {
		return true
	}
	if binary.LittleEndian.Uint32(sb[32:]) != sbCRC {
		return false
	}
	return binary.LittleEndian.Uint32(sb[sbCRC:]) == crc32le(sb[:sbCRC], 0xf2f52010)
}

// crc32le is F2FS's crc32_le seeded with its magic, without the final xor.
func crc32le(data []byte, seed uint32) uint32 {
	crc := seed
	for _, b := range data {
		crc ^= uint32(b)
		for i := 0; i < 8; i++ {
			if crc&1 != 0 {
				crc = crc>>1 ^ 0xedb88320
			} else {
				crc >>= 1
			}
		}
	}
	return crc
}

func sameSuperblock(a, b []byte) bool {
	return len(a) == 3072 && len(b) == 3072 && bytes.Equal(a[:sbVersion], b[:sbVersion]) &&
		bytes.Equal(a[sbVersionEnd:sbCRC], b[sbVersionEnd:sbCRC]) && validChecksum(a) && validChecksum(b)
}

// Superblocks checks both F2FS superblocks of the first 8 KiB of a volume and returns its geometry.
func Superblocks(raw []byte) (*omap.Map, error) {
	if len(raw) != 8192 {
		return nil, fault.New(fault.Invalid, "Incomplete F2FS superblocks / F2FS 超级块读取不完整")
	}
	a, b := raw[1024:4096], raw[5120:8192]
	if !sameSuperblock(a, b) || !bytes.Equal(a[:4], []byte{0x10, 0x20, 0xf5, 0xf2}) ||
		binary.LittleEndian.Uint32(a[16:]) != 12 || binary.LittleEndian.Uint32(a[20:]) != 9 {
		return nil, fault.New(fault.Invalid, "F2FS superblocks disagree or are unsupported / F2FS 主备超级块不一致或格式不支持")
	}
	sections := int64(binary.LittleEndian.Uint32(a[24:]))
	blocks := binary.LittleEndian.Uint64(a[36:])
	uuid := hex.EncodeToString(a[108:124])
	if !(0 < sections && sections <= 65536) || blocks < uint64(sections*512) || blocks > (math.MaxUint64)/4096 ||
		uuid == strings.Repeat("0", 32) {
		return nil, fault.New(fault.Invalid, "Invalid F2FS geometry / F2FS 几何无效")
	}
	return omap.Of("blocks", int64(blocks), "section_blocks", sections*512, "uuid", uuid), nil
}

func caught(err error) bool {
	switch fault.Of(err) {
	case fault.Invalid, fault.Recovery, fault.Encoding, fault.CapacityMismatch:
		return true
	}
	return false
}

// InspectOnline is online_shrink.inspect: whether Android can shrink its mounted F2FS online. A
// refusal is a reason, not an error; transport failures are errors.
func InspectOnline(c *adb.Client, device probe.Device) (*omap.Map, error) {
	result, err := inspectOnline(c, device)
	if err != nil {
		if caught(err) {
			return omap.Of("available", false, "reason", err.Error()), nil
		}
		return nil, err
	}
	return result, nil
}

func inspectOnline(c *adb.Client, device probe.Device) (*omap.Map, error) {
	if device.Value("encryption_type") == "block" {
		return nil, fault.New(fault.Invalid, "Legacy block encryption is not verified for online resize / 旧式块加密尚未验证在线缩容")
	}
	volume, err := AndroidVolume(c, device, true)
	if err != nil {
		return nil, err
	}
	if volume.Value("filesystem") != "f2fs" || volume.Value("mapping_overhead") != int64(0) {
		return nil, fault.New(fault.Invalid, "Online resize requires F2FS with a complete userdata mapping / 在线缩容要求 F2FS 且映射完整覆盖 userdata")
	}
	source := volume.Value("source").(string)
	node := source[strings.LastIndex(source, "/")+1:]
	inventory, _ := device.Value("storage").(storage.Inventory)
	if strings.HasPrefix(node, "dm-") {
		out, err := c.Shell(`for p in /sys/class/block/`+node+`/slaves/*; do [ -e "$p" ] && echo "${p##*/}"; done; true`, true, adb.DefaultTimeout)
		if err != nil {
			return nil, err
		}
		if slaves := pystr.Split(out); len(slaves) != 1 || slaves[0] != inventory.String("NODE") {
			return nil, fault.New(fault.Invalid, "Layered or offset encryption mapping is unsupported / 不支持多层或带偏移的加密映射")
		}
	} else if node != inventory.String("NODE") {
		return nil, fault.New(fault.Invalid, "Android mount is not the selected userdata / Android 挂载源不是所选 userdata")
	}
	raw, err := c.Read("dd if="+pystr.ShlexQuote(source)+" bs=4096 count=2 2>/dev/null", -1)
	if err != nil {
		return nil, err
	}
	geometry, err := Superblocks(raw)
	if err != nil {
		return nil, err
	}
	if geometry.Value("uuid") != volume.Value("uuid") {
		return nil, fault.New(fault.Invalid, "Filesystem identity changed while inspecting / 检查期间文件系统身份发生变化")
	}
	result := omap.Of("available", true, "volume", volume)
	for _, k := range geometry.Keys() {
		result.Set(k, geometry.Value(k))
	}
	return result, nil
}

// Allocation is online_shrink.allocation: the userdata size and F2FS block count that leave REQUESTED
// bytes behind userdata, Android keeping its data and 2 GiB to spare.
func Allocation(device probe.Device, requested int64) (*omap.Map, error) {
	info, _ := device.Value("online_shrink").(*omap.Map)
	if info == nil || info.Value("available") != true {
		return nil, fault.New(fault.Invalid, "Online resize is unavailable")
	}
	inventory, _ := device.Value("storage").(storage.Inventory)
	size := inventory.Int("SIZE")
	sectors := floorDiv(size-floorDiv(requested, 512), 2048) * 2048
	section := intValue(info.Value("section_blocks"))
	budget := floorDiv(sectors*512, 4096)
	old := intValue(info.Value("blocks"))
	blocks := old - floorDiv(old-budget+section-1, section)*section
	used := intValue(device.Value("userdata_bytes")) - intValue(device.Value("free_bytes"))
	if sectors*512 < 2*gib || blocks >= old || blocks*4096 <= used+2*gib {
		return nil, fault.New(fault.Invalid, "Insufficient free space for preserving Android / 保留 Android 数据的缩容空间不足")
	}
	return omap.Of("new_sectors", sectors, "target_blocks", blocks, "gap_start", inventory.Int("START")+sectors,
		"android_bytes", sectors*512), nil
}

// floorDiv is Python's //.
func floorDiv(a, b int64) int64 {
	q := a / b
	if (a%b != 0) && ((a < 0) != (b < 0)) {
		q--
	}
	return q
}

// NeedsOnlineInspection is the dispatcher's condition for reading the online eligibility before
// planning: a new partition with no safe GPT gap large enough, no erase requested.
func NeedsOnlineInspection(device probe.Device, choices map[string]any) bool {
	// The backend inspects before plan_install checks readiness, and fails with KeyError: 'storage' on a
	// device that is not ready; the engine leaves it to plan_install's "Device is not ready" (D22).
	if device.Value("readiness") != "ready" || choices["method"] != "part" || device.Value("existing") == true || Truthy(choices["wipe"]) ||
		choices["shrink_strategy"] == "format" {
		return false
	}
	size, ok := Size(choices)
	if !ok {
		return false
	}
	need := int64(math.Ceil(size*256)) * 4194304
	if space, ok := device.Value("gpt").(*gpt.Space); ok {
		for _, g := range space.SafeGaps {
			if g[1]*512 >= need {
				return false
			}
		}
	}
	return true
}

// Install is plan_install for the MU300 family (the userdata image method was removed: D8).
func Install(pkg map[string]any, device probe.Device, choices map[string]any) (*omap.Map, error) {
	method, _ := choices["method"].(string)
	if !known(method) {
		return nil, fault.New(fault.Invalid, "Unknown installation method")
	}
	if device.Value("readiness") != "ready" {
		return nil, fault.New(fault.Invalid, "Device is not ready / 设备尚未就绪")
	}
	switch method {
	case "expand":
		return nil, fault.New(fault.Invalid, "Expansion requires device evidence planning / 扩容需要专用的设备证据检查与扩容计划")
	case "uninstall":
		return nil, fault.New(fault.Invalid, "Uninstall requires device evidence planning / 卸载需要专用的设备证据检查与卸载计划")
	case "update":
		return nil, fault.New(fault.Invalid, "Use Reinstall with this Fusion release / 此融合版请使用重装入口")
	case "image":
		return nil, fault.New(fault.Invalid, "The userdata image installation was removed; choose an independent partition or a TF card / "+
			"userdata 镜像安装方式已移除，请选择独立分区或 TF 卡")
	}
	size, ok := Size(choices)
	if !ok {
		return nil, fault.New(fault.Invalid, "Size must be a positive number / 容量必须为正数")
	}
	sizeBytes := SizeBytes(size)
	grow := any(true)
	if method == "part" || method == "reinstall" {
		if v, present := choices["grow"]; present {
			grow = v
		}
	}
	userdata := intValue(device.Value("userdata_bytes"))
	plan := omap.Of("method", method, "wipe", false, "two_stage", false, "openwrt_bytes", sizeBytes,
		"android_bytes", userdata, "grow", grow, "target", nil, "data_impact", method)
	inventory, _ := device.Value("storage").(storage.Inventory)
	switch method {
	case "boot":
		plan.Set("openwrt_bytes", int64(0))
		plan.Set("target", "misc")
		plan.Set("temporary", true)
	case "tf":
		tf := device.Value("tf")
		if !Truthy(tf) {
			return nil, fault.New(fault.Invalid, "No TF card / 未检测到 TF 卡")
		}
		plan.Set("target", tf)
		plan.Set("openwrt_bytes", device.Value("tf_bytes"))
		plan.Set("target_identity", device.Value("tf_identity"))
		if intValue(device.Value("tf_bytes")) < 2*gib {
			return nil, fault.New(fault.Invalid, "TF target is smaller than the system image / TF 分区小于系统镜像")
		}
	case "reinstall":
		if device.Value("existing") != true {
			return nil, fault.New(fault.Invalid, "No existing internal partition / 没有可重装的内置分区")
		}
		plan.Set("target", inventory.Value("ROOT"))
		plan.Set("openwrt_bytes", inventory.Int("ROOT_SIZE")*512)
	default:
		if device.Value("existing") == true {
			return nil, fault.New(fault.Invalid, "Internal partition exists; choose update or reinstall / 已存在内置分区，请选择更新或重装")
		}
		if sizeBytes < 2*gib {
			return nil, fault.New(fault.Invalid, "OpenWrt needs at least 2 GiB / OpenWrt 至少需要 2 GiB")
		}
		space, _ := device.Value("gpt").(*gpt.Space)
		if space == nil || len(space.Empty) == 0 {
			return nil, fault.New(fault.Invalid, "No unused GPT entry / GPT 没有可用分区条目")
		}
		found := false
		var best [2]int64 // (size, start), Python's max over the tuples
		for _, g := range space.SafeGaps {
			if g[1]*512 >= sizeBytes {
				if !found || g[1] > best[0] || g[1] == best[0] && g[0] > best[1] {
					best, found = [2]int64{g[1], g[0]}, true
				}
			}
		}
		if found {
			plan.Set("gap_start", best[1])
			plan.Set("target", "GPT unallocated space")
			plan.Set("two_stage", false)
			return plan, nil
		}
		online, _ := device.Value("online_shrink").(*omap.Map)
		if online == nil {
			online = omap.New()
		}
		reason := online.Value("reason")
		available := Truthy(online.Value("available"))
		if available && !Truthy(choices["wipe"]) && choices["shrink_strategy"] != "format" {
			geometry, err := Allocation(device, sizeBytes)
			if err == nil {
				for _, k := range geometry.Keys() {
					plan.Set(k, geometry.Value(k))
				}
				plan.Set("shrink_strategy", "online-f2fs")
				plan.Set("target", "Android online F2FS shrink")
				plan.Set("two_stage", true)
				return plan, nil
			}
			if !caught(err) {
				return nil, err
			}
			reason = err.Error()
		}
		wipe := device.Value("encrypted") == true || Truthy(choices["wipe"]) || available && Truthy(reason)
		android := userdata - sizeBytes
		used := userdata - intValue(device.Value("free_bytes"))
		if android < 2*gib || !wipe && android < used+2*gib {
			return nil, fault.New(fault.Invalid, "Insufficient Android retained space / Android 保留空间不足")
		}
		plan.Set("wipe", wipe)
		plan.Set("two_stage", wipe)
		plan.Set("android_bytes", android)
		plan.Set("target", "userdata shrink")
		plan.Set("offline", true)
		if Truthy(reason) {
			plan.Set("online_unavailable", reason)
		}
	}
	return plan, nil
}
