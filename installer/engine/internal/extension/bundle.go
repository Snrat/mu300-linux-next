package extension

import (
	"archive/zip"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/sig"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/strictjson"
)

// The extension bundle (fusion-extensions-bundle.zip, docs/EXTENSIONS.zh-CN.md "扩展合集"): the signed
// extension catalog and every package it lists, for offline use. The format is installer/backend/
// fusion_extensions.py's (write_bundle, read_bundle); OpenWrt's mu300-ext reads it on the device. A bundle
// adds no signature of its own: the catalog's signature covers every package's size and SHA-256, and each
// package still carries its own signature, checked when it is chosen.
const (
	CatalogFile       = "fusion-extensions.json"
	CatalogSignature  = CatalogFile + ".sig"
	BundleFile        = "fusion-extensions-bundle.zip"
	CatalogNamespace  = sig.NamespaceExtensions
	catalogKind       = "mu300-fusion-extensions"
	catalogFormat     = 1
	maxCatalogBytes   = 512 << 10
	maxCatalogEntries = 256
	maxBundleBytes    = 4<<30 - 1 // the end of a 32-bit ZIP: mu300-ext reads no ZIP64
)

var datePattern = regexp.MustCompile(`^[0-9]{4}-[0-9]{2}-[0-9]{2}$`)

// Entry is one package the catalog lists: an extension for one OpenWrt release and package architecture.
type Entry struct {
	ID             string
	Name           string
	Group          string // "" when the extension belongs to no mutually exclusive group
	Version        string
	OpenWrt        string
	Arch           string
	Platforms      []string
	File           string // its name in the bundle: <id>-<version>.fusion-ext.zip
	Bytes          int64
	PayloadBytes   int64
	SHA256         string
	ManifestSHA256 string
	MinSystem      string // the oldest Fusion release it runs on, "" when the catalog names none
}

// Bundle is a checked bundle: its catalog's entries (in catalog order), publication date and signer.
type Bundle struct {
	Path      string
	Published string
	Signer    string
	Entries   []Entry
}

// IsBundle reports a file that is read as a bundle rather than a package, as mu300-ext decides: a ZIP file
// holding the catalog and no package manifest. Anything else is a package (or not readable), and Load
// reports what is wrong with it.
func IsBundle(path string) bool {
	r, err := zip.OpenReader(path)
	if err != nil {
		return false
	}
	defer r.Close()
	catalog := false
	for _, f := range r.File {
		switch f.Name {
		case Manifest:
			return false
		case CatalogFile:
			catalog = true
		}
	}
	return catalog
}

// catalogError is a catalog field that is missing or not acceptable.
func catalogError(field string) error {
	return fail(CodeFormat, "Catalog field "+field+" is missing or invalid", "扩展索引字段 "+field+" 缺失或无效")
}

// catalogText is fusion_extensions._text: a string, not blank, at most LIMIT characters, without NUL.
func catalogText(v any, field string, limit int) (string, error) {
	s, ok := v.(string)
	if !ok || blank(s) || utf8.RuneCountInString(s) > limit || strings.Contains(s, "\x00") {
		return "", catalogError(field)
	}
	return s, nil
}

// catalogToken is a string matching PATTERN.
func catalogToken(v any, field string, pattern *regexp.Regexp) (string, error) {
	s, ok := v.(string)
	if !ok || !pattern.MatchString(s) {
		return "", catalogError(field)
	}
	return s, nil
}

// catalogCount is a whole number above zero.
func catalogCount(v any, field string) (int64, error) {
	n, ok := strictjson.WholeNumber(v)
	if !ok || n <= 0 {
		return 0, catalogError(field)
	}
	return n, nil
}

