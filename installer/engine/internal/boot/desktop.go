package boot

import (
	"bytes"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"hash/crc32"
	"os"
	"path/filepath"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pyjson"
)

// The installer's desktop boot (desktop/boot_image.py): a segment appended to the ramdisk of a generic
// MU300 boot, the kernel and the loglevel=5 marker unchanged. It carries the target mode, the desktop
// storage bootstrap, the maintenance tools and the boot-control records made from the live misc.

// PersistentLog is where the persistent init log starts in the Linux boot partition; an image ends before it.
const PersistentLog = 48 << 20

// DesktopModes are the targets a desktop boot can be built for.
var DesktopModes = []string{"sd", "part", "data-image", "prepare", "install-part", "legacy"}

func desktopMode(mode string) error {
	for _, m := range DesktopModes {
		if m == mode {
			return nil
		}
	}
	return fault.New(fault.Invalid, "unsupported desktop target")
}

// DesktopBootControl is boot_image.boot_control: the 32-byte live A/B record of misc with the Linux slot
// (the one opposite ANDROIDSLOT) selected for a one-shot trial.
func DesktopBootControl(live []byte, androidSlot string) ([]byte, error) {
	if len(live) != 32 || !bytes.Equal(live[4:8], []byte("BCAB")) || live[8] != 1 || live[9]&7 != 2 ||
		crc32.ChecksumIEEE(live[:28]) != binary.LittleEndian.Uint32(live[28:]) {
		return nil, fault.New(fault.Invalid, "invalid live A/B boot control")
	}
	if androidSlot != "a" && androidSlot != "b" {
		return nil, fault.New(fault.Invalid, "unknown Android slot")
	}
	result := append([]byte(nil), live...)
	linux := "b"
	result[12], result[14] = 0x9e, 0x2f
	if androidSlot == "b" {
		linux = "a"
		result[12], result[14] = 0x2f, 0x9e
	}
	copy(result[:4], []byte{'_', linux[0], 0, 0})
	binary.LittleEndian.PutUint32(result[28:], crc32.ChecksumIEEE(result[:28]))
	return result, nil
}

// readText is Path.read_text(encoding='utf-8'): universal newlines, as Python reads text files.
func readText(path string) (string, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return "", err
	}
	text := strings.ReplaceAll(string(data), "\r\n", "\n")
	return strings.ReplaceAll(text, "\r", "\n"), nil
}

// DesktopInit is boot_image.desktop_init: the stock TF init with the desktop storage bootstrap in front
// of its filesystem scan (an init that already has the U30 Pro bootstrap stays as it is).
func DesktopInit(original string) ([]byte, error) {
	if strings.Contains(original, "# U30PRO-MU300 storage bootstrap") {
		return []byte(original), nil
	}
	start := strings.Index(original, "# A TF-only image must never fall through")
	if start < 0 {
		return nil, fault.New(fault.Invalid, "substring not found")
	}
	end := strings.Index(original[start:], "mkdir -p /newroot")
	if end < 0 {
		return nil, fault.New(fault.Invalid, "substring not found")
	}
	end += start
	normal := original[start:end]
	addon := `# Desktop boot only: native MU300 container layout and explicit target.
. /etc/mu300-desktop-storage.sh
DESKTOP_MODE=$(cat /etc/mu300-desktop-root-mode)
if [ "$DESKTOP_MODE" = legacy ]; then
` + strings.ReplaceAll(normal, "root_target=$(cat /etc/mu300-root-target 2>/dev/null)", "root_target=auto") + `
else
root_target=sd
sd_root= rootloop= internal_root= root_mounted=0
mkdir -p /disk
case "$DESKTOP_MODE" in prepare|install-part) setup_usb_gadget; DESKTOP_USB_READY=1 ;; esac
desktop_storage_start || { restore_android; reboot -f; while :; do sleep 10; done; }
desktop_mount_root && root_mounted=1
[ "$root_mounted" != 1 ] || read_usb_boot_policy
[ "${DESKTOP_USB_READY:-}" = 1 ] || setup_usb_gadget
fi
`
	return []byte(original[:start] + addon + original[end:]), nil
}

// fileList is a Python dict of archive files: a name set again keeps its first position.
type fileList struct {
	files []OverlayFile
	index map[string]int
}

