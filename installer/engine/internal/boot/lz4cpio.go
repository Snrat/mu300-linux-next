// Package boot ports the host side of installer/runtime/boot-codec/boot.py: LZ4 legacy frames and
// newc CPIO archives of boot ramdisks, the generic MU300 Linux boot built from a device's stock boot v4
// template, the boot v4 layout and ramdisk metadata, and the U30 Pro / F50 Pro native containers.
// Outputs must equal the Python codec's byte for byte (testdata/vectors.json decides).
//
// The device-side functions (write, linux_slot, partition_device) stay with fusion-update on OpenWrt.
package boot

import (
	"bytes"
	"encoding/binary"
	"errors"
	"fmt"
	"sort"
	"strings"
	"unicode/utf8"
)

// Magic starts every LZ4 legacy frame.
var Magic = []byte{0x02, 0x21, 0x4c, 0x18}

const maxBlockOutput = 8 << 20

// Error is a refusal; Message is the text the Python codec raises.
type Error struct{ Message string }

func (e *Error) Error() string { return e.Message }

func fail(format string, args ...any) error { return &Error{Message: fmt.Sprintf(format, args...)} }

// errIndex stands for Python's IndexError where the codec reads past its input.
var errIndex = errors.New("index out of range")

// BlockDecode decodes one LZ4 block exactly like the codec's block_decode_python, edge cases included
// (a match offset with only one byte left is read from that byte).
func BlockDecode(data []byte) ([]byte, error) {
	out := []byte{}
	at := 0
	for at < len(data) {
		token := data[at]
		at++
		length := int(token >> 4)
		if length == 15 {
			for {
				if at >= len(data) {
					return nil, errIndex
				}
				extra := int(data[at])
				at++
				length += extra
				if extra != 255 {
					break
				}
			}
		}
		if at+length > len(data) {
			return nil, fail("Truncated LZ4 literals")
		}
		out = append(out, data[at:at+length]...)
		at += length
		if at == len(data) {
			break
		}
		var offset int
		if at+1 < len(data) {
			offset = int(data[at]) | int(data[at+1])<<8
		} else {
			offset = int(data[at]) // data[at:at+2] holds one byte
		}
		at += 2
		if offset == 0 || offset > len(out) {
			return nil, fail("Invalid LZ4 offset")
		}
		length = int(token&15) + 4
		if token&15 == 15 {
			for {
				if at >= len(data) {
					return nil, errIndex
				}
				extra := int(data[at])
				at++
				length += extra
				if extra != 255 {
					break
				}
			}
		}
		if len(out)+length > maxBlockOutput {
			return nil, fail("Oversized LZ4 block")
		}
		start := len(out) - offset
		for i := 0; i < length; i++ {
			out = append(out, out[start+i%offset])
		}
	}
	return out, nil
}

// frames returns, for each LZ4 legacy frame of ram, the (offset, size) of its blocks.
func frames(ram []byte) ([][][2]int, error) {
	var result [][][2]int
	at := 0
	for at < len(ram) {
		if !bytes.HasPrefix(ram[at:], Magic) {
			return nil, fail("Unsupported boot ramdisk compression")
		}
		at += 4
		var blocks [][2]int
		for at < len(ram) && !bytes.HasPrefix(ram[at:], Magic) {
			if at+4 > len(ram) {
				return nil, fail("Truncated LZ4 header")
			}
			size := int(binary.LittleEndian.Uint32(ram[at:]))
			at += 4
			if size == 0 {
				break
			}
			if size > 9<<20 || at+size > len(ram) {
				return nil, fail("Invalid LZ4 block")
			}
			blocks = append(blocks, [2]int{at, size})
			at += size
		}
		result = append(result, blocks)
	}
	return result, nil
}

// Archives decodes each LZ4 legacy frame of a ramdisk (the codec's archives()).
func Archives(ram []byte) ([][]byte, error) {
	var result [][]byte
	err := eachArchive(ram, func(a []byte) error { result = append(result, a); return nil })
	return result, err
}

