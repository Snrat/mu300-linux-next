package boot

import (
	"bytes"
	"fmt"
	"regexp"
	"strconv"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pystr"
)

var routeDigest = regexp.MustCompile(`^[a-f0-9]{64}$`)

// NativeRoute is what native_inspect_route reports of a slot's native boot route.
type NativeRoute struct {
	Slot          string `json:"slot"`
	RamdiskSHA256 string `json:"ramdisk_sha256"`
}

// NativeInspectRoute is the codec's native_inspect_route: a bounded Android-side inspection of the native
// boot route in SLOT (no mount, no write). boot, vendor_boot and init_boot must be v4 containers with valid
// AVB footers, boot and vendor_boot must carry the same ramdisk (compared by device-side SHA-256), the
// vendor ramdisk table must be the single entry over it, and init_boot must hold an empty ramdisk only.
func NativeInspectRoute(read Reader, shell func(string) (string, error), slot string) (NativeRoute, error) {
	if slot != "a" && slot != "b" {
		return NativeRoute{}, fault.New(fault.Invalid, "Native Linux slot is unknown")
	}
	region := func(name string, offset, length int64) ([]byte, error) {
		first, count := offset/4096, (offset%4096+length+4095)/4096
		raw, err := read(fmt.Sprintf("dd if=/dev/block/by-name/%s_%s bs=4096 skip=%d count=%d 2>/dev/null", name, slot, first, count))
		if err != nil {
			return nil, err
		}
		if int64(len(raw)) != count*4096 {
			return nil, fault.New(fault.Invalid, "%s", "Incomplete native boot inspection: "+name)
		}
		return raw[offset%4096 : offset%4096+length], nil
	}
	headers, ends := map[string][]byte{}, map[string]int64{}
	for _, name := range NativeImages {
		out, err := shell("blockdev --getsize64 /dev/block/by-name/" + name + "_" + slot)
		if err != nil {
			return NativeRoute{}, err
		}
		size, err := strconv.ParseInt(pystr.Strip(out), 10, 64)
		if err != nil {
			return NativeRoute{}, fault.New(fault.Invalid, "invalid literal for int() with base 10: %s", pystr.Repr(pystr.Strip(out)))
		}
		if size < 4096 || size%4096 != 0 {
			return NativeRoute{}, fault.New(fault.Invalid, "Invalid native boot capacity")
		}
		if headers[name], err = region(name, 0, 4096); err != nil {
			return NativeRoute{}, err
		}
		tail, err := region(name, size-4096, 4096)
		if err != nil {
			return NativeRoute{}, err
		}
		footer := tail[len(tail)-64:]
		if !bytes.Equal(footer[:4], []byte("AVBf")) {
			return NativeRoute{}, fault.New(fault.Invalid, "%s", "Native boot footer is unavailable: "+name)
		}
		original, avb, length := be64(footer, 12), be64(footer, 20), be64(footer, 28)
		limit := uint64(size - 64)
		if original != avb || length == 0 || original < 4096 || avb > limit || length > limit-avb {
			return NativeRoute{}, fault.New(fault.Invalid, "%s", "Native boot footer is invalid: "+name)
		}
		ends[name] = int64(original)
	}
	bootHeader, vendor, init := headers["boot"], headers["vendor_boot"], headers["init_boot"]
	if !bytes.HasPrefix(bootHeader, []byte("ANDROID!")) || !bytes.HasPrefix(init, []byte("ANDROID!")) ||
		!bytes.HasPrefix(vendor, []byte("VNDRBOOT")) {
		return NativeRoute{}, fault.New(fault.Invalid, "Native boot container is missing")
	}
	if le32(vendor, 8) != 4 || le32(vendor, 12) != 4096 || le32(bootHeader, 40) != 4 || le32(init, 40) != 4 {
		return NativeRoute{}, fault.New(fault.Invalid, "Native boot v4 headers differ")
	}
	kernel, ram := int64(le32(bootHeader, 8)), int64(le32(bootHeader, 12))
	vendorRAM := int64(le32(vendor, 24))
	ramAt := 4096 + (kernel+4095)&^4095
	if kernel == 0 || ram == 0 || ram != vendorRAM || ramAt+ram > ends["boot"] {
		return NativeRoute{}, fault.New(fault.Invalid, "Native boot ramdisk copies differ")
	}
	dtb := int64(le32(vendor, 2100))
	table, count, entry, config := le32(vendor, 2112), le32(vendor, 2116), le32(vendor, 2120), int64(le32(vendor, 2124))
	tableAt := 4096 + (vendorRAM+4095)&^4095 + (dtb+4095)&^4095
	invalid := dtb == 0 || table != 108 || count != 1 || entry != 108 || tableAt+4096+config > ends["vendor_boot"]
	if !invalid {
		row, err := region("vendor_boot", tableAt, 108)
		if err != nil {
			return NativeRoute{}, err
		}
		invalid = int64(le32(row, 0)) != vendorRAM || le32(row, 4) != 0
	}
	if invalid {
		return NativeRoute{}, fault.New(fault.Invalid, "Native vendor ramdisk/DTB table is invalid")
	}
	regionSHA := func(name string, offset, length int64) (string, error) {
		out, err := shell(fmt.Sprintf("dd if=/dev/block/by-name/%s_%s bs=4096 skip=%d count=%d 2>/dev/null | head -c %d | sha256sum",
			name, slot, offset/4096, (length+4095)/4096, length))
		if err != nil {
			return "", err
		}
		fields := pystr.Split(out)
		if len(fields) == 0 || !routeDigest.MatchString(fields[0]) {
			return "", fault.New(fault.Invalid, "Native ramdisk digest unavailable")
		}
		return fields[0], nil
	}
	bootRAM, err := regionSHA("boot", ramAt, ram)
	if err != nil {
		return NativeRoute{}, err
	}
	vendorSHA, err := regionSHA("vendor_boot", 4096, ram)
	if err != nil {
		return NativeRoute{}, err
	}
	if bootRAM != vendorSHA {
		return NativeRoute{}, fault.New(fault.Invalid, "Native boot/vendor_boot ramdisks are inconsistent / 原生启动 ramdisk 不一致")
	}
	initKernel, initRAM := le32(init, 8), int64(le32(init, 12))
	if initKernel != 0 || initRAM <= 0 || initRAM > 65536 || 4096+initRAM > ends["init_boot"] {
		return NativeRoute{}, fault.New(fault.Invalid, "Native init_boot still contains Android startup")
	}
	data, err := region("init_boot", 4096, initRAM)
	if err != nil {
		return NativeRoute{}, err
	}
	archives, err := Archives(data)
	if err != nil {
		return NativeRoute{}, err
	}
	for _, archive := range archives {
		entries, err := Entries(archive)
		if err != nil {
			return NativeRoute{}, err
		}
		if len(entries) > 0 {
			return NativeRoute{}, fault.New(fault.Invalid, "Native init_boot overrides Linux startup / init_boot 仍有覆盖 Linux 的启动内容")
		}
	}
	digest, err := regionSHA("boot", ramAt, ram)
	if err != nil {
		return NativeRoute{}, err
	}
	return NativeRoute{Slot: slot, RamdiskSHA256: digest}, nil
}
