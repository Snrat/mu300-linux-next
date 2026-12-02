// Package gpt validates both copies of a GUID partition table and finds its genuinely unallocated,
// 1 MiB-aligned ranges: installer/backend/gpt.py (gpt_backup_layout, gpt_space), with the same checks
// and messages. Geometry is always in 512-byte sectors; only the on-disk encoding uses the logical
// block size (512 or 4096).
package gpt

import (
	"bytes"
	"encoding/binary"
	"hash/crc32"
	"sort"
	"strings"
	"unicode/utf16"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pyerr"
)

// Part is one used table entry; Start and End are inclusive 512-byte sectors, N counts from 1.
type Part struct {
	N     int    `json:"n"`
	Start int64  `json:"start"`
	End   int64  `json:"end"`
	Name  string `json:"name"`
}

// Signature is an old filesystem found at the start of an unallocated range.
type Signature struct {
	Offset int64  `json:"offset"`
	Kind   string `json:"kind"`
}

// Space is gpt_space's result; the installers add SafeGaps and GapSignatures after reading the gaps.
type Space struct {
	SectorSize    int         `json:"sector_size"`
	Front         int64       `json:"front"`
	Tail          int64       `json:"tail"`
	Parts         []Part      `json:"parts"`
	Empty         []int       `json:"empty"`
	Gaps          [][2]int64  `json:"gaps"`
	Largest       int64       `json:"largest"`
	SafeGaps      [][2]int64  `json:"safe_gaps"`
	GapSignatures []Signature `json:"gap_signatures"`
	First, Last   []byte      `json:"-"`
}

// SectorSize is the logical block size whose LBA 1 holds the primary header.
func SectorSize(first []byte) (int, error) {
	var matches []int
	for _, n := range []int{512, 4096} {
		if len(first) >= n+8 && bytes.Equal(first[n:n+8], []byte("EFI PART")) {
			matches = append(matches, n)
		}
	}
	if len(matches) != 1 {
		return 0, pyerr.Value("Missing or ambiguous GPT logical sector size")
	}
	return matches[0], nil
}

type header struct {
	alternate, table, tableSectors int64
	guid, entries                  []byte
}

func parseHeader(raw []byte, block int, at int64) (header, error) {
	if len(raw) != block || !bytes.Equal(raw[:8], []byte("EFI PART")) {
		return header{}, pyerr.Value("Invalid GPT header")
	}
	size := int(binary.LittleEndian.Uint32(raw[12:]))
	if size < 92 || size > block {
		return header{}, pyerr.Value("Invalid GPT header size")
	}
	check := append([]byte(nil), raw[:size]...)
	expected := binary.LittleEndian.Uint32(check[16:])
	copy(check[16:20], make([]byte, 4))
	if crc32.ChecksumIEEE(check) != expected {
		return header{}, pyerr.Value("GPT header checksum failed")
	}
	current, alternate := binary.LittleEndian.Uint64(raw[24:]), binary.LittleEndian.Uint64(raw[32:])
	table := binary.LittleEndian.Uint64(raw[72:])
	count, entry := binary.LittleEndian.Uint32(raw[80:]), binary.LittleEndian.Uint32(raw[84:])
	if int64(current) != at || count < 1 || count > 1024 || entry != 128 {
		return header{}, pyerr.Value("Unsupported GPT geometry")
	}
	return header{alternate: int64(alternate), table: int64(table),
		tableSectors: (int64(count)*int64(entry) + int64(block) - 1) / int64(block),
		guid:         raw[56:72], entries: raw[80:92]}, nil
}

// BackupLayout checks the primary and backup headers of a disk of SECTORS 512-byte sectors and returns
// FRONT (the sectors from 0 to the end of the primary table) and TAIL (the first sector of the backup
// table): the ranges a backup must copy.
func BackupLayout(primary, backup []byte, sectors int64) (int64, int64, error) {
	block := len(primary)
	if block != 512 && block != 4096 || len(backup) != block || sectors%int64(block/512) != 0 {
		return 0, 0, pyerr.Value("Unsupported GPT logical sector size")
	}
	factor := int64(block / 512)
	logical := sectors / factor
	a, err := parseHeader(primary, block, 1)
	if err != nil {
		return 0, 0, err
	}
	b, err := parseHeader(backup, block, logical-1)
	if err != nil {
		return 0, 0, err
	}
	if a.alternate != logical-1 || b.alternate != 1 || !bytes.Equal(a.guid, b.guid) ||
		!bytes.Equal(a.entries, b.entries) || a.tableSectors != b.tableSectors {
		return 0, 0, pyerr.Value("GPT copies disagree")
	}
	front, tail := (a.table+a.tableSectors)*factor, b.table*factor
	if !(2*factor <= a.table*factor && a.table*factor < front && front <= 4096 && sectors-4096 <= tail &&
		tail+b.tableSectors*factor == sectors-factor) {
		return 0, 0, pyerr.Value("GPT backup range is invalid")
	}
	return front, tail, nil
}

