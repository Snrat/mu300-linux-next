// Package extension reads, validates and matches extension packages (*.fusion-ext.zip), as
// installer/backend/extension.py does: the format is docs/EXTENSIONS.zh-CN.md. Nothing here installs a
// package or writes anywhere; everything read from the archive is untrusted. The manifest is validated
// field by field, every listed APK must be present with the listed SHA-256 and size, and the archive may
// hold nothing else but the manifest, its signature and an optional LICENSES/ directory.
//
// The checks run in Python's order, so a package with several faults is refused for the same one. The
// archive is read as Python's zipfile reads it: a member name without the UTF-8 flag is CP437, a name
// ends at its first NUL byte, and a member that is opened must have a local header with the same name.
package extension

import (
	"archive/zip"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"math"
	"math/big"
	"os"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pyjson"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pystr"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/sig"
	"golang.org/x/text/encoding/charmap"
)

// The package format (extension.py).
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
)

// The error codes (ExtensionError.code): stable for programs, the message is for people.
const (
	CodeFormat       = "format"
	CodeIntegrity    = "integrity"
	CodeIncompatible = "incompatible"
	CodeConflict     = "conflict"
	CodeOrigin       = "origin"
)

// Error is an ExtensionError: Code says which kind, Message is the bilingual text Python gives.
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

// safeMember is _safe_member: a plain relative path inside the archive.
func safeMember(name string) bool {
	if name == "" || strings.ContainsAny(name, "\x00\\") || strings.HasPrefix(name, "/") {
		return false
	}
	if len(name) >= 2 && name[1] == ':' && (name[0] >= 'A' && name[0] <= 'Z' || name[0] >= 'a' && name[0] <= 'z') {
		return false
	}
	for _, r := range name {
		if r < 32 || r == 127 {
			return false
		}
	}
	for _, part := range strings.Split(strings.TrimRight(name, "/"), "/") {
		if part == "" || part == "." || part == ".." {
			return false
		}
	}
	return true
}

// archive is an opened package: its members as zipfile names them, in central-directory order.
type archive struct {
	file    *os.File
	size    int64
	reader  *zip.Reader
	members []member
}

type member struct {
	name     string // the name after zipfile's sanitising (cut at a NUL byte)
	original string // the decoded central-directory name, which the local header must repeat
	file     *zip.File
}

func (a *archive) Close() error { return a.file.Close() }

// decodeName is how zipfile decodes a member name: UTF-8 with the flag, CP437 without it.
func decodeName(raw string, flags uint16) (string, error) {
	if flags&0x800 != 0 {
		if !utf8.ValidString(raw) {
			return "", fmt.Errorf("'utf-8' codec can't decode the member name %s", pystr.Repr(adb.Decode([]byte(raw))))
		}
		return raw, nil
	}
	return charmap.CodePage437.NewDecoder().String(raw)
}

// openArchive is zipfile.ZipFile(path); an error is the text Python's exception would carry.
func openArchive(path string) (*archive, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	info, err := f.Stat()
	if err == nil && info.IsDir() {
		err = fmt.Errorf("[Errno 21] Is a directory: %s", pystr.Repr(path))
	}
	if err != nil {
		f.Close()
		return nil, err
	}
	r, err := zip.NewReader(f, info.Size())
	if err != nil {
		f.Close()
		return nil, err
	}
	a := &archive{file: f, size: info.Size(), reader: r}
	for _, zf := range r.File {
		name, err := decodeName(zf.Name, zf.Flags)
		if err != nil {
			f.Close()
			return nil, &unreadable{err}
		}
		kept := name
		if i := strings.IndexByte(kept, 0); i >= 0 {
			kept = kept[:i]
		}
		a.members = append(a.members, member{name: kept, original: name, file: zf})
	}
	return a, nil
}

// unreadable is an error Python raises from outside extension.py (zipfile, zlib, the codecs): the
// package is refused, but not with an ExtensionError.
type unreadable struct{ err error }

func (u *unreadable) Error() string { return u.err.Error() }

