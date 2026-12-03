// Package bundle reads Fusion universal bundles of format 2: every file and root filesystem segment is
// stored once as components/<sha256>, and fusion-bundle.json lists, for each product, the files of its
// installer directory and the parts that join into its root filesystem archive.
//
// It ports installer/backend/fusion_components.py and must decide every catalog the same way: the same
// structural checks in the same order, the same path rules and the same messages. The vectors in
// testdata/ are decided by that Python module.
package bundle

import (
	"archive/zip"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"strings"

	"golang.org/x/text/cases"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pyjson"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pystr"
)

const (
	Format       = 2
	CatalogName  = "fusion-bundle.json"
	RootFS       = "payload/mu300-openwrt.tar.gz"
	maxComponent = 16 << 30
	maxProduct   = 64 << 30
	maxFiles     = 100000
	block        = 1 << 20
)

// Profiles are the products a bundle carries.
var Profiles = []string{"mu300", "u30pro", "f50pro"}

var (
	shaRE    = regexp.MustCompile(`^[0-9a-f]{64}$`)
	commitRE = regexp.MustCompile(`^[0-9a-f]{40}$`)
	// Windows device names, also with the superscript digits Windows accepts (U+00B9, U+00B2, U+00B3)
	windowsDevice = regexp.MustCompile(`(?i)^(?:con|conin\$|conout\$|prn|aux|nul|(?:com|lpt)[1-9\x{b9}\x{b2}\x{b3}])$`)
	fold          = cases.Fold()
)

// Error is a refusal; Message is the text the Python module raises.
type Error struct{ Message string }

func (e *Error) Error() string { return e.Message }

func fail(format string, args ...any) error { return &Error{Message: fmt.Sprintf(format, args...)} }

// repr renders a JSON value the way Python's %r shows it in the messages.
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
		return string(t)
	}
	return fmt.Sprintf("%v", v)
}

// SafePath checks a bundle path: relative POSIX, harmless on Windows, macOS and Linux. It returns the
// path's parts (none for ".", which pathlib accepts as the directory itself).
func SafePath(v any) ([]string, error) {
	bad := func() ([]string, error) { return nil, fail("Unsafe path in Fusion bundle: %s", repr(v)) }
	name, ok := v.(string)
	if !ok || name == "" || strings.Contains(name, `\`) || strings.HasPrefix(name, "/") {
		return bad()
	}
	for _, r := range name {
		if r < 32 {
			return bad()
		}
	}
	if name == "." {
		return []string{}, nil
	}
	parts := strings.Split(name, "/")
	for _, p := range parts { // PurePosixPath(name).as_posix() != name: empty or "." parts
		if p == "" || p == "." {
			return bad()
		}
	}
	for _, p := range parts {
		stem, _, _ := strings.Cut(p, ".")
		if p == ".." || strings.HasSuffix(p, " ") || strings.HasSuffix(p, ".") ||
			strings.ContainsAny(p, `:"<>|?*`) || windowsDevice.MatchString(strings.TrimRight(stem, " ")) {
			return bad()
		}
	}
	return parts, nil
}

// File is one file of a product's installer directory.
type File struct {
	Path   string
	SHA256 string
	Mode   os.FileMode
}

// Product is one product of the catalog.
type Product struct {
	KernelRelease, ImageVersion string
	Files                       []File
	RootFSSHA256                string
	RootFSBytes                 int64
	RootFSParts                 []string
	raw                         *pyjson.Object
}

// Catalog is a checked format 2 catalog.
type Catalog struct {
	Version, SourceCommit string
	Components            map[string]int64
	Products              map[string]*Product
	raw                   *pyjson.Object
}

func obj(v any) (*pyjson.Object, bool) { o, ok := v.(*pyjson.Object); return o, ok }

func get(o *pyjson.Object, key string) any { v, _ := o.Get(key); return v }

func nonEmptyString(v any) bool { s, ok := v.(string); return ok && s != "" }

// CheckCatalog validates a decoded catalog (pyjson.Decode) and returns it in typed form.
func CheckCatalog(v any) (*Catalog, error) {
	root, ok := obj(v)
	if !ok || !pyjson.Equals(get(root, "format"), Format) {
		return nil, fail("Not a Fusion bundle of format %d", Format)
	}
	version, vok := get(root, "version").(string)
	commit, cok := get(root, "source_commit").(string)
	if _, present := root.Get("source_commit"); !present {
		commit, cok = "", true
	}
	if !vok || !cok || !commitRE.MatchString(commit) {
		return nil, fail("Invalid Fusion bundle identity")
	}
	c := &Catalog{Version: version, SourceCommit: commit, Components: map[string]int64{},
		Products: map[string]*Product{}, raw: root}
	comps, ok := obj(get(root, "components"))
	if !ok {
		return nil, fail("Invalid Fusion component list")
	}
	for _, k := range comps.Keys {
		entry, ok := obj(comps.Values[k])
		if !shaRE.MatchString(k) || !ok {
			return nil, fail("Invalid Fusion component list")
		}
		size, fits := pyjson.Int(get(entry, "bytes"))
		if !fits || size < 0 || size > maxComponent {
			return nil, fail("Invalid Fusion component list")
		}
		c.Components[k] = size
	}
	payloads, ok := obj(get(root, "payloads"))
	if !ok || len(payloads.Keys) != len(Profiles) || !sameSet(payloads.Keys, Profiles) {
		return nil, fail("A Fusion bundle carries exactly the products %s", strings.Join(Profiles, ", "))
	}
	for _, profile := range payloads.Keys {
		p, err := checkProduct(c, profile, payloads.Values[profile])
		if err != nil {
			return nil, err
		}
		c.Products[profile] = p
	}
	return c, nil
}

