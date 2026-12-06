package extension

import (
	"archive/zip"
	"bytes"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"io"
	"os"
	"sort"
	"strconv"
	"strings"
)

// The ZIP records the reader checks itself.
const (
	endRecord     = 0x06054b50
	centralRecord = 0x02014b50
	localRecord   = 0x04034b50
	endLength     = 22
	centralLength = 46
	localLength   = 30
)

// archive is an opened package. Its central directory is read and checked here the way OpenWrt's mu300-ext
// reads it before busybox unzip takes any member out (the stricter rule where the two differ): the end
// record at the very end of the file, one disk, no ZIP64, the central directory right before the end
// record and nothing else in it, every member with a safe printable-ASCII name, a local header that repeats
// that name, stored or deflated data, and no two members' data overlapping. archive/zip then reads the
// members' data (decompression, sizes and CRC).
type archive struct {
	file    *os.File
	kind    noun
	entries []entry // the central directory's members, in its order
}

// noun is what an archive is called in its refusals: an extension package, or a bundle of them.
type noun struct{ en, zh string }

var (
	packageNoun = noun{"package", "扩展包"}
	bundleNoun  = noun{"bundle", "扩展合集"}
)

// entry is one member of the central directory.
type entry struct {
	name          string
	dir           bool
	flags, method uint16
	compressed    int64
	size          int64 // uncompressed
	mode          uint32
	offset        int64 // of the local header
	dataEnd       int64
	file          *zip.File
}

func (a *archive) Close() error { return a.file.Close() }

// unreadable is an archive that is not a ZIP file the device could read.
func (k noun) unreadable(detail string) error {
	return fail(CodeFormat, "Not a readable extension "+k.en+" ("+detail+")", "不是可读取的"+k.zh+" ("+detail+")")
}

func (k noun) inconsistent(name string) error {
	return fail(CodeFormat, "Inconsistent entry in the "+k.en+": "+name, k.zh+"内的条目不一致: "+name)
}

// quoted is a member name as the messages show it (Go quoting, so a control or non-ASCII byte is visible).
func quoted(name string) string { return strconv.Quote(name) }

// safeMember is a plain relative path of printable ASCII inside the archive: no NUL or other control
// character, no byte above 0x7e, no backslash, drive or absolute path, and no empty, "." or ".." part.
func safeMember(name string) bool {
	if name == "" || strings.HasPrefix(name, "/") {
		return false
	}
	for i := 0; i < len(name); i++ {
		if c := name[i]; c < 0x20 || c > 0x7e || c == '\\' {
			return false
		}
	}
	if len(name) >= 2 && name[1] == ':' && (name[0] >= 'A' && name[0] <= 'Z' || name[0] >= 'a' && name[0] <= 'z') {
		return false
	}
	for _, part := range strings.Split(strings.TrimRight(name, "/"), "/") {
		if part == "" || part == "." || part == ".." {
			return false
		}
	}
	return true
}

func readAt(f *os.File, offset, size int64) []byte {
	if offset < 0 || size < 0 {
		return nil
	}
	buf := make([]byte, size)
	if n, _ := f.ReadAt(buf, offset); int64(n) != size {
		return nil
	}
	return buf
}

// openArchive opens and checks the package PATH (mu300-ext's zip_members, with printable-ASCII names).
func openArchive(path string) (*archive, error) { return openKind(path, packageNoun) }

// openKind is openArchive for an archive of KIND: a bundle's members are all plain files at its top
// level, so it may hold no directory and no sub-path.
func openKind(path string, kind noun) (*archive, error) {
	info, err := os.Stat(path)
	if err != nil {
		return nil, kind.unreadable(err.Error())
	}
	if !info.Mode().IsRegular() {
		return nil, kind.unreadable("not a regular file")
	}
	f, err := os.Open(path)
	if err != nil {
		return nil, kind.unreadable(err.Error())
	}
	a := &archive{file: f, kind: kind}
	if err := a.read(info.Size()); err != nil {
		f.Close()
		return nil, err
	}
	return a, nil
}

