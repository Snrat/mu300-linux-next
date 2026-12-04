package removal

import (
	"bytes"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"fmt"
	"os"
	"path"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/boot"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gpt"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pkg"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/plan"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/probe"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pyjson"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pystr"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
)

func digest(data []byte) string { s := sha256.Sum256(data); return hex.EncodeToString(s[:]) }

// linuxType is the GPT type of a Linux filesystem partition.
var linuxType = []byte{0xaf, 0x3d, 0xc6, 0x0f, 0x83, 0x84, 0x72, 0x47, 0x8e, 0x79, 0x3d, 0x69, 0xd8, 0x47, 0x7d, 0xe4}

// DeviceLayout is uninstall.device_layout: only this root's entry removed, userdata extended only into the
// root's extent when it follows userdata. A new, bounded allocation, never a reconstruction of history.
// It returns both new GPT copies, userdata's extent afterwards, the root, and whether userdata grows.
func DeviceLayout(first, last []byte, sectors int64, name string) ([2][]byte, gpt.Part, gpt.Part, bool, error) {
	var none [2][]byte
	space, err := gpt.Read(first, last, sectors)
	if err != nil {
		return none, gpt.Part{}, gpt.Part{}, false, err
	}
	data, err := space.Partition("userdata")
	if err != nil {
		return none, gpt.Part{}, gpt.Part{}, false, err
	}
	root, err := space.Partition(name)
	if err != nil {
		return none, gpt.Part{}, gpt.Part{}, false, err
	}
	updated, err := gpt.Table(first)
	if err != nil {
		return none, gpt.Part{}, gpt.Part{}, false, err
	}
	entry := append([]byte(nil), updated[(root.N-1)*128:root.N*128]...)
	if !bytes.Equal(entry[:16], linuxType) || bytes.Equal(entry[16:32], make([]byte, 16)) ||
		!bytes.Equal(entry[48:56], make([]byte, 8)) || root.Start%2048 != 0 || (root.End+1)%2048 != 0 ||
		root.End-root.Start+1 < 4194304 {
		return none, gpt.Part{}, gpt.Part{}, false, fault.New(fault.Recovery, "Unsupported OpenWrt partition type, identity or alignment / OpenWrt 分区类型、身份或对齐方式不受支持")
	}
	for _, p := range space.Parts {
		if p.N != root.N && bytes.Equal(updated[(p.N-1)*128+16:(p.N-1)*128+32], entry[16:32]) {
			return none, gpt.Part{}, gpt.Part{}, false, fault.New(fault.Recovery, "OpenWrt partition GUID is duplicated / OpenWrt 分区 GUID 存在重复")
		}
	}
	expands := root.Start == data.End+1
	target := data
	if expands {
		target.End = root.End
	}
	copy(updated[(root.N-1)*128:root.N*128], make([]byte, 128))
	factor := int64(space.SectorSize / 512)
	binary.LittleEndian.PutUint64(updated[(data.N-1)*128+40:], uint64((target.End+1)/factor-1))
	a, b, err := gpt.WithTable(first, last, updated, sectors)
	if err != nil {
		return none, gpt.Part{}, gpt.Part{}, false, err
	}
	return [2][]byte{a, b}, target, root, expands, nil
}

var dataSource = regexp.MustCompile(`^/dev/(?:block/)?(?:mmcblk\d+p\d+|sd[a-z]+[1-9][0-9]*|dm-\d+)$`)

