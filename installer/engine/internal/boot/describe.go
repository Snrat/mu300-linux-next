package boot

import (
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
)

func sha256Hex(data []byte) string {
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:])
}

// Describe is what a boot holds once its LZ4 segments are decoded (generate.py describe_boot, the
// conformance harness's boot-content view, contract D23): the header without its ramdisk size, the
// kernel, each ramdisk archive's files, the AVB data and the footer without the sizes that follow from
// the compressed length, and whether everything else is zero.
func Describe(image []byte) (map[string]any, error) {
	kernel, ramdisk := int(binary.LittleEndian.Uint32(image[8:])), int(binary.LittleEndian.Uint32(image[12:]))
	start := 4096 + align(kernel)
	header := append([]byte(nil), image[:4096]...)
	copy(header[12:16], make([]byte, 4))
	avb, avbSize := int(binary.BigEndian.Uint64(image[len(image)-44:])), int(binary.BigEndian.Uint64(image[len(image)-36:]))
	footer := append([]byte(nil), image[len(image)-64:]...)
	copy(footer[12:36], make([]byte, 24))
	archives, err := Archives(image[start : start+ramdisk])
	if err != nil {
		return nil, err
	}
	listed := [][][]any{}
	for _, a := range archives {
		entries, err := Entries(a)
		if err != nil {
			return nil, err
		}
		rows := [][]any{}
		for _, e := range entries {
			rows = append(rows, []any{e.Name, sha256Hex(e.Data), e.Mode})
		}
		listed = append(listed, rows)
	}
	zero := func(b []byte) bool {
		for _, c := range b {
			if c != 0 {
				return false
			}
		}
		return true
	}
	return map[string]any{"bytes": len(image), "header": sha256Hex(header), "kernel": sha256Hex(image[4096 : 4096+kernel]),
		"archives": listed, "avb": sha256Hex(image[avb : avb+avbSize]), "footer": sha256Hex(footer),
		"padding_zero": zero(image[start+ramdisk:avb]) && zero(image[avb+avbSize:len(image)-64])}, nil
}
