package boot

import (
	"encoding/binary"
	"testing"
)

// v4 is a boot v4 image of KERNEL bytes and the archives of FILES (each a separate LZ4 overlay, later
// ones replacing earlier names), as an installation leaves it.
func v4(t *testing.T, kernel int, files ...[]OverlayFile) []byte {
	t.Helper()
	var ram []byte
	for _, f := range files {
		frame, err := UninstallOverlay(f)
		if err != nil {
			t.Fatal(err)
		}
		ram = append(ram, frame...)
	}
	header := make([]byte, 4096)
	copy(header, "ANDROID!")
	binary.LittleEndian.PutUint32(header[8:], uint32(kernel))
	binary.LittleEndian.PutUint32(header[12:], uint32(len(ram)))
	binary.LittleEndian.PutUint32(header[20:], 1584)
	binary.LittleEndian.PutUint32(header[40:], 4)
	image := append(header, make([]byte, (kernel+4095)&^4095)...)
	return append(image, ram...)
}

// Another installation's Linux boot is a script init without this project's root mode; Android's init is
// a program, this project's boots carry their root mode, and what is not a boot v4 has no files.
func TestForeignLinux(t *testing.T) {
	android := []OverlayFile{{"init", []byte("\x7fELF android init"), 0o100755}}
	script := []OverlayFile{{"init", []byte("#!/bin/sh\nis_openf50root() { :; }\n"), 0o100755}}
	ours := append([]OverlayFile{{"etc/mu300-desktop-root-mode", []byte("sd\n"), 0o100644}}, script...)
	for _, c := range []struct {
		name    string
		image   []byte
		foreign bool
	}{
		{"android", v4(t, 5000, android), false},
		{"third party over android", v4(t, 5000, android, script), true},
		{"this project's", v4(t, 5000, android, ours), false},
		{"android over a script", v4(t, 5000, script, android), false},
		{"no ramdisk", v4(t, 5000), false},
		{"not a boot", make([]byte, 8192), false},
	} {
		files, err := LinuxFiles(c.image)
		if err != nil {
			t.Fatalf("%s: %v", c.name, err)
		}
		if ForeignLinux(files) != c.foreign {
			t.Errorf("%s: foreign %v", c.name, !c.foreign)
		}
	}
	broken := v4(t, 5000, script)
	if _, err := LinuxFiles(broken[:len(broken)-10]); err == nil {
		t.Error("a ramdisk beyond the image was read")
	}
}

// dikeckaan/mu5358-linux keeps its init in init_boot (no kernel there), run by the busybox under /mu: another
// installation's, and known by name; Android's, this project's and other ports' are not it.
func TestMU5358Linux(t *testing.T) {
	for _, c := range []struct {
		name   string
		files  []OverlayFile
		mu5358 bool
	}{
		{"theirs", []OverlayFile{{"init", []byte("#!/mu/busybox sh\n# MU5358 (ZTE U30 Pro) Linux initramfs.\n"), 0o100755},
			{"mu/busybox", []byte("\x7fELF"), 0o100755}}, true},
		{"android", []OverlayFile{{"init", []byte("\x7fELF android init"), 0o100755}}, false},
		{"another port", []OverlayFile{{"init", []byte("#!/bin/sh\n"), 0o100755}}, false},
	} {
		files, err := LinuxFiles(v4(t, 0, c.files))
		if err != nil {
			t.Fatalf("%s: %v", c.name, err)
		}
		if MU5358Linux(files) != c.mu5358 || c.mu5358 && !ForeignLinux(files) {
			t.Errorf("%s: mu5358 %v, foreign %v", c.name, MU5358Linux(files), ForeignLinux(files))
		}
	}
}