// Volume is uninstall.android_volume: Android data's mapping and its ext4 or F2FS, which must fill it
// (within 4 MiB unless ALLOWSMALL).
func Volume(c *adb.Client, device probe.Device, allowSmall bool) (*omap.Map, error) {
	inventory, _ := device.Value("storage").(storage.Inventory)
	out, err := c.Shell("readlink -f "+pystr.ShlexQuote(inventory.String("SOURCE")), true, adb.DefaultTimeout)
	if err != nil {
		return nil, err
	}
	source := pystr.Strip(out)
	if !dataSource.MatchString(source) {
		return nil, fault.New(fault.Recovery, "Cannot identify Android data mapping / 无法确认 Android data 映射设备")
	}
	out, err = c.Shell("cat /sys/class/block/"+path.Base(source)+"/size", true, adb.DefaultTimeout)
	if err != nil {
		return nil, err
	}
	sectors, err := strconv.ParseInt(pystr.Strip(out), 10, 64)
	if err != nil {
		return nil, fault.New(fault.Invalid, "invalid literal for int() with base 10: %s", pystr.Repr(pystr.Strip(out)))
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
	case raw[56] == 0x53 && raw[57] == 0xef:
		if size, err = plan.Ext4Capacity(raw, 0); err != nil {
			return nil, err
		}
		kind = "ext4"
	case bytes.Equal(raw[:4], []byte{0x10, 0x20, 0xf5, 0xf2}):
		if binary.LittleEndian.Uint32(raw[16:]) != 12 {
			return nil, fault.New(fault.Recovery, "Unsupported Android F2FS block size")
		}
		size, kind = int64(binary.LittleEndian.Uint64(raw[36:]))<<12, "f2fs"
	default:
		return nil, fault.New(fault.Recovery, "Android data is not a readable ext4/F2FS filesystem / 无法读取 Android data 的 ext4/F2FS 文件系统")
	}
	userdata := intOf(device.Value("userdata_bytes"))
	if !(0 < size && size <= mapped && mapped <= userdata) || !allowSmall && mapped-size > 4<<20 {
		return nil, fault.New(fault.Recovery, "Android filesystem/mapping capacity differs / Android 文件系统或映射容量不符: filesystem=%d, mapped=%d, userdata=%d bytes",
			size, mapped, userdata)
	}
	at := 104
	if kind == "f2fs" {
		at = 108
	}
	return omap.Of("source", source, "mapped_bytes", mapped, "filesystem_bytes", size, "filesystem", kind,
		"uuid", hex.EncodeToString(raw[at:at+16]), "mapping_overhead", userdata-mapped), nil
}

func intOf(v any) int64 {
	n, _ := pyjson.Int(v)
	switch t := v.(type) {
	case int:
		return int64(t)
	case int64:
		return t
	}
	return n
}

var (
	dmNode   = regexp.MustCompile(`^/dev/(?:block/)?dm-[0-9]+$`)
	uuidText = regexp.MustCompile(`^[a-f0-9]{32}$`)
	sha256Re = regexp.MustCompile(`^[a-f0-9]{64}$`)
)

func text(m *omap.Map, key string) string { s, _ := m.Value(key).(string); return s }

// storageNode is the storage inventory's NODE, from a probe or from a record (a JSON object).
func storageNode(device probe.Device) string {
	switch inventory := device.Value("storage").(type) {
	case storage.Inventory:
		return inventory.String("NODE")
	case map[string]any:
		node, _ := inventory["NODE"].(string)
		return node
	}
	return ""
}

// Eligible is uninstall_growth.eligible: an unencrypted, unmapped ext4 or F2FS the worker may grow.
func Eligible(device probe.Device, volume *omap.Map) error {
	if device.Value("encryption_state") != "unencrypted" || device.Value("encrypted") != false ||
		device.Value("encryption_type") == "file" || device.Value("encryption_type") == "block" {
		return fault.New(fault.Invalid, "Android data is encrypted or its encryption state is unconfirmed / Android data 已加密或无法确认加密状态")
	}
	if path.Base(text(volume, "source")) != storageNode(device) || intOf(volume.Value("mapping_overhead")) != 0 {
		return fault.New(fault.Invalid, "Android data uses a mapping; direct userdata growth is unproven / Android data 存在映射，无法确认可直接扩容 userdata")
	}
	fs, uuid := text(volume, "filesystem"), text(volume, "uuid")
	if fs != "ext4" && fs != "f2fs" || uuid == "" || uuid == strings.Repeat("0", 32) {
		return fault.New(fault.Invalid, "Filesystem type or identity is unsupported / 文件系统类型或身份不受支持")
	}
	return nil
}

// AndroidShape is android_shape: Android owns the key and the pre-mount F2FS resize; ciphertext is
// never resized.
func AndroidShape(device probe.Device, volume *omap.Map) error {
	uuid := text(volume, "uuid")
	if device.Value("encrypted") != true || device.Value("encryption_state") != "encrypted" ||
		device.Value("encryption_type") != "file" || text(volume, "filesystem") != "f2fs" ||
		intOf(volume.Value("mapping_overhead")) != 0 || intOf(volume.Value("mapped_bytes")) != intOf(device.Value("userdata_bytes")) ||
		!dmNode.MatchString(text(volume, "source")) || !uuidText.MatchString(uuid) || uuid == strings.Repeat("0", 32) {
		return fault.New(fault.Invalid, "Encrypted preservation requires FBE F2FS with a complete userdata mapping / 加密保数据扩容要求 FBE F2FS 且解密映射完整覆盖 userdata")
	}
	return nil
}

