package boot

import (
	"bytes"
	"encoding/binary"
	"strings"
	"unicode/utf8"
)

var genericMagic = []byte("MU3BOOT\x01")

const genericHeader = 16 // struct '<8sII'

func le32(b []byte, at int) uint32 { return binary.LittleEndian.Uint32(b[at:]) }
func be64(b []byte, at int) uint64 { return binary.BigEndian.Uint64(b[at:]) }
func align(n int) int              { return (n + 4095) &^ 4095 }
func pad(n int) []byte             { return make([]byte, (4096-n%4096)%4096) }

// GenericPayload encodes a kernel and its device-independent LZ4 ramdisk (boot-components.bin).
func GenericPayload(kernel, ramdisk []byte) ([]byte, error) {
	if len(kernel) == 0 || !bytes.HasPrefix(ramdisk, Magic) || len(kernel)+len(ramdisk) >= 48<<20 {
		return nil, fail("Invalid generic boot components")
	}
	out := make([]byte, genericHeader, genericHeader+len(kernel)+len(ramdisk))
	copy(out, genericMagic)
	binary.LittleEndian.PutUint32(out[8:], uint32(len(kernel)))
	binary.LittleEndian.PutUint32(out[12:], uint32(len(ramdisk)))
	return append(append(out, kernel...), ramdisk...), nil
}

// GenericParts splits a generic payload into kernel and ramdisk.
func GenericParts(payload []byte) ([]byte, []byte, error) {
	if len(payload) < genericHeader || len(payload) >= 48<<20 {
		return nil, nil, fail("Invalid generic boot size")
	}
	kernelSize, ramdiskSize := int(le32(payload, 8)), int(le32(payload, 12))
	split := genericHeader + kernelSize
	if !bytes.Equal(payload[:8], genericMagic) || kernelSize == 0 || len(payload) != split+ramdiskSize ||
		!bytes.HasPrefix(payload[split:], Magic) {
		return nil, nil, fail("Invalid generic boot header")
	}
	return payload[genericHeader:split], payload[split:], nil
}

// GenericImage materializes the generic MU300 Linux boot v4 from this device's 64 MiB template, keeping
// its header fields and AVB extent.
func GenericImage(template, payload, extra []byte) ([]byte, error) {
	if len(template) != 64<<20 || !bytes.Equal(template[:8], []byte("ANDROID!")) || le32(template, 40) != 4 {
		return nil, fail("Generic boot requires this device's 64 MiB boot v4 template")
	}
	kernel, ramdisk, err := GenericParts(payload)
	if err != nil {
		return nil, err
	}
	header := append([]byte(nil), template[:4096]...)
	binary.LittleEndian.PutUint32(header[8:], uint32(len(kernel)))
	binary.LittleEndian.PutUint32(header[12:], uint32(len(ramdisk)+len(extra)))
	binary.LittleEndian.PutUint32(header[1580:], 0)
	cmdline := make([]byte, 1536)
	copy(cmdline, "loglevel=5\x00")
	copy(header[44:1580], cmdline)
	avb, _, err := NativeFooter(template)
	if err != nil {
		return nil, err
	}
	if len(header)+align(len(kernel))+len(ramdisk)+len(extra)+len(avb)+4095 >= 48<<20 {
		return nil, fail("Generic boot exceeds the space before persistent diagnostics")
	}
	body := make([]byte, 0, len(header)+align(len(kernel))+len(ramdisk)+len(extra))
	body = append(append(append(append(append(body, header...), kernel...), pad(len(kernel))...), ramdisk...), extra...)
	return NativeRetain(template, body)
}

// Layout is the ramdisk extent and AVB bounds of a boot v4 image of the given family ("mu300" or "e5").
type Layout struct{ Start, Size, AVB, AVBSize, Limit int }

// ImageLayout checks a boot v4 image and returns its layout (the codec's layout()).
func ImageLayout(image []byte, family string) (Layout, error) {
	invalid := fail("Invalid boot v4 image")
	if len(image) < 4096+64 {
		return Layout{}, invalid
	}
	header, footer := image[:4096], image[len(image)-64:]
	if (family != "e5" && family != "mu300") || len(image) != 64<<20 || !bytes.Equal(header[:8], []byte("ANDROID!")) ||
		le32(header, 40) != 4 || !bytes.Equal(footer[:4], []byte("AVBf")) {
		return Layout{}, invalid
	}
	kernel, size := int(le32(header, 8)), int(le32(header, 12))
	start := 4096 + align(kernel)
	original, avb, avbSize := be64(footer, 12), be64(footer, 20), be64(footer, 28)
	limit := 48 << 20
	if family == "e5" {
		limit = 56 << 20
	}
	// avb + avbSize > limit, without the wrap-around uint64 would allow (Python's ints do not overflow)
	tooBig := avb > uint64(limit) || avbSize > uint64(limit)-avb
	if kernel == 0 || size == 0 || uint64(start+size) > avb || tooBig || original != avb {
		return Layout{}, fail("Invalid boot payload bounds")
	}
	return Layout{start, size, int(avb), int(avbSize), limit}, nil
}