func sameSet(a, b []string) bool {
	seen := map[string]bool{}
	for _, x := range a {
		seen[x] = true
	}
	for _, x := range b {
		if !seen[x] {
			return false
		}
	}
	return len(seen) == len(b)
}

func checkProduct(c *Catalog, profile string, v any) (*Product, error) {
	row, ok := obj(v)
	if !ok {
		return nil, fail("%s: invalid release identity", profile) // Python: AttributeError
	}
	if !nonEmptyString(get(row, "kernel_release")) || !nonEmptyString(get(row, "image_version")) {
		return nil, fail("%s: invalid release identity", profile)
	}
	files, fok := get(row, "files").([]any)
	rootfs, rok := obj(get(row, "rootfs"))
	if !fok || len(files) == 0 || len(files) > maxFiles || !rok {
		return nil, fail("%s: invalid file list", profile)
	}
	p := &Product{KernelRelease: get(row, "kernel_release").(string),
		ImageVersion: get(row, "image_version").(string), raw: row}
	seen := map[string]bool{}
	entries := append(append([]any(nil), files...), rootfsEntry(rootfs))
	for _, e := range entries {
		entry, ok := obj(e)
		if !ok || !(pyjson.Equals(get(entry, "mode"), 0o644) || pyjson.Equals(get(entry, "mode"), 0o755)) {
			return nil, fail("%s: invalid file entry", profile)
		}
		path := get(entry, "path")
		parts, err := SafePath(path)
		if err != nil {
			return nil, err
		}
		key := fold.String(strings.Join(parts, "/"))
		if len(parts) == 0 {
			key = "."
		}
		if seen[key] {
			return nil, fail("%s: duplicate path %s", profile, path.(string))
		}
		seen[key] = true
	}
	var total int64
	for _, e := range files {
		entry, _ := obj(e)
		sha, _ := get(entry, "sha256").(string)
		size, known := c.Components[sha]
		if _, isString := get(entry, "sha256").(string); !isString || !known {
			return nil, fail("%s: unknown component for %s", profile, get(entry, "path").(string))
		}
		total += size
		mode := os.FileMode(0o644)
		if pyjson.Equals(get(entry, "mode"), 0o755) {
			mode = 0o755
		}
		p.Files = append(p.Files, File{Path: get(entry, "path").(string), SHA256: sha, Mode: mode})
	}
	sha, sok := get(rootfs, "sha256").(string)
	if _, present := rootfs.Get("sha256"); !present {
		sha, sok = "", true
	}
	size, sizeOK := pyjson.Int(get(rootfs, "bytes"))
	parts, pok := get(rootfs, "parts").([]any)
	invalid := fail("%s: invalid root filesystem segments", profile)
	if !sok || !shaRE.MatchString(sha) || !pyjson.IsInt(get(rootfs, "bytes")) || !pok || len(parts) == 0 {
		return nil, invalid
	}
	var sum int64
	for _, part := range parts {
		name, ok := part.(string)
		partSize, known := c.Components[name]
		if !ok || !known {
			return nil, invalid
		}
		sum += partSize
		p.RootFSParts = append(p.RootFSParts, name)
	}
	if !sizeOK || sum != size {
		return nil, invalid
	}
	p.RootFSSHA256, p.RootFSBytes = sha, size
	if !seen[fold.String(RootFS)] || total+size > maxProduct {
		return nil, fail("%s: invalid or oversized installer", profile)
	}
	return p, nil
}

// rootfsEntry is dict(rootfs, path=ROOTFS, mode=0o644).
func rootfsEntry(rootfs *pyjson.Object) *pyjson.Object {
	o := &pyjson.Object{Keys: append([]string(nil), rootfs.Keys...), Values: map[string]any{}}
	for k, v := range rootfs.Values {
		o.Values[k] = v
	}
	for k, v := range map[string]any{"path": RootFS, "mode": json.Number("420")} {
		if _, seen := o.Values[k]; !seen {
			o.Keys = append(o.Keys, k)
		}
		o.Values[k] = v
	}
	return o
}

// ParseCatalog decodes and checks fusion-bundle.json.
func ParseCatalog(data []byte) (*Catalog, error) {
	v, err := pyjson.Decode(data)
	if err != nil {
		return nil, fmt.Errorf("fusion-bundle.json: %w", err)
	}
	return CheckCatalog(v)
}

