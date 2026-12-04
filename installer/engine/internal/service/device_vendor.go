// Package mu300 is the MU300 family's installation on the device: a port of the parts of
// desktop/installer.py, installer/backend/device_payload.py and desktop/boot_image.py the backend runs,
// with the device-side scripts of the package unchanged. Every command it sends to the device is the
// Python installer's, byte for byte (the conformance traces compare them).
package service

import (
	"archive/tar"
	"bytes"
	"errors"
	"io"
	"path"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/boot"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
)

// posixName is PurePosixPath(name).as_posix() and whether the path is absolute or has a ".." part.
func posixName(name string) (string, bool) {
	absolute := strings.HasPrefix(name, "/")
	var parts []string
	unsafe := absolute
	for _, part := range strings.Split(name, "/") {
		switch part {
		case "", ".":
			continue
		case "..":
			unsafe = true
		}
		parts = append(parts, part)
	}
	joined := strings.Join(parts, "/")
	if absolute {
		joined = "/" + joined
	}
	if joined == "" {
		joined = "."
	}
	return joined, unsafe
}

type ramdisk struct {
	files []boot.OverlayFile
	index map[string]int
}

func (r *ramdisk) set(f boot.OverlayFile) {
	if i, ok := r.index[f.Name]; ok {
		r.files[i] = f
		return
	}
	r.index[f.Name] = len(r.files)
	r.files = append(r.files, f)
}

const vendorPrefix = "opt/mu300/android/"

// CheckedArchive is device_payload.checked_archive: the directories and files of the Android runtime the
// device's own vendor script staged (a tar of the rootfs tree), under android/ of the boot ramdisk. Only
// plain paths, regular files, directories, the linker64 link and hardlinks inside the tree are allowed,
// and the runtime must be complete.
func CheckedArchive(data []byte) ([]string, []boot.OverlayFile, error) {
	reader := tar.NewReader(bytes.NewReader(data))
	r := &ramdisk{index: map[string]int{}}
	var directories []string
	seen := map[string]bool{}
	contents := map[string][]byte{} // regular files by normalised name, for hardlinks
	for {
		header, err := reader.Next()
		if errors.Is(err, io.EOF) {
			break
		}
		if err != nil {
			return nil, nil, fault.New(fault.BadArchive, "%s", "invalid vendor archive: "+err.Error())
		}
		raw := header.Name
		kind := header.Typeflag
		if kind == tar.TypeRegA {
			kind = tar.TypeReg
			if strings.HasSuffix(raw, "/") {
				kind = tar.TypeDir
			}
		}
		isDir, isFile := kind == tar.TypeDir, kind == tar.TypeReg || kind == tar.TypeCont || kind == tar.TypeGNUSparse
		isSym, isLink := kind == tar.TypeSymlink, kind == tar.TypeLink
		if isDir {
			raw = strings.TrimRight(raw, "/")
		}
		name, unsafe := posixName(strings.TrimPrefix(raw, "./"))
		if unsafe || seen[name] || !(isDir || isFile || isSym || isLink) {
			return nil, nil, fault.New(fault.Invalid, "%s", "Invalid Android vendor archive entry: "+name)
		}
		seen[name] = true
		var body []byte
		if isFile {
			if body, err = io.ReadAll(reader); err != nil {
				return nil, nil, fault.New(fault.BadArchive, "%s", "invalid vendor archive: "+err.Error())
			}
			contents[path.Clean(raw)] = body
		}
		relative, ok := strings.CutPrefix(name, vendorPrefix)
		if !ok {
			continue
		}
		if relative == "dev-properties" || strings.HasPrefix(relative, "dev-properties/") {
			relative = "dev/__properties__" + relative[len("dev-properties"):]
		}
		target := "android/" + relative
		switch {
		case isDir:
			directories = append(directories, target)
		case isSym:
			if relative != "system/bin/linker64" || header.Linkname != "/apex/com.android.runtime/bin/linker64" {
				return nil, nil, fault.New(fault.Invalid, "%s", "Unexpected link in Android boot runtime: "+relative)
			}
			r.set(boot.OverlayFile{Name: target, Data: []byte(header.Linkname), Mode: boot.ModeSymlink | 0o777})
		default:
			if isLink {
				link, unsafe := posixName(strings.TrimPrefix(header.Linkname, "./"))
				if unsafe || !strings.HasPrefix(link, vendorPrefix) {
					return nil, nil, fault.New(fault.Invalid, "Invalid Android vendor hardlink")
				}
				linked, found := contents[path.Clean(header.Linkname)]
				if !found {
					return nil, nil, fault.New(fault.Missing, "%s", "linkname "+header.Linkname+" not found")
				}
				body = linked
			}
			r.set(boot.OverlayFile{Name: target, Data: body, Mode: boot.ModeFile | int(header.Mode&0o777)})
		}
	}
	for _, name := range []string{"vendor/bin/modem_control", "apex/com.android.runtime/bin/linker64", "linkerconfig/ld.config.txt"} {
		if _, ok := r.index["android/"+name]; !ok {
			return nil, nil, fault.New(fault.Invalid, "%s", "Android boot runtime is incomplete: "+name)
		}
	}
	snapshot := false
	for _, f := range r.files {
		snapshot = snapshot || strings.HasPrefix(f.Name, "android/dev/__properties__/")
	}
	if !snapshot {
		return nil, nil, fault.New(fault.Invalid, "Android property snapshot is missing")
	}
	return directories, r.files, nil
}
