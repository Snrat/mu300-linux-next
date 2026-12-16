package boot

import (
	"bytes"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"fmt"
	"hash/crc32"
	"sort"
	"strings"
	"unicode/utf8"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
)

// Installed is what inspect_linux_boot reports of the Linux boot an installation left in a slot.
type Installed struct {
	HeaderVersion int    `json:"header_version"`
	KernelBytes   int64  `json:"kernel_bytes"`
	RamdiskBytes  int64  `json:"ramdisk_bytes"`
	HeaderSHA256  string `json:"header_sha256"`
	Maintenance   bool   `json:"maintenance,omitempty"`
}

// Reader is a verified binary read of a root COMMAND's output on the device.
type Reader func(command string) ([]byte, error)

// InspectLinux is backend/boot_image.py's inspect_linux_boot: the boot v4 header, command line and AVB
// footer of slot SLOT's boot (SIZE bytes) must be the FAMILY's installed Linux boot. A staged removal is
// accepted only with ALLOWUNINSTALL. READ's errors are returned unchanged.
func InspectLinux(read Reader, size int64, family, slot string, allowUninstall bool) (Installed, error) {
	var none Installed
	if family != "e5" && family != "mu300" || slot != "a" && slot != "b" {
		return none, fault.New(fault.Invalid, "Unsupported boot family or slot")
	}
	limit := int64(48 << 20)
	if family == "e5" {
		limit = 56 << 20
	}
	if size < limit || size%512 != 0 {
		return none, fault.New(fault.Invalid, "Invalid boot partition size / 启动分区大小无效")
	}
	header, err := read("dd if=/dev/block/by-name/boot_" + slot + " bs=512 count=8 2>/dev/null")
	if err != nil {
		return none, err
	}
	tail, err := read(fmt.Sprintf("dd if=/dev/block/by-name/boot_%s bs=512 skip=%d count=1 2>/dev/null", slot, size/512-1))
	if err != nil {
		return none, err
	}
	if len(header) != 4096 || len(tail) != 512 || !bytes.HasPrefix(header, []byte("ANDROID!")) {
		return none, fault.New(fault.Invalid, "Installed boot header is missing or incomplete / 已安装启动镜像头缺失或不完整")
	}
	kernel, ramdisk := int64(le32(header, 8)), int64(le32(header, 12))
	if le32(header, 40) != 4 || le32(header, 20) != 1584 || kernel == 0 || ramdisk == 0 {
		return none, fault.New(fault.Invalid, "Unsupported installed boot format / 已安装启动镜像格式不受支持")
	}
	raw := header[44:1580]
	end := bytes.IndexByte(raw, 0)
	if end < 0 {
		return none, fault.New(fault.Invalid, "Invalid installed boot command line / 已安装启动参数无效")
	}
	for _, c := range raw[:end] {
		if c >= 0x80 {
			return none, fault.New(fault.Invalid, "Invalid installed boot command line / 已安装启动参数无效")
		}
	}
	// the words as the kernel's command line parser splits them: at ASCII space and the control characters
	// tab, line feed, vertical tab, form feed and carriage return
	command := strings.Fields(string(raw[:end]))
	has := func(item string) bool {
		for _, c := range command {
			if c == item {
				return true
			}
		}
		return false
	}
	prefixed := func(prefix string) bool {
		for _, c := range command {
			if strings.HasPrefix(c, prefix) {
				return true
			}
		}
		return false
	}
	recognized := has("e5.part_v=2")
	if family == "mu300" {
		recognized = has("loglevel=5") && !prefixed("e5.")
	}
	if !recognized {
		return none, fault.New(fault.Invalid, "No recognized %s Linux boot in slot %s / 目标槽未识别到相应机型系列的 Linux 启动镜像", family, slot)
	}
	if prefixed("e5.part_prepare=") {
		return none, fault.New(fault.Invalid, "Partition preparation is pending; resume the saved installation / 分区准备尚未完成，请从保存记录续装")
	}
	maintenance := has("openwrt.uninstall=1")
	if maintenance && !allowUninstall {
		return none, fault.New(fault.Invalid, "Uninstall is pending; resume its saved record instead of booting OpenWrt / 卸载尚未完成，请从保存记录继续，不要临时启动 OpenWrt")
	}
	payloadEnd := uint64(4096 + (kernel+4095)/4096*4096 + (ramdisk+4095)/4096*4096)
	footer := tail[len(tail)-64:]
	if !bytes.Equal(footer[:4], []byte("AVBf")) {
		return none, fault.New(fault.Invalid, "Installed boot footer is missing / 已安装启动镜像尾部无效")
	}
	original, offset, length := be64(footer, 12), be64(footer, 20), be64(footer, 28)
	// offset is the payload's end here (below 2^34), so offset+length cannot overflow once length is bounded
	if original != payloadEnd || offset != payloadEnd || length == 0 || length > uint64(limit) ||
		offset+length > uint64(limit) || offset+length > uint64(size-64) {
		return none, fault.New(fault.Invalid, "Installed boot payload bounds are invalid / 已安装启动镜像范围无效")
	}
	sum := sha256.Sum256(header)
	return Installed{HeaderVersion: 4, KernelBytes: kernel, RamdiskBytes: ramdisk,
		HeaderSHA256: hex.EncodeToString(sum[:]), Maintenance: maintenance}, nil
}

