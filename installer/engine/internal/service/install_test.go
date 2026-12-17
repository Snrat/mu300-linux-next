package service

import (
	"encoding/binary"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/boot"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// ramdiskImage is a boot v4 of SIZE bytes without a kernel whose ramdisk is an LZ4 archive with INIT: an
// init_boot as dikeckaan/mu5358-linux's installer writes it (bootimg_put: the stock header page, another ramdisk).
func ramdiskImage(size int, init string) []byte {
	ram := boot.Overlay([]boot.OverlayFile{{Name: "init", Data: []byte(init), Mode: 0o100755}})
	image := make([]byte, size)
	copy(image, "ANDROID!")
	binary.LittleEndian.PutUint32(image[12:], uint32(len(ram)))
	binary.LittleEndian.PutUint32(image[20:], 1584)
	binary.LittleEndian.PutUint32(image[40:], 4)
	copy(image[4096:], ram)
	return image
}

// A new installation stops when the backup of the slot it would replace shows another Linux system's init: in
// boot, or on U30 Pro / F50 Pro in init_boot, where dikeckaan/mu5358-linux is named with its own way out. The
// stock init_boot, this project's, an unreadable one and what the other image holds never stop it.
func TestForeignBoot(t *testing.T) {
	const mu5358 = "#!/mu/busybox sh\n# MU5358 (ZTE U30 Pro) Linux initramfs.\n"
	payload, err := boot.GenericPayload([]byte("kernel"), boot.Overlay([]boot.OverlayFile{{Name: "init", Data: []byte("#!/bin/sh\n"), Mode: 0o100755}}))
	if err != nil {
		t.Fatal(err)
	}
	canonical, err := boot.GenericImage(codecTemplate(t, "generic-template.img.gz"), payload, nil)
	if err != nil {
		t.Fatal(err)
	}
	stock := codecTemplate(t, "native-init-boot.img.gz")
	images, err := NativeImages(canonical, map[string][]byte{"boot": codecTemplate(t, "native-boot.img.gz"),
		"vendor_boot": codecTemplate(t, "native-vendor-boot.img.gz"), "init_boot": stock})
	if err != nil {
		t.Fatal(err)
	}
	ours := images[2]
	if ours.Name != "init_boot" {
		t.Fatalf("%s is not this project's init_boot", ours.Name)
	}
	android := ramdiskImage(64<<10, "\x7fELF android init")
	for _, c := range []struct {
		name, profile, slot string
		backup              map[string][]byte
		want                string // what the refusal says, "" when the installation goes on
		logged              bool
	}{
		{"mu5358 on U30 Pro", "u30pro", "_a", map[string][]byte{"boot_b": android, "init_boot_b": ramdiskImage(64<<10, mu5358)}, "dikeckaan/mu5358-linux", false},
		{"mu5358 on F50 Pro", "f50pro", "_a", map[string][]byte{"boot_b": android, "init_boot_b": ramdiskImage(64<<10, mu5358)}, "dikeckaan/mu5358-linux", false},
		{"Android in slot b", "u30pro", "_b", map[string][]byte{"init_boot_b": stock, "init_boot_a": ramdiskImage(64<<10, mu5358)}, "dikeckaan/mu5358-linux", false},
		{"another port on U30 Pro", "u30pro", "_a", map[string][]byte{"init_boot_b": ramdiskImage(64<<10, "#!/bin/sh\n")}, "restore stock firmware", false},
		{"stock", "u30pro", "_a", map[string][]byte{"init_boot_b": stock}, "", false},
		{"this project's", "f50pro", "_a", map[string][]byte{"init_boot_b": ours.Data}, "", false},
		{"Android's own slot is not asked", "u30pro", "_a", map[string][]byte{"init_boot_b": stock, "init_boot_a": ramdiskImage(64<<10, mu5358)}, "", false},
		{"nothing in the slot", "u30pro", "_a", map[string][]byte{"init_boot_b": make([]byte, 64<<10)}, "", false},
		{"a ramdisk that cannot be read", "u30pro", "_a", map[string][]byte{"init_boot_b": ramdiskImage(64<<10, mu5358)[:4100]}, "", true},
		{"an MU300 model asks boot", "mu300-family", "_a", map[string][]byte{"boot_b": ramdiskImage(64<<10, "#!/bin/sh\n")}, "Remove it first with Uninstall", false},
		{"an MU300 model with Android's", "mu300-family", "_a", map[string][]byte{"boot_b": android}, "", false},
	} {
		store, err := txn.Open(t.TempDir())
		if err != nil {
			t.Fatal(err)
		}
		ctx := &txn.Context{Store: store, Record: &txn.Record{ID: strings.Repeat("ab", 16), Package: txn.Package{Profile: c.profile}}}
		folder := filepath.Join(ctx.Directory(), "backup")
		if err := os.MkdirAll(folder, 0o700); err != nil {
			t.Fatal(err)
		}
		for name, data := range c.backup {
			if err := os.WriteFile(filepath.Join(folder, name+".bin"), data, 0o600); err != nil {
				t.Fatal(err)
			}
		}
		err = foreignBoot(ctx, c.slot)
		if c.want == "" && err != nil || c.want != "" && (fault.Of(err) != fault.Invalid || !strings.Contains(err.Error(), c.want)) {
			t.Errorf("%s: %v", c.name, err)
		}
		if c.want != "" && c.profile != "mu300-family" && strings.Contains(err.Error(), "with Uninstall") {
			t.Errorf("%s: offers a removal Fusion refuses on this model: %v", c.name, err)
		}
		log, _ := os.ReadFile(filepath.Join(ctx.Directory(), "debug.ndjson"))
		if strings.Contains(string(log), "init_boot was not inspected") != c.logged {
			t.Errorf("%s: log %s", c.name, log)
		}
	}
	// an image the dry run should have backed up is missing: an error, never a pass
	store, err := txn.Open(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	ctx := &txn.Context{Store: store, Record: &txn.Record{ID: strings.Repeat("ab", 16), Package: txn.Package{Profile: "u30pro"}}}
	if err := foreignBoot(ctx, "_a"); err == nil {
		t.Error("a missing init_boot backup passed")
	}
}