func (a *archive) read(size int64) error {
	le := binary.LittleEndian
	unreadable := a.kind.unreadable
	if size < endLength {
		return unreadable("File is not a zip file")
	}
	tailLength := min(size, endLength+0xffff)
	tail := readAt(a.file, size-tailLength, tailLength)
	at := int64(-1)
	for p := tailLength - endLength; tail != nil && p >= 0; p-- {
		if le.Uint32(tail[p:]) == endRecord && p+endLength+int64(le.Uint16(tail[p+20:])) == tailLength {
			at = p
			break
		}
	}
	if at < 0 {
		return unreadable("File is not a zip file")
	}
	end := size - tailLength + at
	count := int64(le.Uint16(tail[at+10:]))
	cdSize, cdOffset := int64(le.Uint32(tail[at+12:])), int64(le.Uint32(tail[at+16:]))
	if le.Uint16(tail[at+4:]) != 0 || le.Uint16(tail[at+6:]) != 0 || int64(le.Uint16(tail[at+8:])) != count {
		return unreadable("multi-disk archives are not supported")
	}
	var locator []byte
	if end >= 20 {
		locator = readAt(a.file, end-20, 4)
	}
	if count == 0xffff || cdSize == 0xffffffff || cdOffset == 0xffffffff || bytes.Equal(locator, []byte("PK\x06\x07")) {
		return unreadable("ZIP64 is not supported")
	}
	if count > maxMembers {
		return fail(CodeFormat, "Too many files in the "+a.kind.en, a.kind.zh+"内的文件过多")
	}
	var cd []byte
	if cdOffset+cdSize == end {
		cd = readAt(a.file, cdOffset, cdSize)
	}
	if cd == nil {
		return unreadable("the central directory is not where the archive says")
	}
	seen := map[string]bool{}
	q := int64(0)
	for n := int64(0); n < count; n++ {
		if q+centralLength > cdSize || le.Uint32(cd[q:]) != centralRecord {
			return unreadable("bad central directory")
		}
		e := entry{flags: le.Uint16(cd[q+8:]), method: le.Uint16(cd[q+10:]), compressed: int64(le.Uint32(cd[q+20:])),
			size: int64(le.Uint32(cd[q+24:])), mode: le.Uint32(cd[q+38:]) >> 16, offset: int64(le.Uint32(cd[q+42:]))}
		nameLength, extraLength, commentLength := int64(le.Uint16(cd[q+28:])), int64(le.Uint16(cd[q+30:])), int64(le.Uint16(cd[q+32:]))
		if q+centralLength+nameLength+extraLength+commentLength > cdSize {
			return unreadable("bad central directory")
		}
		e.name = string(cd[q+centralLength : q+centralLength+nameLength])
		q += centralLength + nameLength + extraLength + commentLength
		if err := a.check(&e, seen); err != nil {
			return err
		}
		a.entries = append(a.entries, e)
	}
	if q != cdSize {
		return unreadable("bad central directory")
	}
	byOffset := append([]entry(nil), a.entries...)
	sort.SliceStable(byOffset, func(i, j int) bool { return byOffset[i].offset < byOffset[j].offset })
	limit := int64(0)
	for _, e := range byOffset {
		if e.offset < limit || e.dataEnd > cdOffset {
			return a.kind.inconsistent(e.name)
		}
		limit = e.dataEnd
	}
	for _, e := range a.entries {
		if e.dir && !(strings.TrimRight(e.name, "/") == strings.TrimRight(LicenseDir, "/") || strings.HasPrefix(e.name, LicenseDir)) {
			return fail(CodeFormat, "Unexpected directory in the "+a.kind.en+": "+e.name, a.kind.zh+"内有不允许的目录: "+e.name)
		}
	}
	// the data: archive/zip sees the same central directory (it lies right before the end record)
	r, err := zip.NewReader(a.file, size)
	if err != nil {
		return unreadable(err.Error())
	}
	if len(r.File) != len(a.entries) {
		return unreadable("bad central directory")
	}
	for i := range a.entries {
		if r.File[i].Name != a.entries[i].name {
			return unreadable("bad central directory")
		}
		a.entries[i].file = r.File[i]
	}
	return nil
}

