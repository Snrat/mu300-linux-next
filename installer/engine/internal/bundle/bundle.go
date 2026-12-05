// Package bundle reads Fusion universal bundles of format 2: every file and root filesystem segment is
// stored once as components/<sha256>, and fusion-bundle.json lists, for each product, the files of its
// installer directory and the parts that join into its root filesystem archive.
//
// The catalog is decoded strictly (internal/strictjson: no key twice) and checked in a fixed order: the
// format, the identity, the components, the product set, then each product in the order of Profiles. The
// numbers that count (the format, every size and mode) must be whole numbers. The release tooling writes
// the catalog with installer/backend/fusion_components.py, which reads it more loosely, so a catalog this
// package accepts is accepted there too.
package bundle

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

	"golang.org/x/text/cases"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/canon"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/strictjson"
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

// Profiles are the products a bundle carries, in the order they are checked.
var Profiles = []string{"mu300", "u30pro", "f50pro"}

var (
	shaRE    = regexp.MustCompile(`^[0-9a-f]{64}$`)
	commitRE = regexp.MustCompile(`^[0-9a-f]{40}$`)
	// Windows device names, also with the superscript digits Windows accepts (U+00B9, U+00B2, U+00B3)
	windowsDevice = regexp.MustCompile(`(?i)^(?:con|conin\$|conout\$|prn|aux|nul|(?:com|lpt)[1-9\x{b9}\x{b2}\x{b3}])$`)
	fold          = cases.Fold()
)

// Error is a refused catalog or component.
type Error struct{ Message string }

func (e *Error) Error() string { return e.Message }

func fail(format string, args ...any) error { return &Error{Message: fmt.Sprintf(format, args...)} }

