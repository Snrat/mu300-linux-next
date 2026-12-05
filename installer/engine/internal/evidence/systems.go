package evidence

import (
	"bytes"
	"sort"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// maxLinks is how many symlinks one lookup follows.
const maxLinks = 8

func kind(inode []byte) uint32 { return le16(inode, 0) & 0o170000 }

// within looks up PATH below the directory BASE (its components from the root, real directories),
// following symlinks only inside BASE: an absolute target starts again at BASE, and ".." stops there, as
// the system in BASE sees its own root. It returns the inode and its path below BASE, or a nil inode when
// a component is missing or is not a directory.
func (e *Ext4) within(base []string, path string) ([]byte, string, error) {
	root, err := e.inode(2)
	if err != nil {
		return nil, "", err
	}
	stack := [][]byte{root}
	for _, name := range base {
		found, err := e.children(stack[len(stack)-1])
		if err != nil {
			return nil, "", err
		}
		number, ok := found[name]
		if !ok {
			return nil, "", nil
		}
		node, err := e.inode(number)
		if err != nil {
			return nil, "", err
		}
		if kind(node) != typeDirectory {
			return nil, "", fault.New(fault.Invalid, "System directory is not a directory: /%s", strings.Join(base, "/"))
		}
		stack = append(stack, node)
	}
	floor := len(stack)
	var names []string
	pending := strings.Split(path, "/")
	links := 0
	for len(pending) > 0 {
		name := pending[0]
		pending = pending[1:]
		switch name {
		case "", ".":
			continue
		case "..":
			if len(stack) > floor {
				stack, names = stack[:len(stack)-1], names[:len(names)-1]
			}
			continue
		}
		dir := stack[len(stack)-1]
		if kind(dir) != typeDirectory {
			return nil, "", nil
		}
		found, err := e.children(dir)
		if err != nil {
			return nil, "", err
		}
		number, ok := found[name]
		if !ok {
			return nil, "", nil
		}
		node, err := e.inode(number)
		if err != nil {
			return nil, "", err
		}
		if kind(node) == typeSymlink {
			if links++; links > maxLinks {
				return nil, "", fault.New(fault.Invalid, "Too many symlinks in a system's identity path")
			}
			target, err := e.contents(node, typeSymlink, 4096)
			if err != nil {
				return nil, "", err
			}
			if bytes.IndexByte(target, 0) >= 0 {
				return nil, "", fault.New(fault.Invalid, "Invalid symlink in a system's identity path")
			}
			if target[0] == '/' {
				stack, names = stack[:floor], nil
			}
			pending = append(strings.Split(string(target), "/"), pending...)
			continue
		}
		stack, names = append(stack, node), append(names, name)
	}
	return stack[len(stack)-1], strings.Join(names, "/"), nil
}

// assignments are the KEY=value lines of an os-release or openwrt_release file, a value's matching outer
// quotes removed.
func assignments(data []byte) map[string]string {
	values := map[string]string{}
	for _, line := range strings.Split(string(data), "\n") {
		key, value, ok := strings.Cut(strings.TrimSpace(line), "=")
		if !ok || key == "" || strings.HasPrefix(key, "#") {
			continue
		}
		if n := len(value); n >= 2 && (value[0] == '"' || value[0] == '\'') && value[n-1] == value[0] {
			value = value[1 : n-1]
		}
		values[key] = value
	}
	return values
}

// Systems lists the systems the root holds (INSTALLER-MIGRATION 7.6): the root itself and each directory
// in it but lost+found that has an etc/os-release or, without one, an etc/openwrt_release. OpenWrt is
// the ID openwrt, or the DISTRIB_ID OpenWrt.
func (e *Ext4) Systems() ([]txn.SystemProof, error) {
	root, err := e.inode(2)
	if err != nil {
		return nil, err
	}
	found, err := e.children(root)
	if err != nil {
		return nil, err
	}
	var names []string
	for name := range found {
		if name != "." && name != ".." && name != "lost+found" {
			names = append(names, name)
		}
	}
	sort.Strings(names)
	bases := [][]string{nil}
	for _, name := range names {
		node, err := e.inode(found[name])
		if err != nil {
			return nil, err
		}
		if kind(node) == typeDirectory {
			bases = append(bases, []string{name})
		}
	}
	var systems []txn.SystemProof
	for _, base := range bases {
		release := true
		node, path, err := e.within(base, "etc/os-release")
		if err == nil && node == nil {
			release = false
			node, path, err = e.within(base, "etc/openwrt_release")
		}
		if err != nil {
			return nil, err
		}
		if node == nil {
			continue
		}
		data, err := e.contents(node, typeRegular, 64<<10)
		if err != nil {
			return nil, err
		}
		values := assignments(data)
		system := txn.SystemProof{Directory: "/" + strings.Join(base, "/"), File: path, SHA256: digest(data)}
		if release {
			system.Name, system.ID, system.Version = values["NAME"], values["ID"], values["VERSION_ID"]
		} else {
			system.Name, system.Version = values["DISTRIB_ID"], values["DISTRIB_RELEASE"]
			if system.Name == "OpenWrt" {
				system.ID = "openwrt"
			}
		}
		systems = append(systems, system)
	}
	return systems, nil
}

// MarkerDirs are the root's hidden folders (.mu300, .openf50 or another installation's), sorted: a
// third-party proof records them, never requires them.
func (e *Ext4) MarkerDirs() ([]string, error) {
	root, err := e.inode(2)
	if err != nil {
		return nil, err
	}
	found, err := e.children(root)
	if err != nil {
		return nil, err
	}
	var names []string
	for name, number := range found {
		if !strings.HasPrefix(name, ".") || name == "." || name == ".." {
			continue
		}
		node, err := e.inode(number)
		if err != nil {
			return nil, err
		}
		if kind(node) == typeDirectory {
			names = append(names, name)
		}
	}
	sort.Strings(names)
	return names, nil
}
