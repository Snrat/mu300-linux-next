package boot

import (
	"bytes"
	"encoding/binary"
	"fmt"
	"testing"
)

// strictBlock decodes one block and enforces the LZ4 block format's end rules against the decoded length
// (the strictest decoders check them): the block ends with literals, the last match starts at least 12
// bytes and ends at least 5 bytes before the end, offsets stay within 64 KiB of data already decoded.
func strictBlock(block []byte) ([]byte, error) {
	var out []byte
	lastStart, lastEnd, matched := 0, 0, false
	length := func(i int, n int) (int, int, error) {
		for {
			if i >= len(block) {
				return 0, 0, fmt.Errorf("length runs past the block")
			}
			b := block[i]
			i++
			n += int(b)
			if b != 255 {
				return n, i, nil
			}
		}
	}
	for i := 0; ; {
		if i >= len(block) {
			return nil, fmt.Errorf("block ends without its final literals")
		}
		token := block[i]
		i++
		lit := int(token >> 4)
		var err error
		if lit == 15 {
			if lit, i, err = length(i, lit); err != nil {
				return nil, err
			}
		}
		if i+lit > len(block) {
			return nil, fmt.Errorf("literals run past the block")
		}
		out = append(out, block[i:i+lit]...)
		i += lit
		if i == len(block) {
			if token&15 != 0 {
				return nil, fmt.Errorf("the final sequence carries a match length")
			}
			break
		}
		if i+2 > len(block) {
			return nil, fmt.Errorf("offset runs past the block")
		}
		offset := int(binary.LittleEndian.Uint16(block[i:]))
		i += 2
		if offset == 0 || offset > len(out) {
			return nil, fmt.Errorf("offset %d with %d bytes decoded", offset, len(out))
		}
		match := int(token&15) + lz4MinMatch
		if token&15 == 15 {
			if match, i, err = length(i, match); err != nil {
				return nil, err
			}
		}
		lastStart, matched = len(out), true
		for k := 0; k < match; k++ {
			out = append(out, out[len(out)-offset])
		}
		lastEnd = len(out)
	}
	if matched && (lastStart > len(out)-lz4MFLimit || lastEnd > len(out)-lz4LastLits) {
		return nil, fmt.Errorf("last match [%d,%d) too close to the end of %d bytes", lastStart, lastEnd, len(out))
	}
	return out, nil
}

// checkFrame decodes a legacy frame strictly and through the codec's own reader.
func checkFrame(t *testing.T, name string, data []byte) []byte {
	t.Helper()
	frame, err := LZ4Legacy(data)
	if err != nil {
		t.Fatalf("%s: %v", name, err)
	}
	if !bytes.HasPrefix(frame, Magic) {
		t.Fatalf("%s: no legacy magic", name)
	}
	var strict []byte
	for at := 4; at < len(frame); {
		size := int(binary.LittleEndian.Uint32(frame[at:]))
		at += 4
		block := frame[at : at+size]
		at += size
		decoded, err := strictBlock(block)
		if err != nil {
			t.Fatalf("%s: %v", name, err)
		}
		if len(decoded) > legacyBlock || size > LZ4Bound(len(decoded)) {
			t.Fatalf("%s: block of %d bytes for %d decoded", name, size, len(decoded))
		}
		strict = append(strict, decoded...)
	}
	if !bytes.Equal(strict, data) {
		t.Fatalf("%s: strict decode differs", name)
	}
	archives, err := Archives(frame)
	if err != nil || len(archives) != 1 || !bytes.Equal(archives[0], data) {
		t.Fatalf("%s: the codec reads back something else (%v)", name, err)
	}
	return frame
}

func pattern(kind string, size int) []byte {
	switch kind {
	case "zeros":
		return make([]byte, size)
	case "random":
		return xorshift(uint32(size)+7, size)
	case "text":
		return bytes.Repeat([]byte("MU300-LINUX: stage=init "), size/24+1)[:size]
	}
	// mixed: random runs, repeated records and zero padding, like a CPIO of binaries and property areas
	var b bytes.Buffer
	for i := 0; b.Len() < size; i++ {
		b.Write(xorshift(uint32(i)+1, 300+i%700))
		b.WriteString(fmt.Sprintf("070701%08x%08x", i, i*3))
		b.Write(make([]byte, (i%5)*1000))
		b.Write(xorshift(uint32(i%7)+100, 2000))
	}
	return b.Bytes()[:size]
}

func TestLZ4LegacyRoundTrip(t *testing.T) {
	for _, kind := range []string{"zeros", "random", "text", "mixed"} {
		for _, size := range []int{0, 1, 4, 5, 11, 12, 13, 14, 15, 16, 17, 20, 31, 64, 255, 256, 270, 1000, 65535, 65536, 70000, 300000} {
			checkFrame(t, fmt.Sprintf("%s/%d", kind, size), pattern(kind, size))
		}
	}
}

func TestLZ4LegacyBlocks(t *testing.T) {
	// 8 MiB per block; a short last block, also one of under 13 bytes that cannot hold a match
	for _, size := range []int{legacyBlock, legacyBlock + 1, legacyBlock + 12, legacyBlock + 13, 2*legacyBlock + 4321} {
		data := pattern("mixed", size)
		frame := checkFrame(t, fmt.Sprintf("mixed/%d", size), data)
		blocks := 0
		for at := 4; at < len(frame); blocks++ {
			at += 4 + int(binary.LittleEndian.Uint32(frame[at:]))
		}
		if want := (size + legacyBlock - 1) / legacyBlock; blocks != want {
			t.Errorf("%d bytes: %d blocks, want %d", size, blocks, want)
		}
	}
}

func TestLZ4LegacyCompresses(t *testing.T) {
	zeros := checkFrame(t, "zeros", make([]byte, legacyBlock))
	if len(zeros) > 40<<10 {
		t.Errorf("8 MiB of zeros took %d bytes", len(zeros))
	}
	text := checkFrame(t, "text", pattern("text", 1<<20))
	if len(text) > 8<<10 {
		t.Errorf("1 MiB of repeated text took %d bytes", len(text))
	}
	random := pattern("random", 1<<20)
	if frame := checkFrame(t, "random", random); len(frame) > 4+4+LZ4Bound(len(random)) {
		t.Errorf("random data took %d bytes", len(frame))
	}
	again, _ := LZ4Legacy(pattern("mixed", 1<<20))
	once, _ := LZ4Legacy(pattern("mixed", 1<<20))
	if !bytes.Equal(again, once) {
		t.Error("the compressor is not deterministic")
	}
}

func FuzzLZ4Legacy(f *testing.F) {
	for _, seed := range [][]byte{nil, []byte("a"), make([]byte, 100), pattern("text", 500), pattern("mixed", 5000)} {
		f.Add(seed)
	}
	f.Fuzz(func(t *testing.T, data []byte) {
		checkFrame(t, "fuzz", data)
	})
}