// decodeName is bytes.decode('utf-16-le') of a table entry's name, up to its first NUL.
func decodeName(raw []byte) (string, error) {
	units := make([]uint16, len(raw)/2)
	for i := range units {
		units[i] = binary.LittleEndian.Uint16(raw[2*i:])
	}
	for i := 0; i < len(units); i++ {
		u := units[i]
		switch {
		case u >= 0xd800 && u < 0xdc00:
			if i+1 >= len(units) || units[i+1] < 0xdc00 || units[i+1] >= 0xe000 {
				return "", pyerr.New("UnicodeDecodeError", "'utf-16-le' codec can't decode the GPT name: illegal UTF-16 surrogate")
			}
			i++
		case u >= 0xdc00 && u < 0xe000:
			return "", pyerr.New("UnicodeDecodeError", "'utf-16-le' codec can't decode the GPT name: illegal encoding")
		}
	}
	name, _, _ := strings.Cut(string(utf16.Decode(units)), "\x00")
	return name, nil
}

// Read validates the GPT snapshot FIRST (sector 0 to the end of the primary table) and LAST (the backup
// table and header) of a disk of SECTORS 512-byte sectors.
func Read(first, last []byte, sectors int64) (*Space, error) {
	block, err := SectorSize(first)
	if err != nil {
		return nil, err
	}
	factor := int64(block / 512)
	// Python's slices: a short snapshot gives short headers, which BackupLayout rejects.
	primary, backup := first[block:min(2*block, len(first))], last[max(0, len(last)-block):]
	front, tail, err := BackupLayout(primary, backup, sectors)
	if err != nil {
		return nil, err
	}
	if int64(len(first)) != front*512 || int64(len(last)) != (sectors-tail)*512 {
		return nil, pyerr.Value("Incomplete GPT snapshot")
	}
	startLBA, endLBA := int64(binary.LittleEndian.Uint64(primary[40:])), int64(binary.LittleEndian.Uint64(primary[48:]))
	start, end := startLBA*factor, (endLBA+1)*factor-1
	if !bytes.Equal(primary[40:56], backup[40:56]) || !(front <= start && start <= end && end < tail) {
		return nil, pyerr.Value("GPT usable bounds disagree or overlap metadata")
	}
	table := int64(binary.LittleEndian.Uint64(primary[72:]))
	count, entry := int64(binary.LittleEndian.Uint32(primary[80:])), int64(binary.LittleEndian.Uint32(primary[84:]))
	from, to := table*int64(block), table*int64(block)+count*entry
	if to > int64(len(first)) || count*entry > int64(len(last)) {
		return nil, pyerr.Value("GPT table checksum/copy mismatch")
	}
	data := first[from:to]
	if !bytes.Equal(data, last[:count*entry]) || crc32.ChecksumIEEE(data) != binary.LittleEndian.Uint32(primary[88:]) {
		return nil, pyerr.Value("GPT table checksum/copy mismatch")
	}
	space := &Space{SectorSize: block, Front: front, Tail: tail, Parts: []Part{}, Empty: []int{}, Gaps: [][2]int64{},
		SafeGaps: [][2]int64{}, GapSignatures: []Signature{}, First: first, Last: last}
	for i := int64(0); i < count; i++ {
		raw := data[i*entry : (i+1)*entry]
		if bytes.Equal(raw[:16], make([]byte, 16)) {
			space.Empty = append(space.Empty, int(i))
			continue
		}
		a := int64(binary.LittleEndian.Uint64(raw[32:])) * factor
		b := (int64(binary.LittleEndian.Uint64(raw[40:]))+1)*factor - 1
		name, err := decodeName(raw[56:128])
		if err != nil {
			return nil, err
		}
		if !(start <= a && a <= b && b <= end) {
			return nil, pyerr.Value("GPT partition outside usable bounds: " + name)
		}
		space.Parts = append(space.Parts, Part{N: int(i) + 1, Start: a, End: b, Name: name})
	}
	ordered := append([]Part(nil), space.Parts...)
	sort.SliceStable(ordered, func(i, j int) bool { return ordered[i].Start < ordered[j].Start })
	ordered = append(ordered, Part{Start: end + 1, End: end})
	at := start
	for _, part := range ordered {
		if part.Start < at {
			return nil, pyerr.Value("Overlapping GPT partitions")
		}
		aligned := (at + 2047) / 2048 * 2048
		limit := part.Start / 2048 * 2048
		if limit > aligned {
			space.Gaps = append(space.Gaps, [2]int64{aligned, limit - aligned})
		}
		at = part.End + 1
	}
	if len(space.Empty) > 0 {
		for _, g := range space.Gaps {
			space.Largest = max(space.Largest, g[1])
		}
	}
	return space, nil
}
