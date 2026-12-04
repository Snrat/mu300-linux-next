package service

import (
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/extension"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/mu300"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/sig"
)

// UnsignedExtensionFlag is the command line's option that allows unsigned extension packages; a refusal
// names it, as R2's desktop installer named its own.
const UnsignedExtensionFlag = "--allow-unsigned-extension"

// Imported is an extension package checked for the selected package: the package, the SHA-256 of its
// file and its signer ("" for an unsigned package that was allowed).
type Imported struct {
	Ext    *extension.Extension
	SHA256 string
	Signer string
}

// Label is extension_label: name, version and the size of its APKs in MiB.
func (i Imported) Label() string {
	return fmt.Sprintf("%s %s (%.1f MiB)", i.Ext.Name, i.Ext.Version, float64(i.Ext.PayloadBytes())/1048576)
}

// resolve is Path(name).expanduser().resolve(): an absolute path, links followed where they exist.
func resolve(name string) string {
	if name == "~" || strings.HasPrefix(name, "~/") || strings.HasPrefix(name, `~\`) {
		if home, err := os.UserHomeDir(); err == nil {
			name = filepath.Join(home, name[1:])
		}
	}
	abs, err := filepath.Abs(name)
	if err != nil {
		return name
	}
	if real, err := filepath.EvalSymlinks(abs); err == nil {
		return real
	}
	return abs
}

// ImportExtensions is the desktop installer's import of --extension files (import_extensions, then
// extension_origin for each): every file loaded and checked against the selected package's OpenWrt payload,
// each id once, then each one's origin against the built-in release signers (D19); an unsigned package
// only with ALLOW_UNSIGNED.
func (s *Service) ImportExtensions(paths []string, allowUnsigned bool) ([]Imported, error) {
	if s.Package == nil {
		return nil, fault.New(fault.Invalid, "Verify package first")
	}
	p, err := mu300.OpenPackage(s.PackageRoot)
	if err != nil {
		return nil, err
	}
	target, err := extension.PayloadTarget(p.PayloadFile("mu300-openwrt.tar.gz"))
	if err != nil {
		return nil, err
	}
	var loaded []Imported
	for _, name := range paths {
		path := resolve(name)
		ext, err := extension.Load(path)
		if err != nil {
			return nil, err
		}
		if err := extension.CheckCompatibility(ext, target.OpenWrt, target.Arch, target.Platform); err != nil {
			return nil, err
		}
		for _, other := range loaded {
			if other.Ext.ID == ext.ID {
				return nil, &extension.Error{Code: extension.CodeConflict,
					Message: `"` + ext.Name + `" was imported more than once / "` + ext.Name + `" 被重复导入`}
			}
		}
		sum, err := extension.FileSHA256(path)
		if err != nil {
			return nil, err
		}
		loaded = append(loaded, Imported{Ext: ext, SHA256: sum})
	}
	now := time.Now()
	if s.Now != nil {
		now = s.Now()
	}
	for i := range loaded {
		if loaded[i].Signer, err = extension.CheckOrigin(loaded[i].Ext, sig.Signers, allowUnsigned, UnsignedExtensionFlag, now); err != nil {
			return nil, err
		}
	}
	return loaded, nil
}

// extensionRecords is extension_records: what the record keeps of the selection.
func extensionRecords(selected []Imported) []any {
	out := []any{}
	for _, i := range selected {
		r := i.Ext.Record()
		r["file"], r["sha256"] = i.Ext.Path, i.SHA256
		out = append(out, r)
	}
	return out
}

// planExtensions checks the extension packages an installation's plan places in the image (D29): the
// choice extensions (the files) and allow_unsigned_extensions (boolean true or absent). Each one is
// imported again for the selected package, and at most one of each mutually exclusive group is chosen.
// Returns what the record keeps, nil when there are none. The Python backend ignores these options.
func (s *Service) planExtensions(method string, choices map[string]any) ([]any, error) {
	value, present := choices["extensions"]
	if !present {
		return nil, nil
	}
	list, ok := value.([]any)
	files := make([]string, 0, len(list))
	for _, item := range list {
		name, isText := item.(string)
		if !isText || name == "" {
			ok = false
			break
		}
		files = append(files, name)
	}
	if !ok {
		return nil, fault.New(fault.Invalid, "extensions must list extension package files / extensions 必须列出扩展包文件")
	}
	allow := false
	if raw, given := choices["allow_unsigned_extensions"]; given {
		if raw != true {
			return nil, fault.New(fault.Invalid, "allow_unsigned_extensions accepts only true / allow_unsigned_extensions 只接受 true")
		}
		allow = true
	}
	if len(files) == 0 {
		return nil, nil
	}
	if method != "part" && method != "tf" && method != "reinstall" {
		return nil, fault.New(fault.Invalid, "Extension packages go into a new installation or a reinstall only / 扩展包只能在安装或重装时导入")
	}
	imported, err := s.ImportExtensions(files, allow)
	if err != nil {
		return nil, err
	}
	exts := make([]*extension.Extension, len(imported))
	for i, item := range imported {
		exts[i] = item.Ext
	}
	if err := extension.CheckGroups(exts); err != nil {
		return nil, err
	}
	return extensionRecords(imported), nil
}

// stagedExtensions are the record's extension packages as the installation uploads them.
func stagedExtensions(records any) []mu300.StagedExtension {
	list, _ := records.([]any)
	var out []mu300.StagedExtension
	for _, item := range list {
		r, _ := item.(map[string]any)
		id, _ := r["id"].(string)
		version, _ := r["version"].(string)
		file, _ := r["file"].(string)
		sum, _ := r["sha256"].(string)
		out = append(out, mu300.StagedExtension{File: file, Name: id + "-" + version + extension.Suffix, SHA256: sum})
	}
	return out
}