// check is one central-directory member's checks, in mu300-ext's order.
func (a *archive) check(e *entry, seen map[string]bool) error {
	name, k := e.name, a.kind
	if !safeMember(name) {
		return fail(CodeFormat, "Unsafe path in the "+k.en+": "+quoted(name), k.zh+"内含不安全的路径: "+quoted(name))
	}
	if k == bundleNoun && strings.Contains(name, "/") {
		return fail(CodeFormat, "Unexpected entry in the bundle: "+quoted(name), "扩展合集内不允许目录或子路径: "+quoted(name))
	}
	key := strings.ToLower(strings.TrimRight(name, "/"))
	if seen[key] {
		return fail(CodeFormat, "Duplicate entry in the "+k.en+": "+name, k.zh+"内有重复条目: "+name)
	}
	seen[key] = true
	if e.flags&0x1 != 0 {
		return fail(CodeFormat, "Encrypted entry in the "+k.en+": "+name, k.zh+"内有加密条目: "+name)
	}
	kind := e.mode & 0o170000
	if e.mode != 0 && (kind == 0o120000 || kind == 0o020000 || kind == 0o060000 || kind == 0o010000 || kind == 0o140000) {
		return fail(CodeFormat, "Special file in the "+k.en+": "+name, k.zh+"内有符号链接或设备文件: "+name)
	}
	// busybox unzip, which takes the members out on the device, knows stored and deflated data only
	if e.method != zip.Store && e.method != zip.Deflate {
		return fail(CodeFormat, "Unsupported compression in the "+k.en+": "+name, k.zh+"内的压缩方式不受支持: "+name)
	}
	e.dir = strings.HasSuffix(name, "/")
	le := binary.LittleEndian
	local := readAt(a.file, e.offset, localLength)
	if local == nil || le.Uint32(local) != localRecord {
		return k.inconsistent(name)
	}
	localName := readAt(a.file, e.offset+localLength, int64(le.Uint16(local[26:])))
	if localName == nil || string(localName) != name || e.method == zip.Store && e.compressed != e.size {
		return k.inconsistent(name)
	}
	e.dataEnd = e.offset + localLength + int64(le.Uint16(local[26:])) + int64(le.Uint16(local[28:])) + e.compressed
	return nil
}

// files are the archive's files by name and their names in central-directory order (directories left out).
func (a *archive) files() (map[string]*entry, []string) {
	files := map[string]*entry{}
	var order []string
	for i := range a.entries {
		if e := &a.entries[i]; !e.dir {
			files[e.name] = e
			order = append(order, e.name)
		}
	}
	return files, order
}

// cannotUnpack is a member whose data archive/zip refuses (bad deflate data, a size or CRC that differs).
func (k noun) cannotUnpack(name string, err error) error {
	return fail(CodeFormat, "Cannot unpack "+name+" from the "+k.en+" ("+err.Error()+")",
		"无法从"+k.zh+"解出 "+name+" ("+err.Error()+")")
}

// readLimited is a member's data, refused when the member is larger than LIMIT.
func (a *archive) readLimited(e *entry, limit int64) ([]byte, error) {
	if e.size > limit {
		return nil, fail(CodeFormat, "Archive member is too large: "+e.name, "压缩包内的文件过大: "+e.name)
	}
	r, err := e.file.Open()
	if err != nil {
		return nil, a.kind.cannotUnpack(e.name, err)
	}
	defer r.Close()
	data, err := io.ReadAll(r)
	if err != nil {
		return nil, a.kind.cannotUnpack(e.name, err)
	}
	return data, nil
}

// digest is the SHA-256 of a member's data.
func (a *archive) digest(e *entry) (string, error) {
	r, err := e.file.Open()
	if err != nil {
		return "", a.kind.cannotUnpack(e.name, err)
	}
	defer r.Close()
	h := sha256.New()
	if _, err := io.Copy(h, r); err != nil {
		return "", a.kind.cannotUnpack(e.name, err)
	}
	return hex.EncodeToString(h.Sum(nil)), nil
}