// parseEntry is fusion_extensions.check_entry: every field this project reads, in its order.
func parseEntry(v any) (Entry, error) {
	o, ok := v.(map[string]any)
	if !ok {
		return Entry{}, fail(CodeFormat, "A catalog entry is not an object", "扩展索引的条目不是对象")
	}
	var e Entry
	var err error
	if e.ID, err = catalogToken(o["id"], "id", idPattern); err != nil {
		return Entry{}, err
	}
	where := "extensions[" + e.ID + "]"
	if e.Name, err = catalogText(o["name"], where+".name", 64); err != nil {
		return Entry{}, err
	}
	if o["group"] != nil {
		if e.Group, err = catalogToken(o["group"], where+".group", idPattern); err != nil {
			return Entry{}, err
		}
	}
	if e.Version, err = catalogToken(o["version"], where+".version", tokenPattern); err != nil {
		return Entry{}, err
	}
	if e.OpenWrt, err = catalogToken(o["openwrt"], where+".openwrt", tokenPattern); err != nil {
		return Entry{}, err
	}
	if e.Arch, err = catalogToken(o["arch"], where+".arch", tokenPattern); err != nil {
		return Entry{}, err
	}
	if o["min_system"] != nil {
		if _, err = catalogText(o["min_system"], where+".min_system", 64); err != nil {
			return Entry{}, err
		}
		if e.MinSystem, err = catalogToken(o["min_system"], where+".min_system", systemPattern); err != nil {
			return Entry{}, err
		}
	}
	platforms, ok := o["platforms"].([]any)
	if !ok || len(platforms) == 0 {
		return Entry{}, catalogError(where + ".platforms")
	}
	seen := map[string]bool{}
	for _, p := range platforms {
		name, isText := p.(string)
		if !isText || !tokenPattern.MatchString(name) || seen[name] {
			return Entry{}, catalogError(where + ".platforms")
		}
		seen[name] = true
		e.Platforms = append(e.Platforms, name)
	}
	if want := e.ID + "-" + e.Version + Suffix; o["file"] != want {
		return Entry{}, fail(CodeFormat, "Catalog field "+where+".file must be "+want, "扩展索引字段 "+where+".file 必须是 "+want)
	}
	e.File = o["file"].(string)
	if e.Bytes, err = catalogCount(o["bytes"], where+".bytes"); err != nil {
		return Entry{}, err
	}
	if e.PayloadBytes, err = catalogCount(o["payload_bytes"], where+".payload_bytes"); err != nil {
		return Entry{}, err
	}
	if e.SHA256, err = catalogToken(o["sha256"], where+".sha256", sha256Pattern); err != nil {
		return Entry{}, err
	}
	if e.ManifestSHA256, err = catalogToken(o["manifest_sha256"], where+".manifest_sha256", sha256Pattern); err != nil {
		return Entry{}, err
	}
	description, ok := o["description"].(map[string]any)
	if !ok {
		return Entry{}, catalogError(where + ".description")
	}
	for _, language := range []string{"zh", "en"} {
		if _, err := catalogText(description[language], where+".description."+language, 1024); err != nil {
			return Entry{}, err
		}
	}
	sources, ok := o["sources"].([]any)
	if !ok || len(sources) == 0 {
		return Entry{}, catalogError(where + ".sources")
	}
	for _, s := range sources {
		source, ok := s.(map[string]any)
		if !ok {
			return Entry{}, catalogError(where + ".sources")
		}
		for _, key := range []string{"name", "url", "license"} {
			if _, err := catalogText(source[key], where+".sources."+key, 1024); err != nil {
				return Entry{}, err
			}
		}
	}
	return e, nil
}