// TrialControl is boot_image.trial_control: the A/B boot-control record (misc at 2048) that boots the
// other slot once, from BEFORE with Android healthy in SLOT. Android remains the slot that comes back
// after that try.
func TrialControl(before []byte, slot string) ([]byte, error) {
	if slot != "a" && slot != "b" || len(before) != 32 || !bytes.Equal(before[4:8], []byte("BCAB")) || before[8] != 1 ||
		before[9]&7 != 2 || binary.LittleEndian.Uint32(before[28:]) != crc32.ChecksumIEEE(before[:28]) {
		return nil, fault.New(fault.Invalid, "Invalid current slot or BCAB format/CRC / 当前槽位或 misc 校验无效")
	}
	current, opposite := 12, 14
	if slot == "b" {
		current, opposite = 14, 12
	}
	if before[current]&0x80 == 0 || before[current]&15 == 0 || before[13]&1 != 0 || before[15]&1 != 0 {
		return nil, fault.New(fault.Invalid, "Android slot is not healthy; finish Android setup/update first / Android 槽位未就绪，请先完成 Android 初始化或更新")
	}
	if before[opposite]&15 > before[current]&15 {
		return nil, fault.New(fault.Invalid, "Another slot has higher priority; finish or cancel the pending boot first / 另一槽位优先级较高，请先完成或取消待执行的启动")
	}
	result := append([]byte(nil), before...)
	if slot == "a" {
		copy(result, "_b\x00\x00")
	} else {
		copy(result, "_a\x00\x00")
	}
	result[current] = before[current]&0xf0 | 14
	result[opposite] = 0x2f
	binary.LittleEndian.PutUint32(result[28:], crc32.ChecksumIEEE(result[:28]))
	return result, nil
}

// InstalledFiles is boot_recovery.boot_files: the installed Linux boot of SLOT is inspected, its ramdisk
// read, and the regular files init, etc/mu300-* and etc/e5/* of its archives returned (a later archive's
// file replacing an earlier one). A damaged ramdisk is a ValueError "Invalid installed ramdisk".
func InstalledFiles(read Reader, size int64, family, slot string) (map[string][]byte, error) {
	info, err := InspectLinux(read, size, family, slot, false)
	if err != nil {
		return nil, err
	}
	start := 4096 + (info.KernelBytes+4095)&^4095
	count := (info.RamdiskBytes + 4095) / 4096
	raw, err := read(fmt.Sprintf("dd if=/dev/block/by-name/boot_%s bs=4096 skip=%d count=%d 2>/dev/null", slot, start/4096, count))
	if err != nil {
		return nil, err
	}
	if int64(len(raw)) != count*4096 {
		return nil, fault.New(fault.Invalid, "Incomplete boot ramdisk / 启动镜像读取不完整")
	}
	files := map[string][]byte{}
	err = installedArchives(raw[:info.RamdiskBytes], func(archive []byte) error {
		return trailerEntries(archive, func(e Entry) error {
			if (e.Name == "init" || strings.HasPrefix(e.Name, "etc/mu300-") || strings.HasPrefix(e.Name, "etc/e5/")) &&
				e.Mode&0o170000 == 0o100000 {
				files[e.Name] = e.Data
			}
			return nil
		})
	})
	if err != nil {
		return nil, fault.New(fault.Invalid, "Invalid installed ramdisk / 已安装启动脚本损坏: %s", err.Error())
	}
	return files, nil
}

// installedArchives is backend/uninstall_boot.py's archives: each LZ4 legacy frame of RAM decoded, with
// that module's refusals.
func installedArchives(ram []byte, fn func([]byte) error) error {
	at := 0
	for at < len(ram) {
		if !bytes.HasPrefix(ram[at:], Magic) {
			return fail("Unsupported uninstall ramdisk compression / 卸载启动镜像压缩格式不受支持")
		}
		at += 4
		out := []byte{}
		for at < len(ram) && !bytes.HasPrefix(ram[at:], Magic) {
			if at+4 > len(ram) {
				return fail("Truncated ramdisk")
			}
			size := int(binary.LittleEndian.Uint32(ram[at:]))
			at += 4
			if size == 0 {
				break
			}
			if size > 9<<20 || at+size > len(ram) {
				return fail("Invalid ramdisk block")
			}
			decoded, err := BlockDecode(ram[at : at+size])
			if err != nil {
				return err
			}
			out = append(out, decoded...)
			at += size
			if len(out) > 192<<20 {
				return fail("Uninstall ramdisk is too large")
			}
		}
		if err := fn(out); err != nil {
			return err
		}
	}
	return nil
}