// Identity is a stable name for a product's composed installer: the SHA-256 of
// json.dumps({'files': ..., 'rootfs': ...}, sort_keys=True, separators=(',', ':')).
func (c *Catalog) Identity(profile string) (string, error) {
	p, ok := c.Products[profile]
	if !ok {
		return "", fail("Unknown product %s", profile)
	}
	text, err := pyjson.Dumps(&pyjson.Object{Keys: []string{"files", "rootfs"},
		Values: map[string]any{"files": get(p.raw, "files"), "rootfs": get(p.raw, "rootfs")}})
	if err != nil {
		return "", err
	}
	sum := sha256.Sum256([]byte(text))
	return hex.EncodeToString(sum[:]), nil
}

// Updater is the device updater the bundle carries under fusion-update/ for an update over SSH, as the
// signed catalog lists it (file name -> SHA-256); false when the catalog has no well-formed list (a bundle
// made before the list existed).
func (c *Catalog) Updater() (map[string]string, bool) {
	o, ok := obj(get(c.raw, "updater"))
	if !ok {
		return nil, false
	}
	out := map[string]string{}
	for _, k := range o.Keys {
		v, ok := o.Values[k].(string)
		if !ok || !shaRE.MatchString(v) {
			return nil, false
		}
		out[k] = v
	}
	return out, true
}

// Opener opens a bundle member for reading and refuses one larger than limit.
type Opener func(name string, limit int64) (io.ReadCloser, error)

// DirOpener reads the members of an extracted bundle.
func DirOpener(root string) Opener {
	return func(name string, limit int64) (io.ReadCloser, error) {
		parts, err := SafePath(name)
		if err != nil {
			return nil, err
		}
		path := filepath.Join(append([]string{root}, parts...)...)
		info, err := os.Stat(path)
		if err != nil {
			return nil, err
		}
		if info.Size() > limit {
			return nil, fail("Bundle member is too large: %s", name)
		}
		return os.Open(path)
	}
}

// ZipOpener reads the members of a bundle ZIP.
func ZipOpener(r *zip.Reader) Opener {
	return func(name string, limit int64) (io.ReadCloser, error) {
		for _, f := range r.File {
			if f.Name == name {
				if f.UncompressedSize64 > uint64(limit) {
					return nil, fail("Bundle member is too large: %s", name)
				}
				return f.Open()
			}
		}
		return nil, fail("Bundle member is missing: %s", name)
	}
}

// LoadCatalog reads and checks the catalog through open.
func LoadCatalog(open Opener) (*Catalog, error) {
	r, err := open(CatalogName, 16<<20)
	if err != nil {
		return nil, err
	}
	defer r.Close()
	data, err := io.ReadAll(io.LimitReader(r, 16<<20+1))
	if err != nil {
		return nil, err
	}
	return ParseCatalog(data)
}

// copyComponent appends one component to target, checking its size and hash (and feeding whole).
func copyComponent(open Opener, sha string, size int64, target io.Writer, whole io.Writer) error {
	r, err := open("components/"+sha, size)
	if err != nil {
		return err
	}
	defer r.Close()
	digest := sha256.New()
	var total int64
	buf := make([]byte, block)
	for {
		n, err := r.Read(buf)
		if n > 0 {
			total += int64(n)
			if total > size {
				return fail("Fusion component exceeds its declared size: %s", sha)
			}
			digest.Write(buf[:n])
			if whole != nil {
				whole.Write(buf[:n])
			}
			if _, werr := target.Write(buf[:n]); werr != nil {
				return werr
			}
		}
		if err == io.EOF {
			break
		}
		if err != nil {
			return err
		}
	}
	if total != size || hex.EncodeToString(digest.Sum(nil)) != sha {
		return fail("Fusion component checksum mismatch: %s", sha)
	}
	return nil
}

// Compose writes profile's installer directory under staging (an existing, empty directory).
func (c *Catalog) Compose(open Opener, profile, staging string) error {
	p, ok := c.Products[profile]
	if !ok {
		return fail("Unknown product %s", profile)
	}
	create := func(rel string) (*os.File, string, error) {
		parts, err := SafePath(rel)
		if err != nil {
			return nil, "", err
		}
		path := filepath.Join(append([]string{staging}, parts...)...)
		if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
			return nil, "", err
		}
		f, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o644)
		return f, path, err
	}
	for _, file := range p.Files {
		f, path, err := create(file.Path)
		if err != nil {
			return err
		}
		err = copyComponent(open, file.SHA256, c.Components[file.SHA256], f, nil)
		if cerr := f.Close(); err == nil {
			err = cerr
		}
		if err != nil {
			return err
		}
		if err := os.Chmod(path, file.Mode); err != nil {
			return err
		}
	}
	f, path, err := create(RootFS)
	if err != nil {
		return err
	}
	whole := sha256.New()
	for _, part := range p.RootFSParts {
		if err = copyComponent(open, part, c.Components[part], f, whole); err != nil {
			break
		}
	}
	if cerr := f.Close(); err == nil {
		err = cerr
	}
	if err != nil {
		return err
	}
	if hex.EncodeToString(whole.Sum(nil)) != p.RootFSSHA256 {
		return fail("%s: root filesystem archive does not match the catalog", profile)
	}
	return os.Chmod(path, 0o644)
}