// eachArchive hands each decoded frame to fn as soon as it is complete, like the Python generator, so
// an error fn returns comes before any later frame is decoded.
func eachArchive(ram []byte, fn func([]byte) error) error {
	at := 0
	for at < len(ram) {
		if !bytes.HasPrefix(ram[at:], Magic) {
			return fail("Unsupported boot ramdisk compression")
		}
		at += 4
		out := []byte{}
		for at < len(ram) && !bytes.HasPrefix(ram[at:], Magic) {
			if at+4 > len(ram) {
				return fail("Truncated LZ4 header")
			}
			size := int(binary.LittleEndian.Uint32(ram[at:]))
			at += 4
			if size == 0 {
				break
			}
			if size > 9<<20 || at+size > len(ram) {
				return fail("Invalid LZ4 block")
			}
			decoded, err := BlockDecode(ram[at : at+size])
			if err != nil {
				return err
			}
			out = append(out, decoded...)
			at += size
			if len(out) > 192<<20 {
				return fail("Oversized boot ramdisk")
			}
		}
		if err := fn(out); err != nil {
			return err
		}
	}
	return nil
}

// hexField parses one CPIO number like Python's int(field, 16): surrounding whitespace, a sign, a 0x
// prefix and single underscores between digits are accepted. A negative value, which only a damaged
// archive can hold and on which the Python loop misbehaves, is refused.
func hexField(field []byte) (int, error) {
	s := strings.Trim(string(field), " \t\n\r\v\f")
	bad := fail("invalid literal for int() with base 16: %s", bytesRepr(field))
	neg := false
	if s != "" && (s[0] == '+' || s[0] == '-') {
		neg = s[0] == '-'
		s = s[1:]
	}
	if len(s) >= 2 && s[0] == '0' && (s[1] == 'x' || s[1] == 'X') {
		s = s[2:]
		if strings.HasPrefix(s, "_") {
			s = s[1:]
		}
	}
	if s == "" || s[0] == '_' || s[len(s)-1] == '_' || strings.Contains(s, "__") {
		return 0, bad
	}
	value := 0
	for _, c := range s {
		var d int
		switch {
		case c == '_':
			continue
		case c >= '0' && c <= '9':
			d = int(c - '0')
		case c >= 'a' && c <= 'f':
			d = int(c-'a') + 10
		case c >= 'A' && c <= 'F':
			d = int(c-'A') + 10
		default:
			return 0, bad
		}
		value = value*16 + d
		if value > 1<<40 {
			return 0, bad
		}
	}
	if neg && value != 0 {
		return 0, fail("Invalid boot CPIO")
	}
	return value, nil
}

// bytesRepr is Python's repr() of a bytes value.
func bytesRepr(b []byte) string {
	quote := byte('\'')
	if bytes.IndexByte(b, '\'') >= 0 && bytes.IndexByte(b, '"') < 0 {
		quote = '"'
	}
	var s strings.Builder
	s.WriteByte('b')
	s.WriteByte(quote)
	for _, c := range b {
		switch {
		case c == '\\' || c == quote:
			s.WriteByte('\\')
			s.WriteByte(c)
		case c == '\t':
			s.WriteString(`\t`)
		case c == '\n':
			s.WriteString(`\n`)
		case c == '\r':
			s.WriteString(`\r`)
		case c < 0x20 || c >= 0x7f:
			fmt.Fprintf(&s, `\x%02x`, c)
		default:
			s.WriteByte(c)
		}
	}
	s.WriteByte(quote)
	return s.String()
}

// Entry is one file of a newc CPIO archive.
type Entry struct {
	Name string
	Data []byte
	Mode int
}

func nextNonZero(data []byte, at int) int {
	for i := at; i < len(data); i++ {
		if data[i] != 0 {
			return i
		}
	}
	return -1
}

func fieldsOf(header []byte) ([13]int, error) {
	var fields [13]int
	for i := range fields {
		v, err := hexField(header[6+i*8 : 14+i*8])
		if err != nil {
			return fields, err
		}
		fields[i] = v
	}
	return fields, nil
}

// Entries lists the files of one decompressed ramdisk stream (several newc archives with NUL padding
// are allowed; later entries override earlier ones when applied). TRAILER!!! is not listed.
func Entries(data []byte) ([]Entry, error) {
	var result []Entry
	err := eachEntry(data, func(e Entry) error { result = append(result, e); return nil })
	return result, err
}

