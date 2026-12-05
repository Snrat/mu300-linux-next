package extension

import (
	"archive/tar"
	"compress/gzip"
	"io"
	"os"
	"regexp"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/sh"
)

// Target is what an extension package must match: the OpenWrt payload's release, apk architecture and
// platform.
type Target struct {
	OpenWrt  string
	Arch     string
	Platform string
}

var releasePattern = regexp.MustCompile(`(?m)^DISTRIB_RELEASE='([^']*)'`)

// PayloadTarget is desktop/installer.py's payload_target over the OpenWrt payload archive at PATH (a gzip
// tar), read as mu300-ext reads them on the device: etc/openwrt_release, etc/apk/arch and
// etc/mu300/platform (u30pro: ums9632; none: an MU300 image, ums9620).
func PayloadTarget(path string) (Target, error) {
	f, err := os.Open(path)
	if err != nil {
		return Target{}, err
	}
	defer f.Close()
	z, err := gzip.NewReader(f)
	if err != nil {
		return Target{}, err
	}
	found := map[string]string{}
	r := tar.NewReader(z)
	for {
		h, err := r.Next()
		if err == io.EOF {
			break
		}
		if err != nil {
			return Target{}, err
		}
		name := strings.TrimPrefix(h.Name, "./")
		regular := h.Typeflag == tar.TypeReg || h.Typeflag == tar.TypeRegA || h.Typeflag == tar.TypeCont ||
			h.Typeflag == tar.TypeGNUSparse
		if (name == "etc/openwrt_release" || name == "etc/apk/arch" || name == "etc/mu300/platform") && regular && h.Size < 65536 {
			data, err := io.ReadAll(r)
			if err != nil {
				return Target{}, err
			}
			found[name] = adb.Decode(data)
		}
	}
	release := releasePattern.FindStringSubmatch(found["etc/openwrt_release"])
	arch := ""
	if lines := sh.Lines(found["etc/apk/arch"]); len(lines) > 0 {
		arch = strings.TrimSpace(lines[0])
	}
	if release == nil || release[1] == "" || arch == "" {
		return Target{}, fault.New(fault.Invalid, "The OpenWrt payload has no version or package architecture / OpenWrt 载荷缺少版本或软件包架构")
	}
	platform := "ums9620"
	if marker, present := found["etc/mu300/platform"]; present {
		if strings.TrimSpace(marker) != "u30pro" {
			return Target{}, fault.New(fault.Invalid, "Unknown platform marker in the OpenWrt payload / OpenWrt 载荷的平台标记无法识别: %s", strings.TrimSpace(marker))
		}
		platform = "ums9632"
	}
	return Target{OpenWrt: release[1], Arch: arch, Platform: platform}, nil
}