// RawAndroidShape is raw_android_shape: an F2FS directly on userdata (file contents may be encrypted).
func RawAndroidShape(device probe.Device, volume *omap.Map) error {
	expected := "/dev/block/" + storageNode(device)
	source, uuid := text(volume, "source"), text(volume, "uuid")
	if device.Value("encryption_type") == "block" || text(volume, "filesystem") != "f2fs" ||
		intOf(volume.Value("mapping_overhead")) != 0 || intOf(volume.Value("mapped_bytes")) != intOf(device.Value("userdata_bytes")) ||
		source != expected && source != strings.Replace(expected, "/block/", "/", 1) || !uuidText.MatchString(uuid) ||
		uuid == strings.Repeat("0", 32) {
		return fault.New(fault.Invalid, "Raw F2FS growth requires the verified userdata mapping / 原始 F2FS 扩容需确认 userdata 映射一致；可包含文件级加密，但不猜测块级加密布局")
	}
	return nil
}

// AndroidEligible is android_eligible: the mapping shape and the stock pre-mount resize evidence.
func AndroidEligible(device probe.Device, volume *omap.Map) error {
	proof := toMap(volume.Value("android_growth"))
	kind, present := proof.Get("mapping_kind")
	if !present {
		kind = "dm"
	}
	switch kind {
	case "raw":
		if err := RawAndroidShape(device, volume); err != nil {
			return err
		}
	case "dm":
		if err := AndroidShape(device, volume); err != nil {
			return err
		}
	default:
		return fault.New(fault.Invalid, "Unknown Android growth mapping")
	}
	manager := text(proof, "manager")
	if intOf(proof.Value("version")) != 1 || proof.Value("version") == nil || text(proof, "slave") != storageNode(device) ||
		manager != "/system/lib64/libfs_mgr.so" && manager != "/system/bin/vold" ||
		!sha256Re.MatchString(text(proof, "manager_sha256")) || !sha256Re.MatchString(text(proof, "resizer_sha256")) {
		return fault.New(fault.Invalid, "Stock Android pre-mount resize evidence is missing / 缺少原厂 Android 挂载前扩容证据")
	}
	return nil
}

// PreservationEligible checks the evidence of the planned growth ACTION.
func PreservationEligible(device probe.Device, volume *omap.Map, action string) error {
	if action == "grow-android-f2fs" {
		return AndroidEligible(device, volume)
	}
	return Eligible(device, volume)
}

func arm64(data []byte) bool {
	return len(data) >= 20 && bytes.Equal(data[:6], []byte("\x7fELF\x02\x01")) && binary.LittleEndian.Uint16(data[18:]) == 183
}

