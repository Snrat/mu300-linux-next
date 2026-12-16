// Package extension reads, validates and matches extension packages (*.fusion-ext.zip): the format is
// docs/EXTENSIONS.zh-CN.md. Nothing here installs a package or writes anywhere; everything read from the
// archive is untrusted. The archive is checked as OpenWrt's mu300-ext checks it before installing the
// package, with the stricter rule where the two readers differ (archive.go); the manifest is validated
// field by field in mu300-ext's order (a package with several faults is refused for the same one), every
// listed APK must be present with the listed SHA-256 and size, and the archive may hold nothing else but
// the manifest, its signature and an optional LICENSES/ directory.
package extension

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"io"
	"os"
	"regexp"
	"sort"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fusionver"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/sig"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/strictjson"
)

// The package format.
const (
	Format     = 1
	Manifest   = "extension.json"
	Signature  = "extension.json.sig"
	Namespace  = sig.NamespaceExtension
	APKDir     = "apk/"
	LicenseDir = "LICENSES/"
	Suffix     = ".fusion-ext.zip"

	maxManifestBytes  = 1 << 20
	maxSignatureBytes = 64 << 10
	maxPackages       = 512
	maxAPKBytes       = 512 << 20
	maxTotalBytes     = 1 << 30
	maxLicenseBytes   = 8 << 20
	maxMembers        = 4096
)