// ParseCatalog is fusion_extensions.parse over the catalog's exact bytes: its publication date and entries,
// every field this project reads checked, a key repeated in any object refused.
func ParseCatalog(raw []byte) (string, []Entry, error) {
	if len(raw) > maxCatalogBytes {
		return "", nil, fail(CodeFormat, "The extension catalog is too large", "扩展索引过大")
	}
	v, err := strictjson.Decode(raw)
	if err != nil {
		return "", nil, fail(CodeFormat, "The extension catalog is not valid JSON ("+err.Error()+")", "扩展索引不是有效的 JSON ("+err.Error()+")")
	}
	o, ok := v.(map[string]any)
	if !ok || o["kind"] != catalogKind {
		return "", nil, fail(CodeFormat, "This is not a Fusion extension catalog", "这不是 Fusion 扩展索引")
	}
	if format, isNumber := strictjson.WholeNumber(o["format"]); !isNumber || format != catalogFormat {
		return "", nil, fail(CodeFormat, "Unsupported extension catalog format: "+strictjson.Shown(o["format"])+"; a newer installer is needed",
			"不支持的扩展索引格式: "+strictjson.Shown(o["format"])+"，需要更新的安装器")
	}
	published, isText := o["published"].(string)
	if !isText || !datePattern.MatchString(published) {
		return "", nil, fail(CodeFormat, "Catalog field published must be YYYY-MM-DD", "扩展索引字段 published 必须是 YYYY-MM-DD")
	}
	list, ok := o["extensions"].([]any)
	if !ok || len(list) > maxCatalogEntries {
		return "", nil, fail(CodeFormat, "Catalog field extensions is missing or too long", "扩展索引字段 extensions 缺失或过长")
	}
	var entries []Entry
	keys, groups, files := map[[3]string]bool{}, map[string]string{}, map[string]bool{}
	for _, item := range list {
		e, err := parseEntry(item)
		if err != nil {
			return "", nil, err
		}
		key := [3]string{e.ID, e.OpenWrt, e.Arch}
		if keys[key] {
			return "", nil, fail(CodeFormat, fmt.Sprintf("The catalog lists %s for OpenWrt %s (%s) twice", e.ID, e.OpenWrt, e.Arch),
				fmt.Sprintf("扩展索引两次列出 OpenWrt %s (%s) 的 %s", e.OpenWrt, e.Arch, e.ID))
		}
		keys[key] = true
		if group, present := groups[e.ID]; present && group != e.Group {
			return "", nil, fail(CodeFormat, "The catalog gives "+e.ID+" more than one group", "扩展索引给 "+e.ID+" 写了不止一个互斥组")
		}
		groups[e.ID] = e.Group
		if files[e.File] {
			return "", nil, fail(CodeFormat, "The catalog names "+e.File+" twice", "扩展索引两次列出 "+e.File)
		}
		files[e.File] = true
		entries = append(entries, e)
	}
	return published, entries, nil
}

// OpenBundle checks the bundle at PATH the way mu300-ext and read_bundle do, the stricter rule where they
// differ: a ZIP file the device can read (archive.go) whose members are all plain files at its top level;
// the catalog and its signature within their limits; the signature valid for the catalog namespace from a
// key SIGNERS allows (there is no unsigned bundle); every package the catalog lists, at its size and
// SHA-256, and nothing else. Each package's own manifest and signature are checked when it is chosen
// (Extract, then Load).
func OpenBundle(path, signers string, now time.Time) (*Bundle, error) {
	info, err := os.Stat(path)
	if err != nil {
		return nil, bundleNoun.unreadable(err.Error())
	}
	if info.Size() > maxBundleBytes {
		return nil, fail(CodeFormat, "The extension bundle is too large", "扩展合集过大")
	}
	a, err := openKind(path, bundleNoun)
	if err != nil {
		return nil, err
	}
	defer a.Close()
	files, order := a.files()
	read := func(name string, limit int64) ([]byte, error) {
		m, present := files[name]
		if !present {
			return nil, fail(CodeFormat, "The extension bundle has no "+name, "扩展合集缺少 "+name)
		}
		if m.size > limit {
			return nil, fail(CodeFormat, name+" in the extension bundle is too large", "扩展合集内的 "+name+" 过大")
		}
		return a.readLimited(m, limit)
	}
	raw, err := read(CatalogFile, maxCatalogBytes)
	if err != nil {
		return nil, err
	}
	armored, err := read(CatalogSignature, maxSignatureBytes)
	if err != nil {
		return nil, err
	}
	signer, err := sig.Verify(raw, adb.Decode(armored), signers, CatalogNamespace, now)
	if err != nil {
		return nil, fail(CodeOrigin, "The extension catalog's signature is not valid: "+err.Error(), "扩展索引签名无效: "+err.Error())
	}
	published, entries, err := ParseCatalog(raw)
	if err != nil {
		return nil, err
	}
	listed := map[string]Entry{}
	for _, e := range entries {
		listed[e.File] = e
	}
	var extra []string
	for _, name := range order {
		if _, ok := listed[name]; !ok && name != CatalogFile && name != CatalogSignature {
			extra = append(extra, name)
		}
	}
	if len(extra) > 0 {
		return nil, fail(CodeIntegrity, "Files the bundle's catalog does not list: "+strings.Join(extra, ", "),
			"扩展合集里有索引没列出的文件: "+strings.Join(extra, ", "))
	}
	var missing []string
	for _, e := range entries {
		if _, present := files[e.File]; !present {
			missing = append(missing, e.File)
		}
	}
	if len(missing) > 0 {
		return nil, fail(CodeIntegrity, "Packages the bundle's catalog lists are missing: "+strings.Join(missing, ", "),
			"扩展合集缺少索引列出的扩展包: "+strings.Join(missing, ", "))
	}
	for _, e := range entries {
		m := files[e.File]
		if m.size != e.Bytes {
			return nil, differs(e.File)
		}
		digest, err := a.digest(m)
		if err != nil {
			return nil, err
		}
		if digest != e.SHA256 {
			return nil, differs(e.File)
		}
	}
	return &Bundle{Path: path, Published: published, Signer: signer, Entries: entries}, nil
}