// checkLocalHeader is what zipfile.open checks before reading a member: a local file header whose name
// is the central directory's. archive/zip found the member's data from that header; the header is the
// one that ends exactly there.
func (a *archive) checkLocalHeader(m member) error {
	data, err := m.file.DataOffset()
	if err != nil {
		return &unreadable{err}
	}
	window := int64(30 + 2*65535)
	start := data - window
	if start < 0 {
		start = 0
	}
	buf := make([]byte, data-start)
	if _, err := a.file.ReadAt(buf, start); err != nil {
		return &unreadable{err}
	}
	for at := len(buf) - 30; at >= 0; at-- {
		if binary.LittleEndian.Uint32(buf[at:]) != 0x04034b50 {
			continue
		}
		nameLength := int(binary.LittleEndian.Uint16(buf[at+26:]))
		extraLength := int(binary.LittleEndian.Uint16(buf[at+28:]))
		if at+30+nameLength+extraLength != len(buf) {
			continue
		}
		raw := string(buf[at+30 : at+30+nameLength])
		local, err := decodeName(raw, binary.LittleEndian.Uint16(buf[at+6:]))
		if err != nil {
			return &unreadable{err}
		}
		if local != m.original {
			return &unreadable{fmt.Errorf("File name in directory %s and header %s differ.", pystr.Repr(m.original), pystr.Repr(local))}
		}
		return nil
	}
	return &unreadable{fmt.Errorf("Bad magic number for file header")}
}

// open is archive.open(info) with its header check.
func (a *archive) open(m member) (io.ReadCloser, error) {
	if err := a.checkLocalHeader(m); err != nil {
		return nil, err
	}
	r, err := m.file.Open()
	if err != nil {
		return nil, &unreadable{err}
	}
	return r, nil
}

// readLimited is _read_limited: a member, refusing more bytes than announced or LIMIT.
func (a *archive) readLimited(m member, limit int64) ([]byte, error) {
	tooLarge := fail(CodeFormat, "Archive member is too large: "+m.name, "压缩包内的文件过大: "+m.name)
	if int64(m.file.UncompressedSize64) > limit || m.file.UncompressedSize64 > 1<<62 {
		return nil, tooLarge
	}
	r, err := a.open(m)
	if err != nil {
		return nil, err
	}
	defer r.Close()
	data, err := io.ReadAll(io.LimitReader(r, limit+1))
	if int64(len(data)) > limit {
		return nil, tooLarge
	}
	if err != nil {
		return nil, &unreadable{err}
	}
	return data, nil
}

// digest is _digest: the SHA-256 of a member and how many bytes were read (at most one past EXPECTED).
func (a *archive) digest(m member, expected int64) (string, int64, error) {
	r, err := a.open(m)
	if err != nil {
		return "", 0, err
	}
	defer r.Close()
	h := sha256.New()
	count, err := io.Copy(h, io.LimitReader(r, expected+1))
	if count > expected {
		return "", count, nil // more data than announced: refused for its digest, as Python does
	}
	if err != nil {
		return "", count, &unreadable{err}
	}
	return hex.EncodeToString(h.Sum(nil)), count, nil
}

// validateMembers is _validate_members: the files of the archive by name (directories only under LICENSES/).
func (a *archive) validateMembers() (map[string]member, []string, error) {
	if len(a.members) > maxMembers {
		return nil, nil, fail(CodeFormat, "Too many files in the package", "扩展包内的文件过多")
	}
	seen := map[string]bool{}
	lower := map[string]bool{}
	files := map[string]member{}
	var order []string
	for _, m := range a.members {
		name := m.name
		if !safeMember(name) {
			return nil, nil, fail(CodeFormat, "Unsafe path in the package: "+pystr.Repr(name), "扩展包内含不安全的路径: "+pystr.Repr(name))
		}
		key := strings.TrimRight(name, "/")
		if seen[key] || lower[strings.ToLower(key)] {
			return nil, nil, fail(CodeFormat, "Duplicate entry in the package: "+name, "扩展包内有重复条目: "+name)
		}
		seen[key], lower[strings.ToLower(key)] = true, true
		if m.file.Flags&0x1 != 0 {
			return nil, nil, fail(CodeFormat, "Encrypted entry in the package: "+name, "扩展包内有加密条目: "+name)
		}
		mode := m.file.ExternalAttrs >> 16
		switch mode & 0o170000 {
		case 0o120000, 0o020000, 0o060000, 0o010000, 0o140000:
			if mode != 0 {
				return nil, nil, fail(CodeFormat, "Special file in the package: "+name, "扩展包内有符号链接或设备文件: "+name)
			}
		}
		// OpenWrt's mu300-ext unpacks with busybox unzip: stored and deflated members only
		if m.file.Method != zip.Store && m.file.Method != zip.Deflate {
			return nil, nil, fail(CodeFormat, "Unsupported compression in the package: "+name, "扩展包内的压缩方式不受支持: "+name)
		}
		if strings.HasSuffix(name, "/") {
			if !(key == strings.TrimRight(LicenseDir, "/") || strings.HasPrefix(key, LicenseDir)) {
				return nil, nil, fail(CodeFormat, "Unexpected directory in the package: "+name, "扩展包内有不允许的目录: "+name)
			}
			continue
		}
		if _, present := files[name]; !present {
			order = append(order, name)
		}
		files[name] = m
	}
	return files, order, nil
}