// InspectAndroidGrowth is inspect_android_growth (read only): the live decrypted mapping over exactly
// userdata, and this firmware's F2FS resizer with the filesystem manager that runs it before mounting.
func InspectAndroidGrowth(c *adb.Client, device probe.Device, volume *omap.Map, mapping string) (*omap.Map, error) {
	out := omap.New()
	for _, k := range volume.Keys() {
		out.Set(k, volume.Value(k))
	}
	switch mapping {
	case "dm":
		if err := AndroidShape(device, out); err != nil {
			return nil, err
		}
	case "raw":
		if err := RawAndroidShape(device, out); err != nil {
			return nil, err
		}
	default:
		return nil, fault.New(fault.Invalid, "Unknown Android growth mapping")
	}
	node := storageNode(device)
	proof := omap.Of("version", 1, "slave", node)
	out.Set("android_growth", proof)
	source := path.Base(text(out, "source"))
	if mapping == "dm" {
		listed, err := c.Shell("for p in /sys/class/block/"+source+"/slaves/*; do [ ! -e \"$p\" ] || echo \"${p##*/}\"; done", true, adb.DefaultTimeout)
		if err != nil {
			return nil, err
		}
		if slaves := pystr.Split(listed); len(slaves) != 1 || slaves[0] != node {
			return nil, fault.New(fault.Invalid, "Encrypted userdata mapping is layered or belongs to another partition / 加密映射存在多层或指向其他分区")
		}
	} else {
		proof.Set("mapping_kind", "raw")
	}
	listed, err := c.Shell("if [ -x /system/bin/resize.f2fs ]; then for p in /system/lib64/libfs_mgr.so /system/bin/vold; do [ ! -f \"$p\" ] || echo \"$p\"; done; fi", true, adb.DefaultTimeout)
	if err != nil {
		return nil, err
	}
	found := false
	for _, manager := range pystr.Split(listed) {
		if manager != "/system/lib64/libfs_mgr.so" && manager != "/system/bin/vold" {
			return nil, fault.New(fault.Invalid, "Invalid Android filesystem manager path")
		}
		data, err := c.Read("cat "+manager, -1)
		if err != nil {
			return nil, err
		}
		if arm64(data) && bytes.Contains(data, []byte("/system/bin/resize.f2fs\x00")) {
			proof.Set("manager", manager)
			proof.Set("manager_sha256", digest(data))
			found = true
			break
		}
	}
	if !found {
		return nil, fault.New(fault.Invalid, "Stock Android has no verified F2FS auto-growth route / 未确认原厂 Android 的 F2FS 自动扩容入口")
	}
	resizer, err := c.Read("cat /system/bin/resize.f2fs", -1)
	if err != nil {
		return nil, err
	}
	if !arm64(resizer) {
		return nil, fault.New(fault.Invalid, "Stock F2FS resizer is not an ARM64 executable / 原厂 F2FS 扩容程序不是 ARM64 可执行文件")
	}
	proof.Set("resizer_sha256", digest(resizer))
	if err := AndroidEligible(device, out); err != nil {
		return nil, err
	}
	return out, nil
}

// Magiskboot is where Magisk keeps its boot tools, which Android's pre-mount growth needs.
const Magiskboot = "/data/adb/magisk/magiskboot"

// Capability is android_growth_boot.capability: the SHA-256 of Magisk's boot tools.
func Capability(c *adb.Client) (string, error) {
	out, err := c.Shell("if [ -x "+Magiskboot+" ]; then sha256sum "+Magiskboot+"; else echo MAGISKBOOT_UNAVAILABLE; fi", true, adb.DefaultTimeout)
	if err != nil {
		return "", err
	}
	fields := pystr.Split(out)
	if len(fields) == 0 || !sha256Re.MatchString(fields[0]) {
		return "", fault.New(fault.Invalid, "Cannot prepare Android pre-mount growth: Magisk boot tools unavailable / 无法准备 Android 挂载前扩容：缺少 Magisk 启动工具")
	}
	return fields[0], nil
}

// packageFile is PackageFileError: a missing, unsafe or changed package file, never evidence that data
// cannot be preserved.
func packageFile(format string, args ...any) error {
	return fault.New(fault.PackageFile, "%s", fmt.Sprintf(format, args...))
}

var f2fsVersion = regexp.MustCompile(`(?:^|[^0-9])1\.([0-9]+)\.([0-9]+)(?:$|[^0-9])`)