// differs is a member whose size or SHA-256 is not the catalog's.
func differs(name string) error {
	return fail(CodeIntegrity, name+" in the extension bundle differs from the size or SHA-256 in its catalog",
		"扩展合集内的 "+name+" 与索引里的大小或 SHA-256 不一致")
}

// Fit are the bundle's entries for TARGET (its OpenWrt release, package architecture and platform, and at
// least the Fusion release an entry names), in catalog order, and how many entries are for other systems.
func (b *Bundle) Fit(target Target) (fit []Entry, others int) {
	for _, e := range b.Entries {
		ok := e.OpenWrt == target.OpenWrt && e.Arch == target.Arch && (e.MinSystem == "" || !older(target.System, e.MinSystem))
		if ok {
			ok = false
			for _, p := range e.Platforms {
				ok = ok || p == target.Platform
			}
		}
		if ok {
			fit = append(fit, e)
		} else {
			others++
		}
	}
	return fit, others
}

// Newer are the bundle's entries that would fit TARGET but for the newer Fusion release they need.
func (b *Bundle) Newer(target Target) []Entry {
	var newer []Entry
	for _, e := range b.Entries {
		if e.MinSystem == "" || !older(target.System, e.MinSystem) {
			continue
		}
		one := &Bundle{Entries: []Entry{e}}
		one.Entries[0].MinSystem = ""
		if fit, _ := one.Fit(target); len(fit) == 1 {
			newer = append(newer, e)
		}
	}
	return newer
}

// Extract writes the package NAME of the bundle at PATH to DIRECTORY/NAME and returns that path and the
// SHA-256 of what it wrote, after the bundle's members are checked again (archive.go). Nothing else of the
// bundle is read; the caller compares the digest with the catalog's or a record's, and the package itself
// is for Load to check.
func Extract(path, name, directory string) (string, string, error) {
	a, err := openKind(path, bundleNoun)
	if err != nil {
		return "", "", err
	}
	defer a.Close()
	files, _ := a.files()
	m, present := files[name]
	if !present || !strings.HasSuffix(name, Suffix) {
		return "", "", fail(CodeIntegrity, "The extension bundle has no package "+name, "扩展合集里没有扩展包 "+name)
	}
	r, err := m.file.Open()
	if err != nil {
		return "", "", bundleNoun.cannotUnpack(name, err)
	}
	defer r.Close()
	target := filepath.Join(directory, name)
	out, err := os.OpenFile(target, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o600)
	if err != nil {
		return "", "", err
	}
	h := sha256.New()
	_, err = io.Copy(io.MultiWriter(out, h), r)
	if closed := out.Close(); err == nil {
		err = closed
	}
	if err != nil {
		os.Remove(target)
		return "", "", bundleNoun.cannotUnpack(name, err)
	}
	return target, hex.EncodeToString(h.Sum(nil)), nil
}

// Differs is the refusal of a bundle's package whose size or SHA-256 is not its catalog's.
func Differs(name string) error { return differs(name) }
