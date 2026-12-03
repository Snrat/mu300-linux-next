package boot

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"strings"
	"testing"
)

// routeDevice answers the reads and shell commands of NativeInspectRoute from in-memory partitions of slot b.
func routeDevice(t *testing.T, parts map[string][]byte) (Reader, func(string) (string, error), *[]string) {
	var log []string
	read := func(command string) ([]byte, error) {
		log = append(log, command)
		var name string
		var skip, count int
		if _, err := fmt.Sscanf(command, "dd if=/dev/block/by-name/%s bs=4096 skip=%d count=%d 2>/dev/null", &name, &skip, &count); err != nil {
			t.Fatalf("unexpected read %q: %v", command, err)
		}
		data := parts[strings.TrimSuffix(name, "_b")]
		return data[min(len(data), skip*4096):min(len(data), (skip+count)*4096)], nil
	}
	shell := func(command string) (string, error) {
		log = append(log, command)
		var name string
		if _, err := fmt.Sscanf(command, "blockdev --getsize64 /dev/block/by-name/%s", &name); err == nil {
			return fmt.Sprintf("%d\n", len(parts[strings.TrimSuffix(name, "_b")])), nil
		}
		var skip, count, length int
		if _, err := fmt.Sscanf(command, "dd if=/dev/block/by-name/%s bs=4096 skip=%d count=%d 2>/dev/null | head -c %d | sha256sum",
			&name, &skip, &count, &length); err != nil {
			t.Fatalf("unexpected command %q: %v", command, err)
		}
		data := parts[strings.TrimSuffix(name, "_b")][skip*4096:]
		sum := sha256.Sum256(data[:min(len(data), count*4096, length)])
		return hex.EncodeToString(sum[:]) + "  -\n", nil
	}
	return read, shell, &log
}

func TestNativeInspectRoute(t *testing.T) {
	canonical, err := GenericImage(template(t, "generic-template.img.gz"), genericPayload(t, load(t).Native[0].Payload), nil)
	if err != nil {
		t.Fatal(err)
	}
	templates := map[string][]byte{"boot": template(t, "native-boot.img.gz"),
		"vendor_boot": template(t, "native-vendor-boot.img.gz"), "init_boot": template(t, "native-init-boot.img.gz")}
	built := map[string][]byte{}
	for _, name := range NativeImages {
		if built[name], err = NativeImage(canonical, templates, name); err != nil {
			t.Fatal(err)
		}
	}
	read, shell, log := routeDevice(t, built)
	route, err := NativeInspectRoute(read, shell, "b")
	if err != nil {
		t.Fatal(err)
	}
	_, ram, _ := NativeBootParts(canonical)
	if route.Slot != "b" || route.RamdiskSHA256 != digest(ram) {
		t.Fatalf("%+v", route)
	}
	// the inspection reads headers, footers and the ramdisk table, and digests the ramdisks on the device
	if len(*log) != 3*3+1+2+1+1 || !strings.HasSuffix((*log)[len(*log)-1], "| sha256sum") {
		t.Fatalf("%d commands: %q", len(*log), *log)
	}
	for _, c := range []struct {
		name    string
		replace map[string][]byte
		want    string
	}{
		{"the stock vendor_boot", map[string][]byte{"vendor_boot": templates["vendor_boot"]}, "Native boot ramdisk copies differ"},
		{"the stock init_boot with a kernel", map[string][]byte{"init_boot": template(t, "native-init-boot-kernel.img.gz")},
			"Native init_boot still contains Android startup"},
		{"no footer", map[string][]byte{"init_boot": make([]byte, 1<<20)}, "Native boot footer is unavailable: init_boot"},
		{"an odd capacity", map[string][]byte{"boot": built["boot"][:len(built["boot"])-512]}, "Invalid native boot capacity"},
	} {
		parts := map[string][]byte{}
		for k, v := range built {
			parts[k] = v
		}
		for k, v := range c.replace {
			parts[k] = v
		}
		read, shell, _ := routeDevice(t, parts)
		if _, err := NativeInspectRoute(read, shell, "b"); err == nil || err.Error() != c.want {
			t.Errorf("%s: %v", c.name, err)
		}
	}
	if _, err := NativeInspectRoute(read, shell, "c"); err == nil || err.Error() != "Native Linux slot is unknown" {
		t.Fatal(err)
	}
}
