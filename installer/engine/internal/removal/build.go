// Package removal ports the host side of removing an internal OpenWrt installation
// (backend/uninstall.py, uninstall_boot.py, uninstall_growth.py): the device-based removal plan, and the
// one-shot maintenance boot whose worker carries it out offline.
package removal

import (
	"bytes"
	_ "embed"
	"encoding/binary"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/boot"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
)

// Worker is backend/uninstall_worker.py's WORKER, the growth functions included: the BusyBox script the
// maintenance boot runs instead of the system. The installer owns it, as the Python backend does;
// generate.py --check keeps this copy identical to the Python text.
//
//go:embed worker.sh
var Worker string

// File is one file the maintenance boot adds, in order.
type File struct {
	Name string
	Data []byte
}

// Build is uninstall_boot.build: the verified 64 MiB boot v4 BASE (the package's Linux boot, bound to
// this device) whose init runs the removal worker instead of mounting a root, FILES added to its ramdisk
// and openwrt.uninstall=1 appended to its command line. Android's slot ANDROIDSLOT is required for a U30
// Pro / F50 Pro package's native init.
func Build(base []byte, files []File, androidSlot string) ([]byte, error) {
	limit := 48 << 20
	if len(base) != 64<<20 || !bytes.HasPrefix(base, []byte("ANDROID!")) || binary.LittleEndian.Uint32(base[40:]) != 4 ||
		!bytes.Equal(base[len(base)-64:len(base)-60], []byte("AVBf")) {
		return nil, fault.New(fault.Invalid, "A verified 64 MiB boot v4 image is required for uninstall")
	}
	kernel, size := int(binary.LittleEndian.Uint32(base[8:])), int(binary.LittleEndian.Uint32(base[12:]))
	start := 4096 + (kernel+4095)&^4095
	original := binary.BigEndian.Uint64(base[len(base)-52:])
	avb, avbSize := binary.BigEndian.Uint64(base[len(base)-44:]), binary.BigEndian.Uint64(base[len(base)-36:])
	if kernel == 0 || size == 0 || uint64(start+size) > avb || avbSize > uint64(limit) || avb > uint64(limit)-avbSize ||
		original != avb {
		return nil, fault.New(fault.Invalid, "Invalid boot payload bounds")
	}
	var init []byte
	found := false
	err := boot.RamdiskEntries(base[start:start+size], func(e boot.Entry) error {
		if e.Name == "init" {
			if e.Mode&0o170000 != 0o100000 {
				return fault.New(fault.Invalid, "Uninstall requires a regular init script")
			}
			init, found = e.Data, true
		}
		return nil
	})
	if err != nil {
		return nil, err
	}
	text := strings.ReplaceAll(string(init), "\r\n", "\n")
	if !found || !strings.HasPrefix(text, "#!") {
		return nil, fault.New(fault.Invalid, "Cannot find the packaged init script")
	}
	// the model's own drivers and setup run; root mounting, pending installation and update code never do
	native := strings.Contains(text, "# U30PRO-MU300 storage bootstrap")
	anchor := "\nROOT_OFFSET="
	if native {
		anchor = "\nlog 'stage=storage-ready'\n"
	}
	if strings.Count(text, anchor) != 1 {
		return nil, fault.New(fault.Invalid, "Unsupported offline uninstall hook / 此安装包不支持离线卸载，请使用新版安装包")
	}
	if native {
		if androidSlot != "a" && androidSlot != "b" {
			return nil, fault.New(fault.Invalid, "Native uninstall requires the verified Android slot")
		}
		// the maintenance boot waits for userdata and misc, never for or on the root it removes
		files = withFile(files, "etc/mu300-android-slot", []byte(androidSlot+"\n"))
		files = withFile(files, "etc/mu300-desktop-root-mode", []byte("prepare\n"))
	} else {
		begin := strings.Index(text, "persist() {")
		end := -1
		if begin >= 0 {
			if at := strings.Index(text[begin:], "\n}\n"); at >= 0 {
				end = begin + at
			}
		}
		if begin < 0 || end < 0 {
			return nil, fault.New(fault.Invalid, "Cannot disable boot log writes during uninstall")
		}
		text = text[:begin] + "persist() { :; }" + text[end+2:]
	}
	hook := "\ntouch /run/stay\nsetup_usb_gadget\nexec /bin/busybox sh /openwrt-uninstall/worker.sh\n"
	text = text[:strings.Index(text, anchor)] + hook
	all := []boot.OverlayFile{{Name: "init", Data: []byte(text)}}
	for _, f := range files {
		if f.Name != "init" && f.Name != "openwrt-uninstall/worker.sh" {
			all = append(all, boot.OverlayFile{Name: f.Name, Data: f.Data})
		}
	}
	all = append(all, boot.OverlayFile{Name: "openwrt-uninstall/worker.sh", Data: []byte(Worker)})
	overlay, err := boot.UninstallOverlay(all)
	if err != nil {
		return nil, err
	}
	ram := append(append([]byte(nil), base[start:start+size]...), overlay...)
	header := append([]byte(nil), base[:4096]...)
	binary.LittleEndian.PutUint32(header[12:], uint32(len(ram)))
	command := base[44:1580]
	if at := bytes.IndexByte(command, 0); at >= 0 {
		command = command[:at]
	}
	command = append(append([]byte(nil), command...), " openwrt.uninstall=1"...)
	if len(command) >= 1536 {
		return nil, fault.New(fault.Invalid, "Boot command line has no room for the uninstall guard")
	}
	copy(header[44:1580], append(command, make([]byte, 1536-len(command))...))
	body := append(append(header, base[4096:start]...), ram...)
	body = append(body, make([]byte, (4096-len(body)%4096)%4096)...)
	newAVB := len(body)
	body = append(body, base[avb:avb+avbSize]...)
	if len(body) > limit {
		return nil, fault.New(fault.Invalid, "Uninstall request would overlap boot diagnostics; nothing written")
	}
	footer := append([]byte(nil), base[len(base)-64:]...)
	binary.BigEndian.PutUint64(footer[12:], uint64(newAVB))
	binary.BigEndian.PutUint64(footer[20:], uint64(newAVB))
	binary.BigEndian.PutUint64(footer[28:], avbSize)
	image := append(body, make([]byte, len(base)-64-len(body))...)
	return append(image, footer...), nil
}

// withFile is dict(files, name=data): an existing file is replaced in place, a new one appended.
func withFile(files []File, name string, data []byte) []File {
	out := append([]File(nil), files...)
	for i := range out {
		if out[i].Name == name {
			out[i].Data = data
			return out
		}
	}
	return append(out, File{name, data})
}
