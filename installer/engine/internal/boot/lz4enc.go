package boot

import (
	"bytes"
	"encoding/binary"
)

// The engine's own LZ4 compressor for boot ramdisk segments. The Python builder runs liblz4 at HC level 12
// (`lz4 -l -12`, or the lz4 module); a port of that is large and tied to one liblz4 version, so the engine
// compresses with hash chains and one-step lazy matching instead. The bytes differ from Python's (contract
// difference D23) while every LZ4 decoder, the kernel's included, yields the same data. On the U30 Air's
// real Android runtime and desktop segments this came within 1.6% of HC-12.
const (
	lz4MinMatch  = 4
	lz4LastLits  = 5  // the last five bytes of a block are literals
	lz4MFLimit   = 12 // the last match starts at least twelve bytes before the end of its block
	lz4MaxOffset = 65535
	lz4HashLog   = 16
	lz4Window    = 1 << 16
	lz4Depth     = 64   // earlier positions searched for each match
	lz4NiceLen   = 4096 // a match this long ends the search
	legacyBlock  = 8 << 20
)

// LZ4Bound is the largest block LZ4 allows for n input bytes (LZ4_compressBound); the kernel refuses more.
func LZ4Bound(n int) int { return n + n/255 + 16 }

type lz4Encoder struct {
	head  [1 << lz4HashLog]int32 // the newest position+1 with each hash, 0 for none
	chain [lz4Window]int32       // the previous position+1 with the same hash, by position modulo the window
}

func lz4Hash(v uint32) uint32 { return (v * 2654435761) >> (32 - lz4HashLog) }

func (e *lz4Encoder) insert(src []byte, p int) {
	h := lz4Hash(binary.LittleEndian.Uint32(src[p:]))
	e.chain[p&(lz4Window-1)] = e.head[h]
	e.head[h] = int32(p + 1)
}

// find returns the longest match for position ip among the earlier positions inserted with its hash, and
// its offset. A match never reaches into the block's last five bytes.
func (e *lz4Encoder) find(src []byte, ip int) (length, offset int) {
	limit := len(src) - lz4LastLits
	v := binary.LittleEndian.Uint32(src[ip:])
	cand := int(e.head[lz4Hash(v)]) - 1
	for tries := lz4Depth; cand >= 0 && tries > 0; tries-- {
		if ip-cand > lz4MaxOffset {
			break
		}
		// Within the window a chain slot still belongs to cand: it is overwritten 64 KiB later at the
		// earliest, and the search never goes that far back.
		if binary.LittleEndian.Uint32(src[cand:]) == v && (length == 0 || src[cand+length] == src[ip+length]) {
			l := lz4MinMatch
			for ip+l < limit && src[cand+l] == src[ip+l] {
				l++
			}
			if l > length {
				length, offset = l, ip-cand
				if ip+l >= limit || l >= lz4NiceLen {
					break
				}
			}
		}
		cand = int(e.chain[cand&(lz4Window-1)]) - 1
	}
	return length, offset
}

func lz4Length(dst []byte, n int) []byte {
	for n >= 255 {
		dst = append(dst, 255)
		n -= 255
	}
	return append(dst, byte(n))
}

// lz4Sequence appends literals followed by a match; a match length of 0 writes the block's final literals.
func lz4Sequence(dst, literals []byte, match, offset int) []byte {
	token := byte(min(len(literals), 15)) << 4
	if match > 0 {
		token |= byte(min(match-lz4MinMatch, 15))
	}
	dst = append(dst, token)
	if len(literals) >= 15 {
		dst = lz4Length(dst, len(literals)-15)
	}
	dst = append(dst, literals...)
	if match == 0 {
		return dst
	}
	dst = append(dst, byte(offset), byte(offset>>8))
	if match-lz4MinMatch >= 15 {
		dst = lz4Length(dst, match-lz4MinMatch-15)
	}
	return dst
}

// compress appends src as one independent LZ4 block to dst.
func (e *lz4Encoder) compress(dst, src []byte) []byte {
	clear(e.head[:])
	n, anchor, ip, inserted := len(src), 0, 0, 0
	insertTo := func(p int) {
		for ; inserted < p; inserted++ {
			e.insert(src, inserted)
		}
	}
	for ip <= n-lz4MFLimit {
		insertTo(ip)
		length, offset := e.find(src, ip)
		if length < lz4MinMatch {
			ip++
			continue
		}
		// Lazy matching: while the match one byte later is longer, take that one and leave this byte a literal.
		for ip+1 <= n-lz4MFLimit {
			insertTo(ip + 1)
			next, nextOffset := e.find(src, ip+1)
			if next <= length {
				break
			}
			ip, length, offset = ip+1, next, nextOffset
		}
		dst = lz4Sequence(dst, src[anchor:ip], length, offset)
		ip += length
		anchor = ip
	}
	return lz4Sequence(dst, src[anchor:], 0, 0)
}

// LZ4Legacy compresses data into an LZ4 legacy frame, the format of boot ramdisk segments: the magic, then
// for every 8 MiB of input a little-endian block size and an independent block. Each block is decoded again
// before it is used, so a compressor fault stops the build instead of reaching a device.
func LZ4Legacy(data []byte) ([]byte, error) {
	e := new(lz4Encoder)
	out := append([]byte(nil), Magic...)
	var block []byte
	for at := 0; at < len(data); at += legacyBlock {
		chunk := data[at:min(at+legacyBlock, len(data))]
		block = e.compress(block[:0], chunk)
		decoded, err := BlockDecode(block)
		if err != nil || !bytes.Equal(decoded, chunk) || len(block) > LZ4Bound(len(chunk)) {
			return nil, fail("LZ4 compressor self-check failed; nothing was written")
		}
		out = binary.LittleEndian.AppendUint32(out, uint32(len(block)))
		out = append(out, block...)
	}
	return out, nil
}