func (l *fileList) set(name string, data []byte, mode int) {
	if l.index == nil {
		l.index = map[string]int{}
	}
	if i, ok := l.index[name]; ok {
		l.files[i] = OverlayFile{Name: name, Data: data, Mode: mode}
		return
	}
	l.index[name] = len(l.files)
	l.files = append(l.files, OverlayFile{Name: name, Data: data, Mode: mode})
}

// DesktopFiles is boot_image.desktop_files: the directories and files of the desktop segment, every file
// but the four boot-control records, from ASSETS (a package's desktop/files/boot).
func DesktopFiles(assets, mode, androidSlot, prepare, identity string) ([]string, []OverlayFile, error) {
	if err := desktopMode(mode); err != nil {
		return nil, nil, err
	}
	read := func(name string) ([]byte, error) { return os.ReadFile(filepath.Join(assets, filepath.FromSlash(name))) }
	var l fileList
	original, err := readText(filepath.Join(assets, "original-init"))
	if err != nil {
		return nil, nil, err
	}
	init, err := DesktopInit(original)
	if err != nil {
		return nil, nil, err
	}
	l.set("init", init, ModeFile|0o755)
	l.set("etc/mu300-desktop-root-mode", []byte(mode+"\n"), ModeFile|0o644)
	data, err := read("storage.sh")
	if err != nil {
		return nil, nil, err
	}
	l.set("etc/mu300-desktop-storage.sh", data, ModeFile|0o644)
	if info, err := os.Stat(filepath.Join(assets, "native-u30pro")); err == nil && info.Mode().IsRegular() {
		l.set("etc/mu300-android-slot", []byte(androidSlot+"\n"), ModeFile|0o644)
	}
	for _, pair := range [][2]string{{"etc/mu300-internal-ext4.sh", "internal-ext4.sh"}, {"etc/mu300-storage.sh", "storage-lib.sh"},
		{"etc/part-prepare.sh", "part-prepare.sh"}, {"etc/part-progress.sh", "part-progress.sh"},
		{"etc/install-part.sh", "install-part.sh"}, {"etc/ext4-geometry.sh", "ext4-geometry.sh"}} {
		if data, err = read(pair[1]); err != nil {
			return nil, nil, err
		}
		l.set(pair[0], data, ModeFile|0o644)
	}
	if data, err = read("mu300-gpt"); err != nil {
		return nil, nil, err
	}
	l.set("usr/share/mu300-gpt", data, ModeFile|0o755)
	text, err := readText(filepath.Join(assets, "repair", "manifest.json"))
	if err != nil {
		return nil, nil, err
	}
	decoded, err := pyjson.Decode([]byte(text))
	if err != nil {
		return nil, nil, fault.New(fault.Invalid, "invalid repair manifest: %v", err)
	}
	manifest, ok := decoded.(*pyjson.Object)
	var expected *pyjson.Object
	if ok {
		value, _ := manifest.Get("sha256")
		expected, ok = value.(*pyjson.Object)
	}
	if !ok {
		return nil, nil, fault.MissingKey("sha256")
	}
	dirs := []string{"etc", "usr", "usr/bin", "usr/share", "usr/lib", "usr/lib/ucode", "lib", "repair"}
	seen := map[string]bool{}
	for _, d := range dirs {
		seen[d] = true
	}
	for _, name := range expected.Keys {
		want, _ := expected.Values[name].(string)
		data, err := read("repair/" + name)
		if err != nil {
			return nil, nil, err
		}
		sum := sha256.Sum256(data)
		if hex.EncodeToString(sum[:]) != want {
			return nil, nil, fault.New(fault.Invalid, "%s", "repair tool checksum: "+name)
		}
		l.set("repair/"+name, data, ModeFile|0o755)
		l.set(name, data, ModeFile|0o755)
		for _, entry := range []string{name, "repair/" + name} {
			parts := strings.Split(entry, "/")
			for i := 1; i < len(parts); i++ {
				if d := strings.Join(parts[:i], "/"); !seen[d] {
					seen[d] = true
					dirs = append(dirs, d)
				}
			}
		}
	}
	l.set("repair/lib/libc.so", []byte("ld-musl-aarch64.so.1"), ModeSymlink|0o777)
	l.set("lib/libc.so", []byte("ld-musl-aarch64.so.1"), ModeSymlink|0o777)
	if prepare != "" {
		l.set("etc/mu300-desktop-prepare", []byte(prepare+"\n"), ModeFile|0o600)
	}
	if identity != "" {
		l.set("etc/mu300-desktop-identity", []byte(identity+"\n"), ModeFile|0o600)
	}
	return dirs, l.files, nil
}