// GrowthTools is uninstall_growth.growth_tools for the MU300 family: the package's verified maintenance
// binaries for FILESYSTEM, named under openwrt-uninstall/tools/ in the manifest's order. A
// PackageFileError means the package is damaged; a ValueError only that it cannot grow this filesystem.
func GrowthTools(root, filesystem string) ([]File, error) {
	folder := filepath.Join(root, "desktop", "files", "boot", "repair")
	data, err := os.ReadFile(filepath.Join(folder, "manifest.json"))
	var rows *pyjson.Object
	if err == nil {
		var decoded any
		if decoded, err = pyjson.Decode(data); err == nil {
			if object, ok := decoded.(*pyjson.Object); ok {
				rows, _ = object.Values["sha256"].(*pyjson.Object)
			}
		}
	}
	if err != nil || rows == nil {
		return nil, packageFile("Maintenance tool list is missing or invalid / 维护工具清单缺失或无效")
	}
	real, _ := filepath.EvalSymlinks(folder)
	var names []string
	files := map[string][]byte{}
	for _, name := range rows.Keys {
		expected, _ := rows.Values[name].(string)
		if strings.HasPrefix(name, "/") || containsDotDot(name) {
			return nil, packageFile("Unsafe maintenance tool path / 维护工具路径不安全: %s", name)
		}
		source := filepath.Join(folder, filepath.FromSlash(name))
		resolved, err := filepath.EvalSymlinks(source)
		if err != nil {
			return nil, packageFile("Missing maintenance tool / 维护工具缺失: %s", name)
		}
		info, err := os.Stat(resolved)
		if err != nil {
			return nil, packageFile("Missing maintenance tool / 维护工具缺失: %s", name)
		}
		if rel, err := filepath.Rel(real, resolved); err != nil || strings.HasPrefix(rel, "..") || info.Size() > 16<<20 {
			return nil, packageFile("Unsafe maintenance tool file / 维护工具文件不安全: %s", name)
		}
		content, err := os.ReadFile(resolved)
		if err != nil {
			return nil, packageFile("Missing maintenance tool / 维护工具缺失: %s", name)
		}
		if digest(content) != expected {
			return nil, packageFile("Maintenance checksum differs / 维护工具校验不符: %s", name)
		}
		if _, seen := files[name]; !seen {
			names = append(names, name)
		}
		files[name] = content
	}
	required := []string{"usr/sbin/e2fsck", "usr/sbin/resize2fs"}
	libraries := []string{"libext2fs.so.2", "libe2p.so.2", "libcom_err.so.0", "libblkid.so.1", "libuuid.so.1", "libgcc_s.so.1"}
	if filesystem == "f2fs" {
		required = []string{"sbin/fsck.f2fs", "sbin/resize.f2fs"}
		libraries = []string{"libf2fs.so.10", "libuuid.so.1", "libgcc_s.so.1"}
	}
	for _, name := range append(required, "lib/ld-musl-aarch64.so.1") {
		if _, ok := files[name]; !ok {
			return nil, fault.New(fault.Invalid, "Package lacks compatible filesystem tools / 安装包缺少兼容的文件系统检查与扩容工具")
		}
	}
	for _, name := range libraries {
		_, a := files["lib/"+name]
		_, b := files["usr/lib/"+name]
		if !a && !b {
			return nil, fault.New(fault.Invalid, "Filesystem maintenance libraries are incomplete / 文件系统维护库不完整")
		}
	}
	// both the lib and usr/lib layouts of the existing bundles are kept
	if _, seen := files["lib/libc.so"]; !seen {
		names = append(names, "lib/libc.so")
	}
	files["lib/libc.so"] = files["lib/ld-musl-aarch64.so.1"]
	total := 0
	for _, name := range names {
		total += len(files[name])
	}
	if total > 32<<20 {
		return nil, fault.New(fault.Invalid, "Maintenance bundle exceeds ramdisk limit")
	}
	for _, name := range names {
		if !arm64(files[name]) {
			return nil, fault.New(fault.Invalid, "Maintenance tool is not ARM64 ELF: %s", name)
		}
	}
	if filesystem == "f2fs" {
		m := f2fsVersion.FindSubmatch(files["sbin/resize.f2fs"])
		if m == nil {
			return nil, fault.New(fault.Invalid, "F2FS growth tool compatibility is unconfirmed / F2FS 扩容工具版本兼容性未经确认")
		}
		if minor, err := strconv.Atoi(string(m[1])); err != nil || minor < 16 {
			return nil, fault.New(fault.Invalid, "F2FS growth tool compatibility is unconfirmed / F2FS 扩容工具版本兼容性未经确认")
		}
	}
	out := make([]File, 0, len(names))
	for _, name := range names {
		out = append(out, File{"openwrt-uninstall/tools/" + name, files[name]})
	}
	return out, nil
}

func containsDotDot(name string) bool {
	for _, part := range strings.Split(name, "/") {
		if part == ".." {
			return true
		}
	}
	return false
}

// StockTemplate is uninstall_growth.stock_template: the device's own stock Android boot, held to
// installation's checks.
func StockTemplate(template []byte) ([]byte, error) {
	if len(template) != 64<<20 || !bytes.HasPrefix(template, []byte("ANDROID!")) ||
		binary.LittleEndian.Uint32(template[40:]) != 4 || bytes.Equal(template[44:55], []byte("loglevel=5\x00")) {
		return nil, fault.New(fault.Invalid, "Active Android slot has no verified stock boot template / 当前 Android 槽位没有可用的原厂启动镜像模板")
	}
	return template, nil
}

