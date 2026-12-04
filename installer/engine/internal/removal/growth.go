package removal

import (
	"bytes"
	_ "embed"
	"encoding/binary"
	"regexp"
	"strconv"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
)

// backend/android_growth_boot.py: a one-shot Android pre-mount F2FS maintenance. Android's own slot
// boots its verified boot with a Magisk overlay.d hook added to the ramdisk; the hook wraps the stock
// fsck/resize of the decrypted mapper before it is mounted, so the keys never leave Android. The
// original boot is restored before Android returns. generate.py --check keeps these templates identical
// to the Python ones.

//go:embed growth/wrapper.sh
var growthWrapper string

//go:embed growth/setup.sh
var growthSetup string

//go:embed growth/finish.sh
var growthFinish string

// GrowthValues are the values android_growth_boot.scripts renders into its templates, in its order.
type GrowthValues struct {
	Base, Node, Disk, ID, Operation, Mapping, Slot, BootPart, Other string
	Target, Before                                                  int64
	UUID, CID, AndroidSHA, FsckSHA, ResizeSHA, GPTChecks, Storage   string
}

var unexpanded = regexp.MustCompile(`@[A-Z_]+@`)

func (v GrowthValues) render(source string) ([]byte, error) {
	for _, pair := range [][2]string{{"BASE", v.Base}, {"NODE", v.Node}, {"DISK", v.Disk}, {"ID", v.ID},
		{"OPERATION", v.Operation}, {"MAPPING", v.Mapping}, {"SLOT", v.Slot}, {"BOOT_PART", v.BootPart},
		{"OTHER", v.Other}, {"TARGET", strconv.FormatInt(v.Target, 10)}, {"SECTORS", strconv.FormatInt(v.Target/512, 10)},
		{"BEFORE", strconv.FormatInt(v.Before, 10)}, {"MINIMUM", strconv.FormatInt(v.Target-(4<<20), 10)},
		{"UUID", v.UUID}, {"CID", v.CID}, {"ANDROID_SHA", v.AndroidSHA}, {"FSCK_SHA", v.FsckSHA},
		{"RESIZE_SHA", v.ResizeSHA}, {"GPT_CHECKS", v.GPTChecks}, {"STORAGE", v.Storage}, {"UFS_ENV", ":"}} {
		source = strings.ReplaceAll(source, "@"+pair[0]+"@", pair[1])
	}
	if unexpanded.MatchString(source) {
		return nil, fault.New(fault.Invalid, "Unexpanded Android growth template")
	}
	return []byte(strings.ReplaceAll(source, "e5_storage_identity", "mu300_storage_identity")), nil
}

// GrowthFiles are the overlay files of the maintenance boot: the init.rc fragment and the setup,
// wrapper and finish scripts, named after the operation's transaction.
func GrowthFiles(v GrowthValues) ([]File, error) {
	prefix := "openwrt-grow-" + v.ID
	rc := "on post-fs\n    setprop sys.openwrt.growth " + v.ID + "\n" +
		"    exec u:r:magisk:s0 root root -- /system/bin/sh ${MAGISKTMP}/" + prefix +
		"-setup.sh ${MAGISKTMP}/" + prefix + "-wrapper.sh\n\non post-fs-data\n" +
		"    exec u:r:magisk:s0 root root -- /system/bin/sh ${MAGISKTMP}/" + prefix + "-finish.sh\n"
	files := []File{{prefix + ".rc", []byte(rc)}}
	for _, t := range [][2]string{{"-setup.sh", growthSetup}, {"-wrapper.sh", growthWrapper}, {"-finish.sh", growthFinish}} {
		data, err := v.render(t[1])
		if err != nil {
			return nil, err
		}
		files = append(files, File{prefix + t[0], data})
	}
	return files, nil
}

// VerifyImage is android_growth_boot.verify_image: the maintenance boot UPDATED may differ from Android's
// ORIGINAL only in its ramdisk (and the ramdisk length and v4 signature size in the header).
func VerifyImage(original, updated []byte, container string) error {
	if container != "boot" && container != "init_boot" {
		return fault.New(fault.Invalid, "Unknown Android maintenance container")
	}
	expected := 64 << 20
	if container == "init_boot" {
		expected = 8 << 20
	}
	if len(original) != expected || len(updated) != len(original) {
		return fault.New(fault.Invalid, "Android maintenance boot size differs")
	}
	for _, data := range [][]byte{original, updated} {
		if version := binary.LittleEndian.Uint32(data[40:]); !bytes.HasPrefix(data, []byte("ANDROID!")) || version != 3 && version != 4 {
			return fault.New(fault.Invalid, "Unsupported Android maintenance boot header")
		}
	}
	a, b := append([]byte(nil), original[:4096]...), append([]byte(nil), updated[:4096]...)
	for _, header := range [][]byte{a, b} {
		copy(header[12:16], make([]byte, 4))
		if binary.LittleEndian.Uint32(header[40:]) == 4 {
			copy(header[1580:1584], make([]byte, 4))
		}
	}
	size := int(binary.LittleEndian.Uint32(original[8:]))
	end := 4096 + (size+4095)&^4095
	ramdisk := int(binary.LittleEndian.Uint32(updated[12:]))
	validKernel := size > 0
	if container == "init_boot" {
		validKernel = size == 0 && binary.LittleEndian.Uint32(original[40:]) == 4
	}
	if !bytes.Equal(a, b) || !validKernel || ramdisk == 0 || !bytes.Equal(original[4096:end], updated[4096:end]) ||
		end+ramdisk > len(updated)-4096 {
		return fault.New(fault.Invalid, "Android maintenance boot changed outside its ramdisk")
	}
	if bytes.Equal(original, updated) {
		return fault.New(fault.Invalid, "Android maintenance hook was not added")
	}
	return nil
}