// SafePath checks a bundle path: relative POSIX, harmless on Windows, macOS and Linux. It returns the
// path's parts (none for ".", the directory itself). A refusal shows the value as JSON.
func SafePath(v any) ([]string, error) {
	bad := func() ([]string, error) { return nil, fail("Unsafe path in Fusion bundle: %s", strictjson.Shown(v)) }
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
	for _, p := range parts { // no empty or "." part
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
	raw                         map[string]any
}

// Catalog is a checked format 2 catalog.
type Catalog struct {
	Version, SourceCommit string
	Components            map[string]int64
	Products              map[string]*Product
	raw                   map[string]any
}

func object(v any) (map[string]any, bool) { o, ok := v.(map[string]any); return o, ok }

func text(v any) (string, bool) { s, ok := v.(string); return s, ok }

// mode is a file entry's mode: 0644 or 0755, a whole number.
func mode(v any) (os.FileMode, bool) {
	n, whole := strictjson.WholeNumber(v)
	return os.FileMode(n), whole && (n == 0o644 || n == 0o755)
}

// CheckCatalog validates a decoded catalog (strictjson.Decode) and returns it in typed form.
func CheckCatalog(v any) (*Catalog, error) {
	root, ok := object(v)
	if format, whole := strictjson.WholeNumber(root["format"]); !ok || !whole || format != Format {
		return nil, fail("Not a Fusion bundle of format %d", Format)
	}
	version, vok := text(root["version"])
	commit, cok := text(root["source_commit"])
	if !vok || !cok || !commitRE.MatchString(commit) {
		return nil, fail("Invalid Fusion bundle identity")
	}
	c := &Catalog{Version: version, SourceCommit: commit, Components: map[string]int64{},
		Products: map[string]*Product{}, raw: root}
	comps, ok := object(root["components"])
	if !ok {
		return nil, fail("Invalid Fusion component list")
	}
	for k, value := range comps {
		entry, ok := object(value)
		size, whole := strictjson.WholeNumber(entry["bytes"])
		if !shaRE.MatchString(k) || !ok || !whole || size < 0 || size > maxComponent {
			return nil, fail("Invalid Fusion component list")
		}
		c.Components[k] = size
	}
	payloads, ok := object(root["payloads"])
	complete := ok && len(payloads) == len(Profiles)
	for _, profile := range Profiles {
		_, present := payloads[profile]
		complete = complete && present
	}
	if !complete {
		return nil, fail("A Fusion bundle carries exactly the products %s", strings.Join(Profiles, ", "))
	}
	for _, profile := range Profiles {
		p, err := checkProduct(c, profile, payloads[profile])
		if err != nil {
			return nil, err
		}
		c.Products[profile] = p
	}
	return c, nil
}

func checkProduct(c *Catalog, profile string, v any) (*Product, error) {
	row, ok := object(v)
	kernel, kok := text(row["kernel_release"])
	image, iok := text(row["image_version"])
	if !ok || !kok || kernel == "" || !iok || image == "" {
		return nil, fail("%s: invalid release identity", profile)
	}
	files, fok := row["files"].([]any)
	rootfs, rok := object(row["rootfs"])
	if !fok || len(files) == 0 || len(files) > maxFiles || !rok {
		return nil, fail("%s: invalid file list", profile)
	}
	p := &Product{KernelRelease: kernel, ImageVersion: image, raw: row}
	seen := map[string]bool{}
	entries := append(append([]any(nil), files...), rootfsEntry(rootfs))
	for _, e := range entries {
		entry, ok := object(e)
		if _, valid := mode(entry["mode"]); !ok || !valid {
			return nil, fail("%s: invalid file entry", profile)
		}
		parts, err := SafePath(entry["path"])
		if err != nil {
			return nil, err
		}
		key := fold.String(strings.Join(parts, "/"))
		if len(parts) == 0 {
			key = "."
		}
		if seen[key] {
			return nil, fail("%s: duplicate path %s", profile, entry["path"].(string))
		}
		seen[key] = true
	}
	var total int64
	for _, e := range files {
		entry := e.(map[string]any)
		sha, isText := text(entry["sha256"])
		size, known := c.Components[sha]
		if !isText || !known {
			return nil, fail("%s: unknown component for %s", profile, entry["path"].(string))
		}
		total += size
		m, _ := mode(entry["mode"])
		p.Files = append(p.Files, File{Path: entry["path"].(string), SHA256: sha, Mode: m})
	}
	sha, sok := text(rootfs["sha256"])
	size, sizeOK := strictjson.WholeNumber(rootfs["bytes"])
	parts, pok := rootfs["parts"].([]any)
	invalid := fail("%s: invalid root filesystem segments", profile)
	if !sok || !shaRE.MatchString(sha) || !sizeOK || !pok || len(parts) == 0 {
		return nil, invalid
	}
	var sum int64
	for _, part := range parts {
		name, ok := text(part)
		partSize, known := c.Components[name]
		if !ok || !known {
			return nil, invalid
		}
		sum += partSize
		p.RootFSParts = append(p.RootFSParts, name)
	}
	if sum != size {
		return nil, invalid
	}
	p.RootFSSHA256, p.RootFSBytes = sha, size
	if !seen[fold.String(RootFS)] || total+size > maxProduct {
		return nil, fail("%s: invalid or oversized installer", profile)
	}
	return p, nil
}

// rootfsEntry is the root filesystem archive as a file entry: its own keys, with the archive's path and
// mode 0644 in place of any path or mode it names.
func rootfsEntry(rootfs map[string]any) map[string]any {
	entry := map[string]any{}
	for k, v := range rootfs {
		entry[k] = v
	}
	entry["path"], entry["mode"] = RootFS, strictjson.Number(0o644)
	return entry
}

// ParseCatalog decodes and checks fusion-bundle.json.
func ParseCatalog(data []byte) (*Catalog, error) {
	v, err := strictjson.Decode(data)
	if err != nil {
		return nil, fmt.Errorf("fusion-bundle.json: %w", err)
	}
	return CheckCatalog(v)
}

// Identity is a stable name for a product's composed installer (the name of its cache directory): the
// SHA-256 of the canonical ASCII JSON (canon.ASCII) of {"files": ..., "rootfs": ...} as the catalog lists
// them, keys it does not check included.
func (c *Catalog) Identity(profile string) (string, error) {
	p, ok := c.Products[profile]
	if !ok {
		return "", fail("Unknown product %s", profile)
	}
	text, err := canon.ASCII(map[string]any{"files": p.raw["files"], "rootfs": p.raw["rootfs"]})
	if err != nil {
		return "", err
	}
	sum := sha256.Sum256(text)
	return hex.EncodeToString(sum[:]), nil
}

// Updater is the device updater the bundle carries under fusion-update/ for an update over SSH, as the
// signed catalog lists it (file name -> SHA-256); false when the catalog has no well-formed list (a bundle
// made before the list existed).
func (c *Catalog) Updater() (map[string]string, bool) {
	o, ok := object(c.raw["updater"])
	if !ok {
		return nil, false
	}
	out := map[string]string{}
	for k, v := range o {
		s, ok := text(v)
		if !ok || !shaRE.MatchString(s) {
			return nil, false
		}
		out[k] = s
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