// File is a ramdisk file found by Metadata: its content and CPIO mode.
type File struct {
	Data []byte
	Mode int
}

type blockStream struct {
	blocks   [][]byte
	next     int
	buffer   []byte
	at       int
	position int
	decode   func(i int) ([]byte, error)
}

func (s *blockStream) fill() (bool, error) {
	if s.next >= len(s.blocks) {
		return false, nil
	}
	b, err := s.decode(s.next)
	if err != nil {
		return false, err
	}
	s.next++
	s.buffer, s.at = b, 0
	return true, nil
}

func (s *blockStream) take(length int, keep bool) ([]byte, error) {
	var result []byte
	for remaining := length; remaining > 0; {
		if s.at == len(s.buffer) {
			ok, err := s.fill()
			if err != nil {
				return nil, err
			}
			if !ok {
				return nil, fail("Truncated CPIO stream")
			}
			continue
		}
		count := remaining
		if left := len(s.buffer) - s.at; count > left {
			count = left
		}
		if keep {
			result = append(result, s.buffer[s.at:s.at+count]...)
		}
		s.at += count
		s.position += count
		remaining -= count
	}
	if keep && result == nil {
		result = []byte{}
	}
	return result, nil
}

// header skips inter-archive NUL padding and returns the next 110-byte header, or nil at the end.
func (s *blockStream) header() ([]byte, error) {
	for {
		if s.at == len(s.buffer) {
			ok, err := s.fill()
			if err != nil {
				return nil, err
			}
			if !ok {
				return nil, nil
			}
			continue
		}
		next := nextNonZero(s.buffer, s.at)
		end := len(s.buffer)
		if next >= 0 {
			end = next
		}
		s.position += end - s.at
		s.at = end
		if next >= 0 {
			return s.take(110, true)
		}
	}
}

// Metadata reads the ramdisk of a boot v4 image as a stream and returns the files wanted selects
// (later entries override earlier ones), without keeping the rest.
func Metadata(image []byte, family string, wanted func(string) bool) (map[string]File, error) {
	layout, err := ImageLayout(image, family)
	if err != nil {
		return nil, err
	}
	ram := image[layout.Start : layout.Start+layout.Size]
	all, err := frames(ram)
	if err != nil {
		return nil, err
	}
	result := map[string]File{}
	for _, blocks := range all {
		blocks := blocks
		s := &blockStream{blocks: make([][]byte, len(blocks)), decode: func(i int) ([]byte, error) {
			return BlockDecode(ram[blocks[i][0] : blocks[i][0]+blocks[i][1]])
		}}
		for {
			h, err := s.header()
			if err != nil {
				return nil, err
			}
			if h == nil {
				break
			}
			if !bytes.Equal(h[:6], []byte("070701")) && !bytes.Equal(h[:6], []byte("070702")) {
				return nil, fail("Invalid boot CPIO")
			}
			fields, err := fieldsOf(h)
			if err != nil {
				return nil, err
			}
			length, namesize := fields[6], fields[11]
			if namesize <= 0 || namesize > 4096 {
				return nil, fail("Invalid CPIO filename")
			}
			raw, err := s.take(namesize, true)
			if err != nil {
				return nil, err
			}
			if raw[len(raw)-1] != 0 {
				return nil, fail("Invalid CPIO filename")
			}
			if !utf8.Valid(raw[:len(raw)-1]) {
				return nil, fail("'utf-8' codec can't decode the CPIO name")
			}
			name := strings.TrimPrefix(string(raw[:len(raw)-1]), "./")
			if _, err := s.take((4-s.position%4)%4, false); err != nil {
				return nil, err
			}
			if name != "TRAILER!!!" && wanted(name) {
				data, err := s.take(length, true)
				if err != nil {
					return nil, err
				}
				result[name] = File{Data: data, Mode: fields[1]}
			} else if _, err := s.take(length, false); err != nil {
				return nil, err
			}
			if _, err := s.take((4-s.position%4)%4, false); err != nil {
				return nil, err
			}
		}
	}
	return result, nil
}