// ControlFiles are the four boot-control records the desktop segment carries, derived from the live misc.
func ControlFiles(live []byte) ([]OverlayFile, error) {
	bc, err := BootloaderControl(append(make([]byte, 2048), live...))
	if err != nil {
		return nil, err
	}
	return []OverlayFile{{"etc/misc-bc-slot-a.bin", bc.AndroidA, ModeFile | 0o644},
		{"etc/misc-bc-slot-b.bin", bc.AndroidB, ModeFile | 0o644},
		{"etc/misc-bc-slot-a-trial.bin", bc.LinuxATrial, ModeFile | 0o644},
		{"etc/misc-bc-slot-b-trial.bin", bc.LinuxBTrial, ModeFile | 0o644}}, nil
}

// CheckBase requires a 64 MiB boot v4 with an AVB footer.
func CheckBase(base []byte) error {
	if len(base) != 64<<20 || !bytes.HasPrefix(base, []byte("ANDROID!")) || !bytes.Equal(base[len(base)-64:len(base)-60], []byte("AVBf")) ||
		binary.LittleEndian.Uint32(base[40:]) != 4 {
		return fault.New(fault.Invalid, "64 MiB boot v4 with AVB footer required")
	}
	return nil
}

// AppendSegment is boot_image.append_segment: BASE with SEGMENT behind its ramdisk, the AVB data moved
// behind the new ramdisk and the footer updated. The image must end before the persistent log.
func AppendSegment(base, segment []byte) ([]byte, error) {
	if err := CheckBase(base); err != nil {
		return nil, err
	}
	ks, rs := int(binary.LittleEndian.Uint32(base[8:])), int(binary.LittleEndian.Uint32(base[12:]))
	offset := 4096 + align(ks)
	if offset+rs > len(base)-64 {
		return nil, fault.New(fault.Invalid, "invalid boot ramdisk bounds")
	}
	ram := append(append([]byte(nil), base[offset:offset+rs]...), segment...)
	header := append([]byte(nil), base[:4096]...)
	binary.LittleEndian.PutUint32(header[12:], uint32(len(ram)))
	body := append(append(header, base[4096:offset]...), ram...)
	body = append(body, make([]byte, align(len(body))-len(body))...)
	originalSize := len(body)
	avbOffset, avbSize := binary.BigEndian.Uint64(base[len(base)-44:]), binary.BigEndian.Uint64(base[len(base)-36:])
	if avbOffset+avbSize > uint64(len(base)-64) {
		return nil, fault.New(fault.Invalid, "invalid AVB bounds")
	}
	body = append(body, base[avbOffset:avbOffset+avbSize]...)
	if len(body) > PersistentLog {
		return nil, fault.New(fault.Invalid, "desktop ramdisk would overlap persistent log; nothing flashed")
	}
	body = append(body, make([]byte, len(base)-64-len(body))...)
	footer := append([]byte(nil), base[len(base)-64:]...)
	binary.BigEndian.PutUint64(footer[12:], uint64(originalSize))
	binary.BigEndian.PutUint64(footer[20:], uint64(originalSize))
	binary.BigEndian.PutUint64(footer[28:], avbSize)
	return append(body, footer...), nil
}

// DesktopBuild is boot_image.build: BASE (a generic boot made for this device) with the desktop segment
// for MODE, its boot-control records made from LIVE.
func DesktopBuild(base []byte, assets, mode string, live []byte, androidSlot, prepare, identity string) ([]byte, error) {
	if err := desktopMode(mode); err != nil {
		return nil, err
	}
	if err := CheckBase(base); err != nil {
		return nil, err
	}
	dirs, files, err := DesktopFiles(assets, mode, androidSlot, prepare, identity)
	if err != nil {
		return nil, err
	}
	control, err := ControlFiles(live)
	if err != nil {
		return nil, err
	}
	var l fileList
	for _, f := range append(files, control...) {
		l.set(f.Name, f.Data, f.Mode)
	}
	segment, err := LZ4Legacy(CPIOArchive(dirs, l.files))
	if err != nil {
		return nil, err
	}
	return AppendSegment(base, segment)
}