// Load validates a .fusion-ext.zip (load_extension). A refusal is an *Error; an error Python raises from
// zipfile or its codecs is another error.
func Load(path string) (*Extension, error) {
	a, err := openArchive(path)
	if err != nil {
		if u, ok := err.(*unreadable); ok {
			return nil, u
		}
		return nil, fail(CodeFormat, "Not a readable extension package ("+err.Error()+")", "不是可读取的扩展包 ("+err.Error()+")")
	}
	defer a.Close()
	files, order, err := a.validateMembers()
	if err != nil {
		return nil, err
	}
	m, present := files[Manifest]
	if !present {
		return nil, fail(CodeFormat, "The package has no "+Manifest, "扩展包缺少 "+Manifest)
	}
	raw, err := a.readLimited(m, maxManifestBytes)
	if err != nil {
		return nil, err
	}
	if !utf8.Valid(raw) {
		return nil, fail(CodeFormat, "The manifest is not valid JSON ('utf-8' codec can't decode it)",
			"清单不是有效的 JSON ('utf-8' codec can't decode it)")
	}
	manifest, err := pyjson.Decode(raw)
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

// text is _string: a non-blank string of at most LIMIT characters without NUL, matching PATTERN; with
// OPTIONAL a missing or null value is "" and present false.
func text(o *pyjson.Object, key string, pattern *regexp.Regexp, limit int, optional bool) (string, bool, error) {
	value, _ := o.Get(key)
	if value == nil && optional {
		return "", false, nil
	}
	s, ok := value.(string)
	if !ok || strings.TrimSpace(s) == "" || utf8.RuneCountInString(s) > limit || strings.Contains(s, "\x00") {
		return "", false, fail(CodeFormat, fmt.Sprintf(`Manifest field "%s" is missing or invalid`, key),
			fmt.Sprintf(`清单字段 "%s" 缺失或无效`, key))
	}
	if pattern != nil && !pattern.MatchString(s) {
		return "", false, fail(CodeFormat, fmt.Sprintf(`Manifest field "%s" has an unacceptable value`, key),
			fmt.Sprintf(`清单字段 "%s" 的值不符合要求`, key))
	}
	return s, true, nil
}

// textList is _string_list: unique strings matching PATTERN, between MINIMUM and MAXIMUM of them.
func textList(o *pyjson.Object, key string, pattern *regexp.Regexp, minimum, maximum int) ([]string, error) {
	value, _ := o.Get(key)
	list, ok := value.([]any)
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

// repr is Python's repr() of a decoded JSON value, for the messages that name one.
func repr(v any) string {
	switch t := v.(type) {
	case nil:
		return "None"
	case bool:
		if t {
			return "True"
		}
		return "False"
	case string:
		return pystr.Repr(t)
	case json.Number:
		if pyjson.IsInt(t) {
			if n, ok := new(big.Int).SetString(string(t), 10); ok {
				return n.String() // an int of any size; -0 is 0
			}
			return string(t)
		}
		f, err := strconv.ParseFloat(string(t), 64)
		if err != nil {
			return string(t)
		}
		// float.__repr__: the shortest digits, positional from 1e-4 to below 1e16, else scientific
		if exp := math.Floor(math.Log10(math.Abs(f))); f == 0 || exp >= -4 && exp < 16 {
			s := strconv.FormatFloat(f, 'f', -1, 64)
			if !strings.Contains(s, ".") {
				s += ".0"
			}
			return s
		}
		return strconv.FormatFloat(f, 'e', -1, 64)
	case []any:
		parts := make([]string, len(t))
		for i, item := range t {
			parts[i] = repr(item)
		}
		return "[" + strings.Join(parts, ", ") + "]"
	case *pyjson.Object:
		parts := make([]string, len(t.Keys))
		for i, key := range t.Keys {
			parts[i] = pystr.Repr(key) + ": " + repr(t.Values[key])
		}
		return "{" + strings.Join(parts, ", ") + "}"
	default:
		return fmt.Sprint(v)
	}
}

// isInt is type(v) is int: an integer JSON number, not a boolean or a float.
func isInt(v any) (int64, bool) {
	if _, b := v.(bool); b {
		return 0, false
	}
	return pyjson.Int(v)
}

// parseManifest is _parse_manifest, its checks in the same order.
func parseManifest(manifest any, path, manifestSHA256 string) (*Extension, error) {
	o, ok := manifest.(*pyjson.Object)
	if !ok {
		return nil, fail(CodeFormat, "The manifest must be a JSON object", "清单必须是 JSON 对象")
	}
	format, _ := o.Get("format")
	if n, ok := isInt(format); !ok || n != Format {
		return nil, fail(CodeFormat, fmt.Sprintf("Unsupported package format %s (this installer reads format %d)", repr(format), Format),
			fmt.Sprintf("不支持的扩展包格式 %s (本安装器只读取格式 %d)", repr(format), Format))
	}
	id, _, err := text(o, "id", idPattern, 32, false)
	if err != nil {
		return nil, err
	}
	group, _, err := text(o, "group", idPattern, 32, true)
	if err != nil {
		return nil, err
	}
	value, _ := o.Get("packages")
	packages, ok := value.([]any)
	if !ok || len(packages) < 1 || len(packages) > maxPackages {
		return nil, fail(CodeFormat, `Manifest field "packages" must list the APK files`, `清单字段 "packages" 必须列出 APK 文件`)
	}
	var rows []Package
	names := map[string]bool{}
	var total int64
	for _, entry := range packages {
		e, ok := entry.(*pyjson.Object)
		if !ok {
			return nil, fail(CodeFormat, `Manifest "packages" entries must be objects`, `清单 "packages" 的条目必须是对象`)
		}
		fileValue, _ := e.Get("file")
		name, isText := fileValue.(string)
		if !isText || !strings.HasPrefix(name, APKDir) || !apkNamePattern.MatchString(name[len(APKDir):]) || !safeMember(name) {
			return nil, fail(CodeFormat, fmt.Sprintf("Package file %s must be an .apk directly under apk/", repr(fileValue)),
				fmt.Sprintf("软件包文件 %s 必须是 apk/ 目录下的 .apk", repr(fileValue)))
		}
		digestValue, _ := e.Get("sha256")
		digest, isText := digestValue.(string)
		if !isText || !sha256Pattern.MatchString(digest) {
			return nil, fail(CodeFormat, "Package "+name+" has an invalid sha256", "软件包 "+name+" 的 sha256 无效")
		}
		sizeValue, _ := e.Get("bytes")
		size, isNumber := isInt(sizeValue)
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
	value, _ = o.Get("sources")
	sources, ok := value.([]any)
	if !ok || len(sources) == 0 {
		return nil, fail(CodeFormat, `Manifest field "sources" must record where each component came from`,
			`清单字段 "sources" 必须记录每个组件的来源`)
	}
	var kept []map[string]any
	for _, entry := range sources {
		e, ok := entry.(*pyjson.Object)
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
		if digest, isText := e.Values["sha256"].(string); isText {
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
	return ext, nil
}

// verifyFiles is _verify_files: nothing unlisted, every listed APK present with its size and SHA-256.
func (a *archive) verifyFiles(files map[string]member, order []string, ext *Extension) error {
	listed := map[string]Package{}
	for _, p := range ext.Packages {
		listed[p.File] = p
	}
	for _, name := range order {
		if _, ok := listed[name]; name == Manifest || ok {
			continue
		}
		size := files[name].file.UncompressedSize64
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
		if int64(m.file.UncompressedSize64) != p.Bytes || m.file.UncompressedSize64 > 1<<62 {
			return fail(CodeIntegrity, "Size of "+p.File+" differs from the manifest", p.File+" 的大小与清单不一致")
		}
		digest, count, err := a.digest(m, p.Bytes)
		if err != nil {
			return err
		}
		if count != p.Bytes || digest != p.SHA256 {
			return fail(CodeIntegrity, "SHA-256 of "+p.File+" differs from the manifest", p.File+" 的 SHA-256 与清单不一致")
		}
	}
	return nil
}

// CheckOrigin is check_origin: the principal that signed the package's manifest, or "" for an unsigned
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
		if u, ok := err.(*unreadable); ok {
			return "", u
		}
		return "", &unreadable{err}
	}
	defer a.Close()
	files, _, err := a.validateMembers()
	if err != nil {
		return "", err
	}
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

// CheckCompatibility is check_compatibility: an *Error naming the first mismatch with the payload's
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

// Group is one mutually exclusive group and its members in the given order.
type Group struct {
	Name    string
	Members []*Extension
}

// GroupChoices is group_choices: the grouped packages by group, in order of first appearance.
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

// CheckGroups is check_groups: unique ids and at most one package of each mutually exclusive group.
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

// FileSHA256 is the SHA-256 of a whole file (desktop/installer.py's digest).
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