// trailerEntries is backend/uninstall_boot.py's entries: the newc records of DATA up to its trailer.
// Only zeros may follow the last record; anything else there is a damaged archive.
func trailerEntries(data []byte, fn func(Entry) error) error {
	at := 0
	for at < len(data) {
		if at+110 > len(data) || !(bytes.HasPrefix(data[at:], []byte("070701")) || bytes.HasPrefix(data[at:], []byte("070702"))) {
			if len(bytes.Trim(data[at:], "\x00")) == 0 {
				return nil
			}
			return fail("Invalid ramdisk cpio")
		}
		fields, err := fieldsOf(data[at : at+110])
		if err != nil {
			return err
		}
		size, namesize := fields[6], fields[11]
		end := at + 110 + namesize
		if namesize < 1 || end > len(data) || data[end-1] != 0 {
			return fail("Invalid ramdisk filename")
		}
		raw := data[at+110 : end-1]
		if !utf8.Valid(raw) {
			return fail("'utf-8' codec can't decode the ramdisk file name")
		}
		name := string(raw)
		at = (end + 3) &^ 3
		if at+size > len(data) {
			return fail("Truncated ramdisk entry")
		}
		if name == "TRAILER!!!" {
			return nil
		}
		if err := fn(Entry{Name: strings.TrimPrefix(name, "./"), Data: data[at : at+size], Mode: fields[1]}); err != nil {
			return err
		}
		at = (at + size + 3) &^ 3
	}
	return nil
}

// RamdiskEntries hands each file of every LZ4 frame of RAM to FN, with backend/uninstall_boot.py's rules
// (archives, entries).
func RamdiskEntries(ram []byte, fn func(Entry) error) error {
	return installedArchives(ram, func(archive []byte) error { return trailerEntries(archive, fn) })
}

// UninstallOverlay is backend/uninstall_boot.py's overlay: FILES (in their order) and their parent
// directories (openwrt-uninstall always, private) as one newc archive, compressed into an LZ4 legacy
// frame by the engine's own compressor (contract D23). init and the maintenance tools are executable.
func UninstallOverlay(files []OverlayFile) ([]byte, error) {
	directories := map[string]bool{"openwrt-uninstall": true}
	for _, f := range files {
		parts := strings.Split(f.Name, "/")
		for i := 1; i < len(parts); i++ {
			directories[strings.Join(parts[:i], "/")] = true
		}
	}
	names := make([]string, 0, len(directories))
	for name := range directories {
		names = append(names, name)
	}
	sort.Slice(names, func(i, j int) bool {
		a, b := strings.Count(names[i], "/"), strings.Count(names[j], "/")
		if a != b {
			return a < b
		}
		return names[i] < names[j]
	})
	var data []byte
	index := 1
	for _, name := range names {
		data = append(data, record(name, nil, 0o040000|0o700, index)...)
		index++
	}
	for _, f := range files {
		mode := 0o100600
		if f.Name == "init" || strings.HasPrefix(f.Name, "openwrt-uninstall/tools/") {
			mode = 0o100755
		}
		data = append(data, record(f.Name, f.Data, mode, index)...)
		index++
	}
	data = append(data, record("TRAILER!!!", nil, 0, index)...)
	return LZ4Legacy(data)
}

// LinuxFiles are the regular files init and etc/mu300-desktop-root-mode of a boot v4 IMAGE's ramdisk (a
// later archive's replacing an earlier one): what tells another installation's Linux boot from Android's
// and from this project's. An image that is not a boot v4, or has no ramdisk, has none.
func LinuxFiles(image []byte) (map[string][]byte, error) {
	files := map[string][]byte{}
	if len(image) < 4096 || !bytes.HasPrefix(image, []byte("ANDROID!")) || le32(image, 40) != 4 {
		return files, nil
	}
	kernel, ramdisk := int64(le32(image, 8)), int64(le32(image, 12))
	start := 4096 + (kernel+4095)&^4095
	if ramdisk == 0 {
		return files, nil
	}
	if start+ramdisk > int64(len(image)) {
		return nil, fault.New(fault.Invalid, "Boot ramdisk exceeds the image / 启动镜像的 ramdisk 超出镜像")
	}
	err := RamdiskEntries(image[start:start+ramdisk], func(e Entry) error {
		if (e.Name == "init" || e.Name == "etc/mu300-desktop-root-mode") && e.Mode&0o170000 == 0o100000 {
			files[e.Name] = e.Data
		}
		return nil
	})
	if err != nil {
		return nil, err
	}
	return files, nil
}

// ForeignLinux reports whether FILES (LinuxFiles) are another installation's Linux boot: its init a
// script (Android's is a program), without this project's root mode.
func ForeignLinux(files map[string][]byte) bool {
	_, ours := files["etc/mu300-desktop-root-mode"]
	return bytes.HasPrefix(files["init"], []byte("#!")) && !ours
}

// MU5358Linux reports whether FILES (LinuxFiles of an init_boot) are dikeckaan/mu5358-linux's: its init runs
// in the busybox it keeps under /mu (boot/init, the same first line in every version up to 2026-11-03).
func MU5358Linux(files map[string][]byte) bool {
	return bytes.HasPrefix(files["init"], []byte("#!/mu/busybox "))
}
