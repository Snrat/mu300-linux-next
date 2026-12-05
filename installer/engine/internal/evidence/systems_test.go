package evidence

import (
	"crypto/sha256"
	"encoding/hex"
	"reflect"
	"strings"
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// systemsFS is testdata/systems.img.gz (make-systems.sh) as the evidence reader sees it.
func systemsFS(t *testing.T) *Ext4 {
	t.Helper()
	data := image(t, "systems.img.gz")
	fs, err := NewExt4(func(offset, length int64) ([]byte, error) { return data[offset : offset+length], nil },
		int64(len(data)), false)
	if err != nil {
		t.Fatal(err)
	}
	return fs
}

func sum(text string) string { s := sha256.Sum256([]byte(text)); return hex.EncodeToString(s[:]) }

// The root's systems (INSTALLER-MIGRATION 7.6): the root itself and each directory with an os-release (its
// symlinks followed inside the directory, short and long ones) or else an openwrt_release; a symlink out of
// its directory finds nothing, and a directory without etc is no system.
func TestSystems(t *testing.T) {
	fs := systemsFS(t)
	systems, err := fs.Systems()
	if err != nil {
		t.Fatal(err)
	}
	long := "usr/lib/a-directory-name-long-enough-to-need-a-block-of-its-own/os-release"
	want := []txn.SystemProof{
		{Directory: "/", Name: "Ubuntu", ID: "ubuntu", Version: "20.04", File: "etc/os-release",
			SHA256: sum("NAME=\"Ubuntu\"\nVERSION_ID=\"20.04\"\nID=ubuntu\n")},
		{Directory: "/long", Name: "Long", ID: "long", Version: "1", File: long, SHA256: sum("NAME='Long'\nID=long\nVERSION_ID=1\n")},
		{Directory: "/openwrt", Name: "OpenWrt", ID: "openwrt", Version: "25.12.6", File: "usr/lib/os-release",
			SHA256: sum("NAME=\"OpenWrt\"\nID=\"openwrt\"\nVERSION_ID=\"25.12.6\"\n")},
		{Directory: "/plain", Name: "OpenWrt", ID: "openwrt", Version: "19.07.10", File: "etc/openwrt_release",
			SHA256: sum("DISTRIB_ID='OpenWrt'\nDISTRIB_RELEASE='19.07.10'\n")},
		{Directory: "/ubuntu", Name: "Ubuntu", ID: "ubuntu", Version: "24.04", File: "usr/lib/os-release",
			SHA256: sum("# Ubuntu\nPRETTY_NAME=\"Ubuntu 24.04.1 LTS\"\nNAME=\"Ubuntu\"\nVERSION_ID=\"24.04\"\nID=ubuntu\n")},
	}
	if !reflect.DeepEqual(systems, want) {
		t.Errorf("systems\n%+v\nwant\n%+v", systems, want)
	}
	proof := txn.InstallationProof{Systems: systems}
	if others := proof.Others(); len(others) != 3 || others[0].Directory != "/" || others[1].Directory != "/long" ||
		others[2].Directory != "/ubuntu" {
		t.Errorf("others %+v", others)
	}
}

// A lookup inside a system: ".." stops at the system's directory, an absolute target starts there again,
// a missing component is no error, and a symlink loop is.
func TestWithin(t *testing.T) {
	fs := systemsFS(t)
	for _, c := range []struct {
		base         []string
		path, found  string
		missing, bad bool
	}{
		{[]string{"openwrt"}, "etc/os-release", "usr/lib/os-release", false, false},
		{[]string{"openwrt"}, "../../openwrt/usr/lib/os-release", "openwrt/usr/lib/os-release", true, false},
		{[]string{"ubuntu"}, "etc/os-release", "usr/lib/os-release", false, false},
		{[]string{"escape"}, "etc/os-release", "", true, false},
		{[]string{"boot"}, "kernel/os-release", "", true, false},
		{[]string{"boot"}, "loop", "", false, true},
		{[]string{"absent"}, "etc/os-release", "", true, false},
		{nil, "openwrt/etc/os-release", "openwrt/usr/lib/os-release", false, false},
	} {
		node, path, err := fs.within(c.base, c.path)
		switch {
		case c.bad:
			if err == nil || !strings.Contains(err.Error(), "symlinks") {
				t.Errorf("%v %s: %v", c.base, c.path, err)
			}
		case err != nil:
			t.Errorf("%v %s: %v", c.base, c.path, err)
		case c.missing != (node == nil) || !c.missing && path != c.found:
			t.Errorf("%v %s: found %q (inode %v)", c.base, c.path, path, node != nil)
		}
	}
	// a system's directory must be a directory
	if _, _, err := fs.within([]string{"boot", "kernel"}, "etc/os-release"); err == nil {
		t.Error("a file as a system's directory")
	}
}

// The KEY=value lines of a release file, quotes removed only when they match.
func TestAssignments(t *testing.T) {
	got := assignments([]byte("# c\nNAME=\"Ubuntu\"\nID=ubuntu\nVERSION_ID='24.04'\nBAD=\"x'\n=v\nnot a line\n  PAD = x\n"))
	want := map[string]string{"NAME": "Ubuntu", "ID": "ubuntu", "VERSION_ID": "24.04", "BAD": "\"x'", "PAD ": " x"}
	if !reflect.DeepEqual(got, want) {
		t.Errorf("%v", got)
	}
}

// A third-party container's label must be its own: not empty, not this project's or upstream's, and not
// one that only begins like them (INSTALLER-MIGRATION 7.6).
func TestThirdPartyLabel(t *testing.T) {
	for label, ok := range map[string]bool{"openf50root": true, "linux": true, "OpenWrt-root": true, "": false,
		"mu300root": false, "mu300sd": false, "e5root": false, "mu300root2": false, "mu300sd-old": false,
		"e5rootfs": false, "mu300": true} {
		if err := ThirdPartyLabel(label); (err == nil) != ok {
			t.Errorf("%q: %v", label, err)
		}
	}
}

// This release removes raw regions and third-party containers only on 512-byte logical blocks, and a
// third party's container only with a label of its own (INSTALLER-MIGRATION 7.5–7.6).
func TestCheckContainer(t *testing.T) {
	region := func(label string) Candidate { return Candidate{Root: Root{Layout: Layout}, Label: label} }
	part := func(label string) Candidate { return Candidate{Root: Root{N: 77, Name: "linux"}, Label: label} }
	for _, c := range []struct {
		name   string
		sector int64
		f      Candidate
		ok     bool
	}{
		{"upstream region", 512, region("mu300root"), true},
		{"third-party region", 512, region("openf50root"), true},
		{"third-party partition", 512, part("openf50root"), true},
		{"mu300root in another partition", 512, part("mu300root"), false},
		{"prefix", 512, region("mu300root2"), false},
		{"no label", 512, region(""), false},
		{"upstream region on 4K", 4096, region("mu300root"), false},
		{"third-party partition on 4K", 4096, part("openf50root"), false},
	} {
		err := CheckContainer(c.sector, c.f)
		if (err == nil) != c.ok {
			t.Errorf("%s: %v", c.name, err)
		}
		if err != nil && !strings.Contains(err.Error(), "its own tool") {
			t.Errorf("%s: no guidance: %v", c.name, err)
		}
	}
}
