package boot

import (
	"bytes"
	"encoding/binary"
	"math/big"
)

// NativeImages are the UMS9632 boot containers, in the order the codec builds them.
var NativeImages = []string{"boot", "vendor_boot", "init_boot"}

// nativeBounds is the codec's native_bounds: data[offset:offset+size] within the partition.
func nativeBounds(data []byte, offset, size int) ([]byte, error) {
	if offset < 0 || offset > len(data) || size < 0 || size > len(data)-offset {
		return nil, fail("Native boot extent exceeds its partition / 原生启动镜像范围越界")
	}
	return data[offset : offset+size], nil
}

// NativeFooter returns the AVB metadata and the 64-byte AVB footer of a boot partition image.
func NativeFooter(data []byte) ([]byte, []byte, error) {
	if len(data) < 4096 || !bytes.Equal(data[len(data)-64:len(data)-60], []byte("AVBf")) {
		return nil, nil, fail("Native boot AVB container is missing / 原生启动镜像容器缺失")
	}
	original, offset, size := be64(data, len(data)-52), be64(data, len(data)-44), be64(data, len(data)-36)
	// offset + size > len - 64, compared without uint64 wrap-around
	end := new(big.Int).Add(new(big.Int).SetUint64(offset), new(big.Int).SetUint64(size))
	if size == 0 || original > offset || end.Cmp(big.NewInt(int64(len(data)-64))) > 0 {
		return nil, nil, fail("Invalid native boot footer / 原生启动镜像尾部范围无效")
	}
	return append([]byte(nil), data[offset:offset+size]...), append([]byte(nil), data[len(data)-64:]...), nil
}

// NativeRetain places payload in a copy of template's partition layout, keeping its AVB metadata and
// footer and recording the new payload end in the footer.
func NativeRetain(template, payload []byte) ([]byte, error) {
	metadata, footer, err := NativeFooter(template)
	if err != nil {
		return nil, err
	}
	end := len(payload) + (4096-len(payload)%4096)%4096
	if end+len(metadata)+64 > len(template) {
		return nil, fail("Native boot payload exceeds partition / 原生启动内容超出分区容量")
	}
	out := make([]byte, len(template))
	copy(out, payload)
	copy(out[end:], metadata)
	binary.BigEndian.PutUint64(footer[12:], uint64(end))
	binary.BigEndian.PutUint64(footer[20:], uint64(end))
	binary.BigEndian.PutUint64(footer[28:], uint64(len(metadata)))
	copy(out[len(template)-64:], footer)
	return out, nil
}

// NativeBootParts returns the kernel and ramdisk of a native boot v4 image (header size 1584).
func NativeBootParts(data []byte) ([]byte, []byte, error) {
	if len(data) < 4096 || !bytes.Equal(data[:8], []byte("ANDROID!")) || le32(data, 40) != 4 || le32(data, 20) != 1584 {
		return nil, nil, fail("Native Android boot v4 required / 需要原生 Android v4 启动镜像")
	}
	if _, _, err := NativeFooter(data); err != nil {
		return nil, nil, err
	}
	kernel, ram := int(le32(data, 8)), int(le32(data, 12))
	original := be64(data, len(data)-52)
	if uint64(4096+align(kernel)+ram) > original {
		return nil, nil, fail("Native boot payload overlaps AVB metadata")
	}
	k, err := nativeBounds(data, 4096, kernel)
	if err != nil {
		return nil, nil, err
	}
	r, err := nativeBounds(data, 4096+align(kernel), ram)
	return k, r, err
}

// NativeVendorParts returns the ramdisk, DTB, bootconfig and ramdisk table of a vendor_boot v4 image.
func NativeVendorParts(data []byte) (ram, dtb, config, table []byte, err error) {
	if len(data) < 4096 || !bytes.Equal(data[:8], []byte("VNDRBOOT")) || le32(data, 8) != 4 || le32(data, 12) != 4096 {
		return nil, nil, nil, nil, fail("Native vendor_boot v4 required / 需要原生 vendor_boot v4")
	}
	if _, _, err := NativeFooter(data); err != nil {
		return nil, nil, nil, nil, err
	}
	ramSize, dtSize := int(le32(data, 24)), int(le32(data, 2100))
	tableSize, count, entrySize, bcSize := int(le32(data, 2112)), le32(data, 2116), le32(data, 2120), int(le32(data, 2124))
	if dtSize == 0 || count != 1 || entrySize != 108 || tableSize != 108 {
		return nil, nil, nil, nil, fail("Unsupported vendor ramdisk table / 不支持的厂商启动片段表")
	}
	dt := 4096 + align(ramSize)
	tableAt := dt + align(dtSize)
	if uint64(tableAt+4096+bcSize) > be64(data, len(data)-52) {
		return nil, nil, nil, nil, fail("Vendor boot payload overlaps AVB metadata")
	}
	if table, err = nativeBounds(data, tableAt, tableSize); err != nil {
		return
	}
	if int(le32(table, 0)) != ramSize || le32(table, 4) != 0 {
		return nil, nil, nil, nil, fail("Invalid vendor ramdisk entry / 厂商启动片段范围不一致")
	}
	if ram, err = nativeBounds(data, 4096, ramSize); err != nil {
		return
	}
	if dtb, err = nativeBounds(data, dt, dtSize); err != nil {
		return
	}
	config, err = nativeBounds(data, tableAt+4096, bcSize)
	return
}

