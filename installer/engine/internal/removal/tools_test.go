package removal

import (
	"encoding/binary"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
)

func elf(tag string) []byte {
	header := make([]byte, 64)
	copy(header, "\x7fELF\x02\x01\x01")
	binary.LittleEndian.PutUint16(header[16:], 2)
	binary.LittleEndian.PutUint16(header[18:], 183)
	return append(header, tag...)
}

// repairPackage writes desktop/files/boot/repair with FILES and a manifest of their SHA-256 (in order).
func repairPackage(t *testing.T, files [][2]string) string {
	t.Helper()
	root := t.TempDir()
	folder := filepath.Join(root, "desktop", "files", "boot", "repair")
	var rows []string
	for _, f := range files {
		path := filepath.Join(folder, filepath.FromSlash(f[0]))
		os.MkdirAll(filepath.Dir(path), 0o755)
		data := elf(f[1])
		os.WriteFile(path, data, 0o644)
		name, _ := json.Marshal(f[0])
		rows = append(rows, string(name)+": \""+digest(data)+"\"")
	}
	os.WriteFile(filepath.Join(folder, "manifest.json"), []byte(`{"sha256": {`+strings.Join(rows, ", ")+`}}`), 0o644)
	return root
}

var f2fsSet = [][2]string{{"sbin/resize.f2fs", "resize.f2fs 1.16.0"}, {"sbin/fsck.f2fs", "fsck"},
	{"lib/ld-musl-aarch64.so.1", "musl"}, {"lib/libf2fs.so.10", "f2fs"}, {"usr/lib/libuuid.so.1", "uuid"},
	{"lib/libgcc_s.so.1", "gcc"}}

// TestGrowthTools checks growth_tools for the MU300 family: the manifest's order with lib/libc.so last,
// a damaged package as PackageFileError, a package that cannot grow the filesystem as ValueError.
func TestGrowthTools(t *testing.T) {
	files, err := GrowthTools(repairPackage(t, f2fsSet), "f2fs")
	if err != nil {
		t.Fatal(err)
	}
	var names []string
	for _, f := range files {
		names = append(names, f.Name)
	}
	want := "openwrt-uninstall/tools/sbin/resize.f2fs openwrt-uninstall/tools/sbin/fsck.f2fs " +
		"openwrt-uninstall/tools/lib/ld-musl-aarch64.so.1 openwrt-uninstall/tools/lib/libf2fs.so.10 " +
		"openwrt-uninstall/tools/usr/lib/libuuid.so.1 openwrt-uninstall/tools/lib/libgcc_s.so.1 openwrt-uninstall/tools/lib/libc.so"
	if strings.Join(names, " ") != want || string(files[6].Data) != string(files[2].Data) {
		t.Errorf("tools: %v", names)
	}
	refused := func(what string, kind fault.Kind, message string, root, filesystem string) {
		t.Helper()
		_, err := GrowthTools(root, filesystem)
		if fault.Of(err) != kind || err == nil || !strings.HasPrefix(err.Error(), message) {
			t.Errorf("%s: %s %v", what, fault.Of(err), err)
		}
	}
	refused("ext4 tools missing", fault.Invalid, "Package lacks compatible filesystem tools", repairPackage(t, f2fsSet), "ext4")
	old := append([][2]string{{"sbin/resize.f2fs", "resize.f2fs 1.15.0"}}, f2fsSet[1:]...)
	refused("old resizer", fault.Invalid, "F2FS growth tool compatibility is unconfirmed", repairPackage(t, old), "f2fs")
	refused("library missing", fault.Invalid, "Filesystem maintenance libraries are incomplete", repairPackage(t, f2fsSet[:5]), "f2fs")
	changed := repairPackage(t, f2fsSet)
	os.WriteFile(filepath.Join(changed, "desktop/files/boot/repair/sbin/fsck.f2fs"), elf("other"), 0o644)
	refused("changed tool", fault.PackageFile, "Maintenance checksum differs / 维护工具校验不符: sbin/fsck.f2fs", changed, "f2fs")
	missing := repairPackage(t, f2fsSet)
	os.Remove(filepath.Join(missing, "desktop/files/boot/repair/lib/libgcc_s.so.1"))
	refused("missing tool", fault.PackageFile, "Missing maintenance tool / 维护工具缺失: lib/libgcc_s.so.1", missing, "f2fs")
	refused("no manifest", fault.PackageFile, "Maintenance tool list is missing or invalid", t.TempDir(), "f2fs")
}