var (
	idPattern      = regexp.MustCompile(`^[a-z][a-z0-9_-]{0,31}$`)
	sha256Pattern  = regexp.MustCompile(`^[0-9a-f]{64}$`)
	tokenPattern   = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$`)
	apkNamePattern = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._+~-]{0,200}\.apk$`)
	pkgNamePattern = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._+-]{0,127}$`)
	systemPattern  = regexp.MustCompile(`^fusion-[0-9]+\.[0-9]+\.[0-9]+(?:-[a-z0-9][a-z0-9.]*)?$`)
)

// The error codes: stable for programs (mu300-ext uses the same ones), the message is for people.
const (
	CodeFormat       = "format"
	CodeIntegrity    = "integrity"
	CodeIncompatible = "incompatible"
	CodeConflict     = "conflict"
	CodeOrigin       = "origin"
)

// Error is a refused package: Code says which kind, Message is the bilingual text.
type Error struct {
	Code    string
	Message string
}

func (e *Error) Error() string { return e.Message }

// FaultKind is the failure's kind for its code (fault.Of).
func (e *Error) FaultKind() fault.Kind {
	switch e.Code {
	case CodeFormat:
		return fault.ExtensionFormat
	case CodeIntegrity:
		return fault.ExtensionIntegrity
	case CodeIncompatible:
		return fault.ExtensionIncompatible
	case CodeConflict:
		return fault.ExtensionConflict
	case CodeOrigin:
		return fault.ExtensionOrigin
	}
	return fault.Extension
}

func fail(code, en, zh string) error { return &Error{Code: code, Message: en + " / " + zh} }

// Package is one APK the manifest lists.
type Package struct {
	File   string
	SHA256 string
	Bytes  int64
}

// Name is the APK's file name without apk/.
func (p Package) Name() string { return p.File[len(APKDir):] }

// Extension is a validated package.
type Extension struct {
	Path           string
	ManifestSHA256 string
	ID             string
	Name           string
	Version        string
	Description    string
	Group          string // "" when the package belongs to no mutually exclusive group
	OpenWrt        string
	Arch           string
	Platforms      []string
	Packages       []Package
	World          []string
	Sources        []map[string]any // name, url, commit (nil when absent), license, and sha256 when given
	Licenses       []string
	Signature      *string // the armored extension.json.sig, nil without one
	MinSystem      string  // the oldest Fusion release it runs on, "" when the package names none
}

// PayloadBytes is the sum of the APK file sizes (the compressed packages, not their installed size).
func (e *Extension) PayloadBytes() int64 {
	var total int64
	for _, p := range e.Packages {
		total += p.Bytes
	}
	return total
}

// Record is what a transaction keeps of the package: id, version and manifest hash.
func (e *Extension) Record() map[string]any {
	return map[string]any{"id": e.ID, "version": e.Version, "manifest_sha256": e.ManifestSHA256}
}

// Load validates a .fusion-ext.zip. A refusal is an *Error.
func Load(path string) (*Extension, error) {
	a, err := openArchive(path)
	if err != nil {
		return nil, err
	}
	defer a.Close()
	files, order := a.files()
	m, present := files[Manifest]
	if !present {
		return nil, fail(CodeFormat, "The package has no "+Manifest, "扩展包缺少 "+Manifest)
	}
	raw, err := a.readLimited(m, maxManifestBytes)
	if err != nil {
		return nil, err
	}
	manifest, err := strictjson.Decode(raw)
	if err != nil {
		return nil, fail(CodeFormat, "The manifest is not valid JSON ("+err.Error()+")", "清单不是有效的 JSON ("+err.Error()+")")
	}
	sum := sha256.Sum256(raw)
	ext, err := parseManifest(manifest, path, hex.EncodeToString(sum[:]))
	if err != nil {
		return nil, err
	}
	if err := a.verifyFiles(files, order, ext); err != nil {
		return nil, err
	}
	for _, name := range order {
		if strings.HasPrefix(name, LicenseDir) {
			ext.Licenses = append(ext.Licenses, name)
		}
	}
	sort.Strings(ext.Licenses)
	if s, present := files[Signature]; present {
		data, err := a.readLimited(s, maxSignatureBytes)
		if err != nil {
			return nil, err
		}
		text := adb.Decode(data)
		ext.Signature = &text
	}
	return ext, nil
}

// text is a manifest string: not blank, at most LIMIT characters, without NUL, matching PATTERN; with
// OPTIONAL a missing or null value is "" and present false.
func text(o map[string]any, key string, pattern *regexp.Regexp, limit int, optional bool) (string, bool, error) {
	value := o[key]
	if value == nil && optional {
		return "", false, nil
	}
	s, ok := value.(string)
	if !ok || blank(s) || utf8.RuneCountInString(s) > limit || strings.Contains(s, "\x00") {
		return "", false, fail(CodeFormat, fmt.Sprintf(`Manifest field "%s" is missing or invalid`, key),
			fmt.Sprintf(`清单字段 "%s" 缺失或无效`, key))
	}
	if pattern != nil && !pattern.MatchString(s) {
		return "", false, fail(CodeFormat, fmt.Sprintf(`Manifest field "%s" has an unacceptable value`, key),
			fmt.Sprintf(`清单字段 "%s" 的值不符合要求`, key))
	}
	return s, true, nil
}

// blank is text of white space alone. The information separators U+001C..U+001F count as white space
// too: fusion-update, which installs the kept extensions again after a system update, reads the manifest
// with installer/backend/extension.py, and Python's str.strip() removes them.
func blank(s string) bool {
	return strings.TrimFunc(s, func(r rune) bool { return unicode.IsSpace(r) || r >= 0x1c && r <= 0x1f }) == ""
}

// textList is a list of unique strings matching PATTERN, between MINIMUM and MAXIMUM of them.
func textList(o map[string]any, key string, pattern *regexp.Regexp, minimum, maximum int) ([]string, error) {
	list, ok := o[key].([]any)
	bad := fail(CodeFormat, fmt.Sprintf(`Manifest field "%s" must be a list of unique valid names`, key),
		fmt.Sprintf(`清单字段 "%s" 必须是互不重复的有效名称列表`, key))
	if !ok || len(list) < minimum || len(list) > maximum {
		return nil, bad
	}
	out := make([]string, 0, len(list))
	seen := map[string]bool{}
	for _, item := range list {
		s, ok := item.(string)
		if !ok || !pattern.MatchString(s) || seen[s] {
			return nil, bad
		}
		seen[s] = true
		out = append(out, s)
	}
	return out, nil
}

// parseManifest checks the decoded manifest, in mu300-ext's order.
func parseManifest(manifest any, path, manifestSHA256 string) (*Extension, error) {
	o, ok := manifest.(map[string]any)
	if !ok {
		return nil, fail(CodeFormat, "The manifest must be a JSON object", "清单必须是 JSON 对象")
	}
	format := o["format"]
	if n, ok := strictjson.WholeNumber(format); !ok || n != Format {
		return nil, fail(CodeFormat, fmt.Sprintf("Unsupported package format %s (this installer reads format %d)", strictjson.Shown(format), Format),
			fmt.Sprintf("不支持的扩展包格式 %s (本安装器只读取格式 %d)", strictjson.Shown(format), Format))
	}
	id, _, err := text(o, "id", idPattern, 32, false)
	if err != nil {
		return nil, err
	}
	group, _, err := text(o, "group", idPattern, 32, true)
	if err != nil {
		return nil, err
	}
	packages, ok := o["packages"].([]any)
	if !ok || len(packages) < 1 || len(packages) > maxPackages {
		return nil, fail(CodeFormat, `Manifest field "packages" must list the APK files`, `清单字段 "packages" 必须列出 APK 文件`)
	}
	var rows []Package
	names := map[string]bool{}
	var total int64
	for _, entry := range packages {
		e, ok := entry.(map[string]any)
		if !ok {
			return nil, fail(CodeFormat, `Manifest "packages" entries must be objects`, `清单 "packages" 的条目必须是对象`)
		}
		name, isText := e["file"].(string)
		if !isText || !strings.HasPrefix(name, APKDir) || !apkNamePattern.MatchString(name[len(APKDir):]) || !safeMember(name) {
			return nil, fail(CodeFormat, fmt.Sprintf("Package file %s must be an .apk directly under apk/", strictjson.Shown(e["file"])),
				fmt.Sprintf("软件包文件 %s 必须是 apk/ 目录下的 .apk", strictjson.Shown(e["file"])))
		}
		digest, isText := e["sha256"].(string)
		if !isText || !sha256Pattern.MatchString(digest) {
			return nil, fail(CodeFormat, "Package "+name+" has an invalid sha256", "软件包 "+name+" 的 sha256 无效")
		}
		size, isNumber := strictjson.WholeNumber(e["bytes"])
		if !isNumber || size <= 0 || size > maxAPKBytes {
			return nil, fail(CodeFormat, "Package "+name+" has an invalid size", "软件包 "+name+" 的大小无效")
		}
		if names[strings.ToLower(name)] {
			return nil, fail(CodeFormat, "Package "+name+" is listed twice", "软件包 "+name+" 重复列出")
		}
		names[strings.ToLower(name)] = true
		rows = append(rows, Package{File: name, SHA256: digest, Bytes: size})
		total += size
	}
	if total > maxTotalBytes {
		return nil, fail(CodeFormat, "The packages are too large", "软件包总量过大")
	}
	sources, ok := o["sources"].([]any)
	if !ok || len(sources) == 0 {
		return nil, fail(CodeFormat, `Manifest field "sources" must record where each component came from`,
			`清单字段 "sources" 必须记录每个组件的来源`)
	}
	var kept []map[string]any
	for _, entry := range sources {
		e, ok := entry.(map[string]any)
		if !ok {
			return nil, fail(CodeFormat, `Manifest "sources" entries must be objects`, `清单 "sources" 的条目必须是对象`)
		}
		row := map[string]any{}
		for _, key := range []string{"name", "url", "commit", "license"} {
			s, present, err := text(e, key, nil, 1024, key == "commit")
			if err != nil {
				return nil, err
			}
			if present {
				row[key] = s
			} else {
				row[key] = nil
			}
		}
		if digest, isText := e["sha256"].(string); isText {
			row["sha256"] = digest
		}
		kept = append(kept, row)
	}
	platforms, err := textList(o, "platforms", tokenPattern, 1, 32)
	if err != nil {
		return nil, err
	}
	world, err := textList(o, "world", pkgNamePattern, 1, 64)
	if err != nil {
		return nil, err
	}
	ext := &Extension{Path: path, ManifestSHA256: manifestSHA256, ID: id, Group: group, Platforms: platforms,
		Packages: rows, World: world, Sources: kept}
	fields := []struct {
		key     string
		pattern *regexp.Regexp
		limit   int
		target  *string
	}{{"name", nil, 64, &ext.Name}, {"version", tokenPattern, 64, &ext.Version},
		{"description", nil, 1024, &ext.Description}, {"openwrt", tokenPattern, 32, &ext.OpenWrt},
		{"arch", tokenPattern, 64, &ext.Arch}}
	for _, f := range fields {
		if *f.target, _, err = text(o, f.key, f.pattern, f.limit, false); err != nil {
			return nil, err
		}
	}
	if ext.MinSystem, _, err = text(o, "min_system", systemPattern, 64, true); err != nil {
		return nil, err
	}
	return ext, nil
}

// verifyFiles checks the files: nothing unlisted, every listed APK present with its size and SHA-256.
func (a *archive) verifyFiles(files map[string]*entry, order []string, ext *Extension) error {
	listed := map[string]Package{}
	for _, p := range ext.Packages {
		listed[p.File] = p
	}
	for _, name := range order {
		if _, ok := listed[name]; name == Manifest || ok {
			continue
		}
		size := files[name].size
		switch {
		case name == Signature:
			if size > maxSignatureBytes {
				return fail(CodeFormat, "Archive member is too large: "+name, "压缩包内的文件过大: "+name)
			}
			continue
		case strings.HasPrefix(name, LicenseDir):
			if size > maxLicenseBytes {
				return fail(CodeFormat, "License file is too large: "+name, "许可证文件过大: "+name)
			}
			continue
		}
		return fail(CodeIntegrity, "Unlisted file in the package: "+name, "扩展包内有清单未列出的文件: "+name)
	}
	for _, p := range ext.Packages {
		m, present := files[p.File]
		if !present {
			return fail(CodeIntegrity, "Listed package is missing: "+p.File, "清单列出的软件包不存在: "+p.File)
		}
		if m.size != p.Bytes {
			return fail(CodeIntegrity, "Size of "+p.File+" differs from the manifest", p.File+" 的大小与清单不一致")
		}
	}
	for _, p := range ext.Packages { // as mu300-ext: every one present at its size before any is read
		digest, err := a.digest(files[p.File])
		if err != nil {
			return err
		}
		if digest != p.SHA256 {
			return fail(CodeIntegrity, "SHA-256 of "+p.File+" differs from the manifest", p.File+" 的 SHA-256 与清单不一致")
		}
	}
	return nil
}

// CheckOrigin is the principal that signed the package's manifest, or "" for an unsigned
// package the caller allowed. SIGNERS is the allowed-signers text, FLAG the caller's option that allows
// unsigned packages (named in the refusal). A signature that does not verify is always refused.
func CheckOrigin(ext *Extension, signers string, allowUnsigned bool, flag string, now time.Time) (string, error) {
	if ext.Signature == nil {
		if allowUnsigned {
			return "", nil
		}
		return "", fail(CodeOrigin, "This extension package is not signed, so its origin cannot be verified; only for a package "+
			"you built yourself, add "+flag, "此扩展包没有签名，无法验证来源；只有自己构建的包才可加 "+flag)
	}
	a, err := openArchive(ext.Path)
	if err != nil {
		return "", err
	}
	defer a.Close()
	files, _ := a.files()
	var raw []byte
	if m, present := files[Manifest]; present {
		if raw, err = a.readLimited(m, maxManifestBytes); err != nil {
			return "", err
		}
	}
	sum := sha256.Sum256(raw)
	if hex.EncodeToString(sum[:]) != ext.ManifestSHA256 {
		return "", fail(CodeIntegrity, "Package changed since it was imported: "+Manifest, "扩展包在导入后被改动: "+Manifest)
	}
	principal, err := sig.Verify(raw, *ext.Signature, signers, Namespace, now)
	if err != nil {
		return "", fail(CodeOrigin, "The extension signature is not valid: "+err.Error(), "扩展包签名无效: "+err.Error())
	}
	return principal, nil
}

// CheckCompatibility is an *Error naming the first mismatch with the payload's
// OpenWrt version, package architecture and platform.
func CheckCompatibility(ext *Extension, openwrt, arch, platform string) error {
	label := ext.Name
	if ext.OpenWrt != openwrt {
		return fail(CodeIncompatible, fmt.Sprintf("%s is built for OpenWrt %s, but this package carries OpenWrt %s", label, ext.OpenWrt, openwrt),
			fmt.Sprintf("%s 面向 OpenWrt %s, 而当前载荷是 OpenWrt %s", label, ext.OpenWrt, openwrt))
	}
	if ext.Arch != arch {
		return fail(CodeIncompatible, fmt.Sprintf("%s is built for %s, but this package uses %s", label, ext.Arch, arch),
			fmt.Sprintf("%s 面向 %s 架构, 而当前载荷是 %s", label, ext.Arch, arch))
	}
	for _, p := range ext.Platforms {
		if p == platform {
			return nil
		}
	}
	supported := strings.Join(ext.Platforms, ", ")
	return fail(CodeIncompatible, fmt.Sprintf("%s supports %s, not this platform (%s)", label, supported, platform),
		fmt.Sprintf("%s 只支持 %s, 不支持当前平台 (%s)", label, supported, platform))
}

// older reports that release VERSION ("" when a system does not say which it is) is older than WANTED.
func older(version, wanted string) bool {
	have, err := fusionver.VersionKey(version)
	if err != nil {
		return true
	}
	need, err := fusionver.VersionKey(wanted)
	return err != nil || have.Compare(need) < 0
}

// CheckSystem is an *Error when the package needs a newer Fusion release than SYSTEM, the one the payload
// installs ("" when it does not say).
func CheckSystem(ext *Extension, system string) error {
	if ext.MinSystem == "" || !older(system, ext.MinSystem) {
		return nil
	}
	en, zh := system, system
	if system == "" {
		en, zh = "unknown", "未知版本"
	}
	return fail(CodeIncompatible, fmt.Sprintf("%s needs system %s or newer, but this package installs %s; use a newer package", ext.Name, ext.MinSystem, en),
		fmt.Sprintf("%s 需要系统 %s 或更新的版本, 而当前载荷是 %s; 请使用更新的安装包", ext.Name, ext.MinSystem, zh))
}

// Group is one mutually exclusive group and its members in the given order.
type Group struct {
	Name    string
	Members []*Extension
}

// GroupChoices are the grouped packages by group, in order of first appearance.
func GroupChoices(extensions []*Extension) []Group {
	var groups []Group
	at := map[string]int{}
	for _, e := range extensions {
		if e.Group == "" {
			continue
		}
		i, ok := at[e.Group]
		if !ok {
			i = len(groups)
			at[e.Group] = i
			groups = append(groups, Group{Name: e.Group})
		}
		groups[i].Members = append(groups[i].Members, e)
	}
	return groups
}

// CheckGroups checks unique ids and at most one package of each mutually exclusive group.
func CheckGroups(extensions []*Extension) error {
	ids := map[string]bool{}
	for _, e := range extensions {
		if ids[e.ID] {
			return fail(CodeConflict, fmt.Sprintf(`"%s" was selected more than once`, e.Name), fmt.Sprintf(`"%s" 被重复选择`, e.Name))
		}
		ids[e.ID] = true
	}
	for _, g := range GroupChoices(extensions) {
		if len(g.Members) > 1 {
			names := make([]string, len(g.Members))
			for i, m := range g.Members {
				names[i] = m.Name
			}
			joined := strings.Join(names, ", ")
			return fail(CodeConflict, fmt.Sprintf(`Only one extension of the "%s" group can be installed; selected: %s`, g.Name, joined),
				fmt.Sprintf(`"%s" 组的扩展只能选一个; 当前选择了: %s`, g.Name, joined))
		}
	}
	return nil
}

// FileSHA256 is the SHA-256 of a whole file.
func FileSHA256(path string) (string, error) {
	f, err := os.Open(path)
	if err != nil {
		return "", err
	}
	defer f.Close()
	h := sha256.New()
	if _, err := io.Copy(h, f); err != nil {
		return "", err
	}
	return hex.EncodeToString(h.Sum(nil)), nil
}