// eachEntry hands each file to fn as it is read, like the Python generator: an error fn returns comes
// before a damaged later record is noticed.
func eachEntry(data []byte, fn func(Entry) error) error {
	at := 0
	for at < len(data) {
		next := nextNonZero(data, at)
		if next < 0 {
			break
		}
		at = next
		if at+110 > len(data) || !(bytes.Equal(data[at:at+6], []byte("070701")) || bytes.Equal(data[at:at+6], []byte("070702"))) {
			return fail("Invalid boot CPIO")
		}
		fields, err := fieldsOf(data[at : at+110])
		if err != nil {
			return err
		}
		size, namesize := fields[6], fields[11]
		end := at + 110 + namesize
		if namesize == 0 || end > len(data) || data[end-1] != 0 {
			return fail("Invalid CPIO name")
		}
		raw := data[at+110 : end-1]
		if !utf8.Valid(raw) {
			return fail("'utf-8' codec can't decode the CPIO name")
		}
		name := string(raw)
		at = (end + 3) &^ 3
		if at+size > len(data) {
			return fail("Truncated CPIO file")
		}
		if name != "TRAILER!!!" {
			if err := fn(Entry{Name: strings.TrimPrefix(name, "./"), Data: data[at : at+size], Mode: fields[1]}); err != nil {
				return err
			}
		}
		at = (at + size + 3) &^ 3
	}
	return nil
}

// OverlayFile is one file of an overlay archive.
type OverlayFile struct {
	Name string
	Data []byte
	Mode int
}

func record(name string, data []byte, mode, ino int) []byte {
	encoded := append([]byte(name), 0)
	fields := []int{ino, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(encoded), 0}
	var b bytes.Buffer
	b.WriteString("070701")
	for _, n := range fields {
		fmt.Fprintf(&b, "%08x", n)
	}
	b.Write(encoded)
	b.Write(make([]byte, (4-b.Len()%4)%4))
	b.Write(data)
	b.Write(make([]byte, (4-len(data)%4)%4))
	return b.Bytes()
}

// Overlay builds the codec's overlay ramdisk: one newc archive (directories first, by depth and name,
// then the files in the given order, then the trailer) in literal-only LZ4 blocks of at most 8 MiB.
func Overlay(files []OverlayFile) []byte {
	dirs := map[string]bool{}
	for _, f := range files {
		parts := strings.Split(f.Name, "/")
		for i := 1; i < len(parts); i++ {
			dirs[strings.Join(parts[:i], "/")] = true
		}
	}
	names := make([]string, 0, len(dirs))
	for d := range dirs {
		names = append(names, d)
	}
	sort.Slice(names, func(i, j int) bool {
		di, dj := strings.Count(names[i], "/"), strings.Count(names[j], "/")
		if di != dj {
			return di < dj
		}
		return names[i] < names[j]
	})
	var data bytes.Buffer
	ino := 1
	for _, d := range names {
		data.Write(record(d, nil, 0o040000|0o755, ino))
		ino++
	}
	for _, f := range files {
		data.Write(record(f.Name, f.Data, f.Mode, ino))
		ino++
	}
	data.Write(record("TRAILER!!!", nil, 0, ino))
	raw := data.Bytes()
	out := append([]byte(nil), Magic...)
	for at := 0; at < len(raw); at += 8 << 20 {
		end := at + 8<<20
		if end > len(raw) {
			end = len(raw)
		}
		chunk := raw[at:end]
		length := len(chunk)
		short := length
		if short > 15 {
			short = 15
		}
		block := []byte{byte(short << 4)}
		if length >= 15 {
			extra := length - 15
			block = append(block, bytes.Repeat([]byte{0xff}, extra/255)...)
			block = append(block, byte(extra%255))
		}
		block = append(block, chunk...)
		var size [4]byte
		binary.LittleEndian.PutUint32(size[:], uint32(len(block)))
		out = append(out, size[:]...)
		out = append(out, block...)
	}
	return out
}

// pySplit is Python's bytes.split() without arguments: runs of the six ASCII whitespace bytes.
func pySplit(b []byte) [][]byte {
	return bytes.FieldsFunc(b, func(r rune) bool {
		return r == ' ' || r == '\t' || r == '\n' || r == '\r' || r == '\v' || r == '\f'
	})
}

// pyStrip is Python's bytes.strip() without arguments.
func pyStrip(b []byte) []byte { return bytes.Trim(b, " \t\n\r\v\f") }