// ReadStockBoot reads the running Android slot's boot, as installation reads its template.
func ReadStockBoot(c *adb.Client, slot string) ([]byte, error) {
	if slot != "a" && slot != "b" {
		return nil, fault.New(fault.Invalid, "Invalid Android slot")
	}
	part := "/dev/block/by-name/boot_" + slot
	out, err := c.Shell("blockdev --getsize64 "+part, true, adb.DefaultTimeout)
	if err != nil {
		return nil, err
	}
	if pystr.Strip(out) != strconv.Itoa(64<<20) {
		return nil, fault.New(fault.Invalid, "Unsupported size of the stock Android boot / 原厂 Android 启动分区大小不受支持")
	}
	template, err := c.Read("cat "+part, 64<<20)
	if err != nil {
		return nil, err
	}
	return StockTemplate(template)
}

// BaseBoot is uninstall_growth.base_boot for a generic (format 3) package: its verified boot components
// bound to the device's stock boot TEMPLATE. PACKAGE is the inspected package (its path, payload hashes
// and boot_payload descriptor).
func BaseBoot(pkgInfo map[string]any, template []byte) ([]byte, error) {
	root, _ := pkgInfo["path"].(string)
	manifest, err := pkg.Manifest(root)
	if err != nil {
		return nil, packageFile("Package manifest is missing or invalid / 安装包清单缺失或无效")
	}
	member, err := pkg.BootMember(manifest)
	if err != nil {
		return nil, packageFile("Invalid package boot payload descriptor / 安装包启动载荷描述无效")
	}
	if fmt.Sprint(manifest["format"]) != "3" || pkgInfo["boot_payload"] == nil ||
		!sameJSON(manifest["boot_payload"], pkgInfo["boot_payload"]) {
		return nil, packageFile("Package boot payload changed after verification / 安装包启动载荷在校验后已变化")
	}
	data, err := packageBytes(pkgInfo, member)
	if err != nil {
		return nil, err
	}
	if template == nil {
		return nil, fault.New(fault.Invalid, "Generic boot requires this device's stock Android boot / 通用启动载荷需要本机原厂启动镜像")
	}
	if _, _, err := boot.GenericParts(data); err != nil {
		return nil, packageFile("Invalid package boot components / 安装包启动组件无效: %s", member)
	}
	stock, err := StockTemplate(template)
	if err != nil {
		return nil, err
	}
	return boot.GenericImage(stock, data, nil)
}

func sameJSON(a, b any) bool {
	x, err1 := pyjson.FromGo(a)
	y, err2 := pyjson.FromGo(b)
	if err1 != nil || err2 != nil {
		return false
	}
	p, _ := pyjson.Dumps(x)
	q, _ := pyjson.Dumps(y)
	return p == q
}

// packageBytes is package.package_bytes: one payload exactly as the package inspection verified it.
func packageBytes(pkgInfo map[string]any, name string) ([]byte, error) {
	payloads, _ := pkgInfo["payloads"].(map[string]any)
	expected, _ := payloads[name].(string)
	root, _ := pkgInfo["path"].(string)
	if root == "" || !sha256Re.MatchString(expected) {
		return nil, packageFile("Package file was not verified / 安装包文件未经校验: %s", name)
	}
	data, err := os.ReadFile(filepath.Join(root, filepath.FromSlash(name)))
	if err != nil || containsDotDot(name) {
		return nil, packageFile("Missing or unreadable package file / 安装包文件缺失或无法读取: %s", name)
	}
	if digest(data) != expected {
		return nil, packageFile("Package file changed after verification / 安装包文件在校验后已变化: %s", name)
	}
	return data, nil
}

// toMap is V as an ordered map: a record's JSON object (keys sorted) or the map itself; empty otherwise.
func toMap(v any) *omap.Map {
	switch t := v.(type) {
	case *omap.Map:
		return t
	case map[string]any:
		keys := make([]string, 0, len(t))
		for k := range t {
			keys = append(keys, k)
		}
		sort.Strings(keys)
		out := omap.New()
		for _, k := range keys {
			out.Set(k, t[k])
		}
		return out
	}
	return omap.New()
}