var ownedTokens = [][]byte{[]byte("u30pro_sim_mux.layout="), []byte("u30pro_ump965x_fgu.battery_present="),
	[]byte("u30pro_sgm41513.battery_present="), []byte("f50pro_external_power_only=")}

var f50proTokens = [][]byte{[]byte("u30pro_sim_mux.layout=mu3356"), []byte("u30pro_ump965x_fgu.battery_present=0"),
	[]byte("u30pro_sgm41513.battery_present=0"), []byte("f50pro_external_power_only=1")}

func owned(token []byte) bool {
	for _, p := range ownedTokens {
		if bytes.HasPrefix(token, p) {
			return true
		}
	}
	return false
}

// NativeImage builds one UMS9632 container (boot, vendor_boot or init_boot) from the canonical MU300
// boot and this device's templates of the three partitions.
func NativeImage(canonical []byte, templates map[string][]byte, name string) ([]byte, error) {
	known := false
	for _, n := range NativeImages {
		known = known || n == name
	}
	if !known {
		return nil, fail("Unknown native boot container")
	}
	kernel, ram, err := NativeBootParts(canonical)
	if err != nil {
		return nil, err
	}
	command := canonical[44:1580]
	first := pySplit(bytes.SplitN(command, []byte{0}, 2)[0])
	if bytes.IndexByte(command, 0) < 0 || len(first) == 0 || !bytes.Equal(first[0], []byte("loglevel=5")) ||
		len(kernel) == 0 || len(ram) == 0 {
		return nil, fail("Invalid MU300 canonical boot input")
	}
	template, ok := templates[name]
	if !ok {
		return nil, fail("Missing native boot template: %s", name)
	}
	var payload []byte
	if name == "vendor_boot" {
		_, dtb, config, table, err := NativeVendorParts(template)
		if err != nil {
			return nil, err
		}
		header := append([]byte(nil), template[:4096]...)
		product := []byte("u30pro")
		if bytes.HasPrefix(ram, Magic) { // a legacy opaque ramdisk keeps the default product
			err := eachArchive(ram, func(archive []byte) error {
				return eachEntry(archive, func(e Entry) error {
					if e.Name == "etc/mu300-model" {
						value := pyStrip(e.Data)
						if e.Mode&0o170000 != 0o100000 || !(bytes.Equal(value, []byte("u30pro")) || bytes.Equal(value, []byte("f50pro"))) {
							return fail("Invalid native product marker")
						}
						product = value
					}
					return nil
				})
			})
			if err != nil {
				return nil, err
			}
		}
		original := pySplit(bytes.SplitN(header[28:2076], []byte{0}, 2)[0])
		var tokens [][]byte
		anyOwned := false
		for _, t := range original {
			if owned(t) {
				anyOwned = true
			} else {
				tokens = append(tokens, t)
			}
		}
		isF50 := bytes.Equal(product, []byte("f50pro"))
		if isF50 {
			tokens = append(tokens, f50proTokens...)
		}
		cmdline := bytes.Join(tokens, []byte(" "))
		if len(cmdline) >= 2048 {
			return nil, fail("Native vendor command line exceeds capacity")
		}
		if isF50 || anyOwned {
			field := make([]byte, 2048)
			copy(field, cmdline)
			copy(header[28:2076], field)
		}
		table = append([]byte(nil), table...)
		binary.LittleEndian.PutUint32(table[0:], uint32(len(ram)))
		binary.LittleEndian.PutUint32(header[24:], uint32(len(ram)))
		payload = append(append(append(append(append(append(append(append([]byte(nil), header...), ram...),
			pad(len(ram))...), dtb...), pad(len(dtb))...), table...), pad(len(table))...), config...)
	} else {
		beforeKernel, _, err := NativeBootParts(template)
		if err != nil {
			return nil, err
		}
		header := append([]byte(nil), template[:4096]...)
		if name == "init_boot" {
			if len(beforeKernel) > 0 {
				return nil, fail("Unexpected kernel in init_boot / init_boot 不应包含内核")
			}
			kernel, ram = nil, Overlay(nil)
		} else {
			copy(header[44:1580], command)
		}
		binary.LittleEndian.PutUint32(header[8:], uint32(len(kernel)))
		binary.LittleEndian.PutUint32(header[12:], uint32(len(ram)))
		binary.LittleEndian.PutUint32(header[1580:], 0)
		payload = append(append(append(append([]byte(nil), header...), kernel...), pad(len(kernel))...), ram...)
	}
	return NativeRetain(template, payload)
}
