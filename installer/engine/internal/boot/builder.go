package boot

import (
	"bytes"
	"encoding/binary"
	"hash/crc32"
	"sort"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
)

// The parts of boot/build-boot-image.py (the builder a package carries in desktop/files/boot) the host
// uses: its newc archive and the A/B boot-control records. Its LZ4 is LZ4Legacy (contract D23).

// Mode bits of CPIO entries.
const (
	ModeDir     = 0o040000
	ModeFile    = 0o100000
	ModeSymlink = 0o120000
	ModeChar    = 0o020000
)

func cpioRecord(name string, data []byte, mode, ino, major, minor int) []byte {
	encoded := append([]byte(name), 0)
	fields := []int{ino, mode, 0, 0, 1, 0, len(data), 0, 0, major, minor, len(encoded), 0}
	var b bytes.Buffer
	b.WriteString("070701")
	for _, n := range fields {
		b.WriteString(hex8(n))
	}
	b.Write(encoded)
	b.Write(make([]byte, (4-b.Len()%4)%4))
	b.Write(data)
	b.Write(make([]byte, (4-len(data)%4)%4))
	return b.Bytes()
}

func hex8(n int) string {
	const digits = "0123456789abcdef"
	s := ""
	for n > 0 {
		s = string(digits[n%16]) + s
		n /= 16
	}
	if len(s) < 8 {
		s = strings.Repeat("0", 8-len(s)) + s
	}
	return s
}

// posixParents is str() of every PurePosixPath(name).parents entry except ".": the path normalised
// (empty and "." components dropped), then each shorter prefix.
func posixParents(name string) []string {
	absolute := strings.HasPrefix(name, "/")
	var parts []string
	for _, part := range strings.Split(name, "/") {
		if part != "" && part != "." {
			parts = append(parts, part)
		}
	}
	var out []string
	for i := len(parts) - 1; i >= 1; i-- {
		p := strings.Join(parts[:i], "/")
		if absolute {
			p = "/" + p
		}
		out = append(out, p)
	}
	if absolute && len(parts) > 0 {
		out = append(out, "/")
	}
	return out
}

// CPIOArchive is the builder's cpio_archive: every directory given and every parent of a directory or
// file, by depth then name; the files in their order; then dev/console (5,1), which the kernel opens
// before /init, and the trailer. FILES names must be unique (the builder takes a dict).
func CPIOArchive(dirs []string, files []OverlayFile) []byte {
	set := map[string]bool{}
	for _, d := range dirs {
		set[d] = true
	}
	for _, f := range files {
		for _, p := range posixParents(f.Name) {
			set[p] = true
		}
	}
	for _, d := range dirs {
		for _, p := range posixParents(d) {
			set[p] = true
		}
	}
	names := make([]string, 0, len(set))
	for d := range set {
		names = append(names, d)
	}
	sort.Slice(names, func(i, j int) bool {
		di, dj := strings.Count(names[i], "/"), strings.Count(names[j], "/")
		if di != dj {
			return di < dj
		}
		return names[i] < names[j]
	})
	var b bytes.Buffer
	ino := 1
	for _, d := range names {
		b.Write(cpioRecord(d, nil, ModeDir|0o755, ino, 0, 0))
		ino++
	}
	for _, f := range files {
		b.Write(cpioRecord(f.Name, f.Data, f.Mode, ino, 0, 0))
		ino++
	}
	b.Write(cpioRecord("dev/console", nil, ModeChar|0o600, ino, 5, 1))
	ino++
	b.Write(cpioRecord("TRAILER!!!", nil, 0, ino, 0, 0))
	return b.Bytes()
}

const miscControlOffset = 0x800

func withSlots(bc []byte, suffix string, a, b byte) []byte {
	x := append([]byte(nil), bc...)
	copy(x[0:4], append([]byte(suffix), 0, 0))
	x[12], x[14] = a, b
	binary.LittleEndian.PutUint32(x[28:], crc32.ChecksumIEEE(x[:28]))
	return x
}

// BootControl holds the A/B records the builder derives from misc: Android selected on slot a or b,
// and a one-shot Linux trial on the opposite slot.
type BootControl struct {
	AndroidA, LinuxBTrial, AndroidB, LinuxATrial []byte
}

// BootloaderControl is the builder's bootloader_control over the head of misc (its record at 0x800).
func BootloaderControl(miscHead []byte) (BootControl, error) {
	if len(miscHead) < miscControlOffset+8 || !bytes.Equal(miscHead[miscControlOffset+4:miscControlOffset+8], []byte("BCAB")) {
		return BootControl{}, fault.New(fault.BadMisc, "misc head has no bootloader_control magic at 0x800")
	}
	bc := miscHead[miscControlOffset:min(len(miscHead), miscControlOffset+32)]
	if len(bc) != 32 {
		return BootControl{}, fault.New(fault.BadData, "unpack requires a buffer of 4 bytes")
	}
	if crc32.ChecksumIEEE(bc[:28]) != binary.LittleEndian.Uint32(bc[28:]) {
		return BootControl{}, fault.New(fault.BadMisc, "misc bootloader_control CRC mismatch")
	}
	// slot_info: priority (4 bits) | tries_remaining (3 bits) | successful_boot (1 bit). Unisoc LK takes
	// tries==1 && !successful as a failed boot already, so a trial has tries=2.
	return BootControl{
		AndroidA:    withSlots(bc, "_a", 0x9f, 0x1e),
		LinuxBTrial: withSlots(bc, "_b", 0x9e, 0x2f),
		AndroidB:    withSlots(bc, "_b", 0x1e, 0x9f),
		LinuxATrial: withSlots(bc, "_a", 0x2f, 0x9e),
	}, nil
}
