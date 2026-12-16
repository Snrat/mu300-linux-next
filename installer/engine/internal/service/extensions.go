package service

import (
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/extension"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/sig"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// UnsignedExtensionFlag is the command line's option that allows unsigned extension packages; a refusal
// names it, as R2's desktop installer named its own.
const UnsignedExtensionFlag = "--allow-unsigned-extension"

// Imported is an extension package checked for the selected package: the package, the SHA-256 of its
// file and its signer ("" for an unsigned package that was allowed). File is the file the user gave: the
// package itself, or the bundle that holds it under the name Member ("" for a package file).
type Imported struct {
	Ext    *extension.Extension
	SHA256 string
	Signer string
	File   string
	Member string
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
// only with ALLOW_UNSIGNED. A bundle (G8, contract D66) gives every package of its signed catalog that
// fits the payload, each one checked in full with its own signature (importBundle).
func (s *Service) ImportExtensions(paths []string, allowUnsigned bool) ([]Imported, error) {
	if s.Package == nil {
		return nil, fault.New(fault.Invalid, "Verify package first")
	}
	p, err := OpenPackage(s.PackageRoot)
	if err != nil {
		return nil, err
	}
	target, err := extension.PayloadTarget(p.PayloadFile("mu300-openwrt.tar.gz"))
	if err != nil {
		return nil, err
	}
	now := time.Now()
	if s.Now != nil {
		now = s.Now()
	}
	var loaded []Imported
	add := func(item Imported) error {
		for _, other := range loaded {
			if other.Ext.ID == item.Ext.ID {
				return &extension.Error{Code: extension.CodeConflict,
					Message: `"` + item.Ext.Name + `" was imported more than once / "` + item.Ext.Name + `" 被重复导入`}
			}
		}
		loaded = append(loaded, item)
		return nil
	}
	for _, name := range paths {
		path := resolve(name)
		if extension.IsBundle(path) {
			items, err := importBundle(path, target, now)
			if err != nil {
				return nil, err
			}
			for _, item := range items {
				if err := add(item); err != nil {
					return nil, err
				}
			}
			continue
		}
		ext, err := extension.Load(path)
		if err != nil {
			return nil, err
		}
		if err := extension.CheckCompatibility(ext, target.OpenWrt, target.Arch, target.Platform); err != nil {
			return nil, err
		}
		if err := extension.CheckSystem(ext, target.System); err != nil {
			return nil, err
		}
		item := Imported{Ext: ext, File: path}
		if err := add(item); err != nil {
			return nil, err
		}
		if loaded[len(loaded)-1].SHA256, err = extension.FileSHA256(path); err != nil {
			return nil, err
		}
	}
	for i := range loaded {
		if loaded[i].Member != "" {
			continue // checked with its bundle
		}
		if loaded[i].Signer, err = extension.CheckOrigin(loaded[i].Ext, sig.ExtensionSigners(), allowUnsigned, UnsignedExtensionFlag, now); err != nil {
			return nil, err
		}
	}
	return loaded, nil
}

// importBundle is the packages of the bundle at PATH for TARGET: the bundle and its catalog's signature
// checked (extension.OpenBundle), then each fitting package taken out to a temporary folder and checked as
// a package file is, against its catalog entry (id, version and manifest digest), and signed: a bundle
// holds release packages only, so --allow-unsigned-extension does not apply. The folder is removed again;
// the record names the bundle and the package's name in it.
func importBundle(path string, target extension.Target, now time.Time) ([]Imported, error) {
	b, err := extension.OpenBundle(path, sig.ExtensionSigners(), now)
	if err != nil {
		return nil, err
	}
	fit, others := b.Fit(target)
	if newer := b.Newer(target); len(fit) == 0 && len(newer) > 0 {
		system := target.System
		if system == "" {
			system = "?"
		}
		return nil, &extension.Error{Code: extension.CodeIncompatible, Message: fmt.Sprintf(
			"the extensions in %s need a newer system (%s or newer) than this package installs (%s) / "+
				"%s 里的扩展需要更新的系统（%s 或更新），而当前载荷是 %s",
			filepath.Base(path), newer[0].MinSystem, system, filepath.Base(path), newer[0].MinSystem, system)}
	}
	if len(fit) == 0 {
		return nil, &extension.Error{Code: extension.CodeIncompatible, Message: fmt.Sprintf(
			"%s has no extension for this package's OpenWrt %s (%s, %s); packages for other systems: %d / "+
				"%s 里没有适合当前载荷 OpenWrt %s（%s，%s）的扩展，适合其他系统的扩展包: %d 个",
			filepath.Base(path), target.OpenWrt, target.Arch, target.Platform, others,
			filepath.Base(path), target.OpenWrt, target.Arch, target.Platform, others)}
	}
	folder, err := os.MkdirTemp("", "fusion-bundle-")
	if err != nil {
		return nil, err
	}
	defer os.RemoveAll(folder)
	var out []Imported
	for _, entry := range fit {
		file, digest, err := extension.Extract(path, entry.File, folder)
		if err != nil {
			return nil, err
		}
		if digest != entry.SHA256 {
			return nil, extension.Differs(entry.File)
		}
		ext, err := extension.Load(file)
		if err != nil {
			return nil, err
		}
		if ext.ID != entry.ID || ext.Version != entry.Version || ext.ManifestSHA256 != entry.ManifestSHA256 {
			return nil, &extension.Error{Code: extension.CodeIntegrity, Message: entry.File +
				" in the bundle is not the package its catalog describes / 合集里的 " + entry.File + " 与索引描述的扩展包不符"}
		}
		if err := extension.CheckCompatibility(ext, target.OpenWrt, target.Arch, target.Platform); err != nil {
			return nil, err
		}
		if err := extension.CheckSystem(ext, target.System); err != nil {
			return nil, err
		}
		if ext.Signature == nil {
			return nil, &extension.Error{Code: extension.CodeOrigin, Message: entry.File +
				" in the bundle is not signed / 合集里的 " + entry.File + " 没有签名"}
		}
		signer, err := extension.CheckOrigin(ext, sig.ExtensionSigners(), false, UnsignedExtensionFlag, now)
		if err != nil {
			return nil, err
		}
		ext.Path = "" // the temporary copy goes; the package is read from the bundle again when it is uploaded
		out = append(out, Imported{Ext: ext, SHA256: digest, Signer: signer, File: path, Member: entry.File})
	}
	return out, nil
}

// chosenExtensions are the packages of POOL an installation places in the image: every package file, and
// the packages of the bundles named by IDS (choice extension_ids). Each id must name a package of a bundle,
// and each bundle must give at least one: a bundle is a choice among its packages, never all of them.
func chosenExtensions(pool []Imported, ids []string) ([]Imported, error) {
	want := map[string]bool{}
	for _, id := range ids {
		want[id] = true
	}
	var chosen []Imported
	given, used := map[string]bool{}, map[string]bool{}
	for _, item := range pool {
		if item.Member == "" {
			chosen = append(chosen, item)
			continue
		}
		given[item.File] = true
		if want[item.Ext.ID] {
			chosen = append(chosen, item)
			used[item.File] = true
			delete(want, item.Ext.ID)
		}
	}
	for _, id := range ids {
		if want[id] {
			return nil, fault.New(fault.Invalid, "No bundle given offers %s for this package / 所给的合集里没有适合当前载荷的 %s", id, id)
		}
	}
	for _, item := range pool {
		if item.Member != "" && !used[item.File] && given[item.File] {
			name := filepath.Base(item.File)
			return nil, fault.New(fault.Invalid, "Name the extension to install from %s (extension_ids) / 请指定从 %s 安装哪个扩展（extension_ids）",
				name, name)
		}
	}
	return chosen, nil
}

// extensionRecords is what the record keeps of the selection.
func extensionRecords(selected []Imported) []txn.Extension {
	var out []txn.Extension
	for _, i := range selected {
		out = append(out, txn.Extension{ID: i.Ext.ID, Version: i.Ext.Version, ManifestSHA256: i.Ext.ManifestSHA256,
			File: i.File, Member: i.Member, SHA256: i.SHA256})
	}
	return out
}

// planExtensions checks the extension packages an installation's plan places in the image (D29): the
// choice extensions (package and bundle files), extension_ids (the packages taken from those bundles, D66)
// and allow_unsigned_extensions (boolean true or absent). Each one is imported again for the selected
// package, and at most one of each mutually exclusive group is chosen. Returns what the record keeps, nil
// when there are none. The Python backend ignores these options.
func (s *Service) planExtensions(choices txn.Choices) ([]txn.Extension, error) {
	files, ids, allow, method := choices.Extensions, choices.ExtensionIDs, choices.AllowUnsignedExtensions, choices.Method
	if len(files) == 0 {
		if len(ids) > 0 {
			return nil, fault.New(fault.Invalid, "extension_ids choose from the bundles in extensions / extension_ids 只用于从 extensions 里的合集选择扩展")
		}
		return nil, nil
	}
	if method != "part" && method != "tf" && method != "reinstall" {
		return nil, fault.New(fault.Invalid, "Extension packages go into a new installation or a reinstall only / 扩展包只能在安装或重装时导入")
	}
	imported, err := s.ImportExtensions(files, allow)
	if err != nil {
		return nil, err
	}
	chosen, err := chosenExtensions(imported, ids)
	if err != nil {
		return nil, err
	}
	exts := make([]*extension.Extension, len(chosen))
	for i, item := range chosen {
		exts[i] = item.Ext
	}
	if err := extension.CheckGroups(exts); err != nil {
		return nil, err
	}
	return extensionRecords(chosen), nil
}

// stagedExtensions are the record's extension packages as the installation uploads them.
func stagedExtensions(records []txn.Extension) []StagedExtension {
	var out []StagedExtension
	for _, r := range records {
		out = append(out, StagedExtension{File: r.File, Member: r.Member, Name: r.ID + "-" + r.Version + extension.Suffix, SHA256: r.SHA256})
	}
	return out
}
