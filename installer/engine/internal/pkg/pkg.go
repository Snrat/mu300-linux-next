// Package pkg verifies an installer package and selects the product of a Fusion bundle for a device:
// installer/backend/package.py (locate_package, inspect_package) and universal.py (select), MU300
// family only. The result maps are the protocol's "package" result, key for key.
package pkg

import (
	"archive/zip"
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/bundle"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/profile"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/sig"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

const (
	componentsPath = "payload/boot-components.bin"
	signatureName  = "fusion-bundle.json.sig"
)

// Profiles maps a bundle product to the package profile its installer reports.
var Profiles = map[string]string{"mu300": "mu300-family", "u30pro": "u30pro", "f50pro": "f50pro"}

var hex64 = regexp.MustCompile(`^[a-f0-9]{64}$`)

func isFile(path string) bool {
	info, err := os.Stat(path)
	return err == nil && info.Mode().IsRegular()
}

func isDir(path string) bool {
	info, err := os.Stat(path)
	return err == nil && info.IsDir()
}

func resolve(path string) (string, error) {
	abs, err := filepath.Abs(path)
	if err != nil {
		return "", err
	}
	if real, err := filepath.EvalSymlinks(abs); err == nil {
		return real, nil
	}
	return abs, nil
}

// Locate normalises a selected package folder: the package root, its .app bundle or its files/ or
// desktop/ folder, or a folder holding exactly one package.
func Locate(directory string) (string, error) {
	selected, err := resolve(directory)
	if err != nil {
		return "", err
	}
	if !isDir(selected) {
		return "", fault.New(fault.Invalid, "%s", "Select a fully extracted package folder, not a ZIP / 请选择完整解压的安装包目录，不能选择 ZIP: "+selected)
	}
	hasLayout := func(root string) bool {
		return isFile(filepath.Join(root, "desktop", "manifest.json")) || isFile(filepath.Join(root, "files", "device-profile.json"))
	}
	isPackage := hasLayout // the host Python entry (OpenWrt-Installer.py) no longer marks a package (D56)
	if isPackage(selected) {
		return selected, nil
	}
	app := ""
	for p := selected; ; p = filepath.Dir(p) {
		if strings.EqualFold(filepath.Ext(p), ".app") {
			app = p
			break
		}
		if filepath.Dir(p) == p {
			break
		}
	}
	if app != "" {
		selected = filepath.Dir(app)
	} else if name := filepath.Base(selected); name == "files" || name == "desktop" {
		selected = filepath.Dir(selected)
	}
	if isPackage(selected) {
		return selected, nil
	}
	entries, err := os.ReadDir(selected)
	if err != nil {
		return "", err
	}
	var candidates []string
	for _, e := range entries {
		p := filepath.Join(selected, e.Name())
		if isDir(p) && hasLayout(p) {
			candidates = append(candidates, p)
		}
	}
	if len(candidates) == 1 {
		return resolve(candidates[0])
	}
	if len(candidates) > 1 {
		return "", fault.New(fault.Invalid, "Multiple OpenWrt packages found; select the exact release folder / 此目录包含多个安装包，请明确选择其中一个安装包目录")
	}
	return "", fault.New(fault.Invalid, "%s", "No extracted OpenWrt package found; select the package folder (it holds desktop/manifest.json) / 未找到解压后的安装包，请选择安装包目录（其中有 desktop/manifest.json）: "+selected)
}

// safeFile is package.safe_file: NAME inside ROOT (after links) and a regular file.
func safeFile(root, name string) (string, error) {
	fail := fault.New(fault.Invalid, "%s", "Missing or unsafe package file / 安装包文件缺失或路径不安全: "+name)
	path, err := resolve(filepath.Join(root, filepath.FromSlash(name)))
	if err != nil {
		return "", fail
	}
	base, err := resolve(root)
	if err != nil {
		return "", fail
	}
	rel, err := filepath.Rel(base, path)
	if err != nil || rel == ".." || strings.HasPrefix(rel, ".."+string(filepath.Separator)) || !isFile(path) {
		return "", fail
	}
	return path, nil
}

type hasher map[string]string

func (h hasher) sum(path string) (string, error) {
	if s, ok := h[path]; ok {
		return s, nil
	}
	f, err := os.Open(path)
	if err != nil {
		return "", err
	}
	defer f.Close()
	d := sha256.New()
	if _, err := io.Copy(d, f); err != nil {
		return "", err
	}
	h[path] = hex.EncodeToString(d.Sum(nil))
	return h[path], nil
}

// Manifest is a package's desktop/manifest.json, numbers kept as json.Number.
func Manifest(root string) (map[string]any, error) {
	return decodeJSON(filepath.Join(root, "desktop", "manifest.json"))
}

func decodeJSON(path string) (map[string]any, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	d := json.NewDecoder(bytes.NewReader(data))
	d.UseNumber()
	var v map[string]any
	if err := d.Decode(&v); err != nil {
		return nil, fault.New(fault.Invalid, "%s: %v", filepath.Base(path), err)
	}
	return v, nil
}

func object(v any) map[string]any {
	m, _ := v.(map[string]any)
	if m == nil {
		return map[string]any{}
	}
	return m
}

func text(v any) string {
	s, _ := v.(string)
	return s
}

func number(v any) string {
	n, _ := v.(json.Number)
	return n.String()
}

// BootMember is boot_payload.boot_member: the package's boot payload file (relative to its root).
func BootMember(manifest map[string]any) (string, error) {
	layout := object(manifest["magisk_layout"])
	version, hasVersion := manifest["format"]
	if number(version) == "3" {
		payload, ok := manifest["boot_payload"].(map[string]any)
		generic := ok && len(payload) == 2 && (number(payload["format"]) == "1" || number(payload["format"]) == "1.0") &&
			text(payload["path"]) == componentsPath
		_, legacy := layout["boot-linux.img"]
		if !generic || text(layout["boot-components.bin"]) != componentsPath || legacy {
			return "", fault.New(fault.Invalid, "Invalid generic MU300 boot payload descriptor")
		}
		if !hex64.MatchString(text(object(manifest["magisk"])[componentsPath])) {
			return "", fault.New(fault.Invalid, "Missing generic MU300 boot payload checksum")
		}
		return componentsPath, nil
	}
	_, payload := manifest["boot_payload"]
	_, components := layout["boot-components.bin"]
	v := number(version)
	if payload || components || hasVersion && version != nil && v != "1" && v != "2" {
		return "", fault.New(fault.Invalid, "Unsupported MU300 boot payload format")
	}
	if name, ok := layout["boot-linux.img"].(string); ok {
		return name, nil
	}
	return "boot-linux.img", nil
}

// Inspect verifies every checksum of a MU300-family package and describes it.
func Inspect(directory string) (*txn.Package, error) {
	root, err := Locate(directory)
	if err != nil {
		return nil, err
	}
	manifestPath := filepath.Join(root, "desktop", "manifest.json")
	if isFile(manifestPath) && isFile(filepath.Join(root, "files", "device-profile.json")) {
		return nil, fault.New(fault.Invalid, "Ambiguous E5/MU300 package layouts / 安装包同时包含两种机型系列，无法确定安装流程")
	}
	if !isFile(manifestPath) {
		return nil, fault.New(fault.Invalid, "This installer handles the MU300 family only; this is not a MU300 package / 本安装器只支持 MU300 系列，这不是 MU300 安装包")
	}
	manifest, err := decodeJSON(manifestPath)
	if err != nil {
		return nil, err
	}
	product, platform := text(manifest["product"]), text(manifest["platform"])
	if (product == "u30pro" || product == "f50pro") && platform != "u30pro" {
		return nil, fault.New(fault.Invalid, "Native product requires its boot adapter / 原生机型缺少对应启动适配器")
	}
	var order []string
	checks := map[string]string{}
	for _, section := range []string{"magisk", "desktop"} {
		for name, value := range object(manifest[section]) {
			if _, seen := checks[name]; !seen {
				order = append(order, name)
			}
			checks[name] = text(value)
		}
	}
	profileName := "mu300-family"
	if platform == "u30pro" {
		profileName = product
		if profileName == "" {
			profileName = "u30pro"
		}
		if profileName != "u30pro" && profileName != "f50pro" {
			return nil, fault.New(fault.Invalid, "Unknown native product profile / 未知原生机型配置")
		}
		for _, item := range []string{"desktop/boot-runtime.py"} {
			if _, ok := checks[item]; !ok {
				return nil, fault.New(fault.Invalid, "Native boot adapter is not covered by package checksums / 原生启动适配文件未纳入安装包校验")
			}
			if _, err := safeFile(root, item); err != nil {
				return nil, err
			}
		}
	}
	member, err := BootMember(manifest)
	if err != nil {
		return nil, err
	}
	names := []string{member}
	if number(manifest["format"]) == "3" {
		// the helpers fusion-update runs on the device; the host Python installer's own files are no part of
		// the package's identity (D56)
		for _, item := range []string{"desktop/boot-payload.py", "desktop/boot-runtime.py"} {
			if _, ok := checks[item]; !ok {
				return nil, fault.New(fault.Invalid, "%s", "Generic installer helper lacks checksums: "+item)
			}
			names = append(names, item)
		}
	}
	layout := object(manifest["magisk_layout"])
	for _, n := range []string{"mu300-openwrt.tar.gz", "busybox", "rootfs-critical.sha256", "rootfs.requirements"} {
		if mapped, ok := layout[n].(string); ok {
			n = mapped
		}
		names = append(names, n)
	}
	for _, n := range order {
		if strings.HasPrefix(n, "desktop/files/boot/repair/") {
			names = append(names, n)
		}
	}
	if platform == "u30pro" {
		names = append(names, "desktop/boot-runtime.py")
	}
	sums := hasher{}
	for _, name := range order {
		expected := checks[name]
		path, err := safeFile(root, name)
		if err != nil {
			return nil, err
		}
		got, err := sums.sum(path)
		if err != nil {
			return nil, err
		}
		if !hex64.MatchString(expected) || got != expected {
			return nil, fault.New(fault.Invalid, "%s", "Package checksum mismatch / 安装包校验失败: "+name)
		}
	}
	payloads := map[string]string{}
	for _, name := range names {
		path, err := safeFile(root, name)
		if err != nil {
			return nil, err
		}
		if payloads[name], err = sums.sum(path); err != nil {
			return nil, err
		}
	}
	kernel, ok := manifest["kernel"].(string)
	if !ok {
		return nil, fault.New(fault.Invalid, "The package manifest names no kernel / 安装包清单没有内核版本")
	}
	result := &txn.Package{Protocol: 1, Adapter: "mu300", Profile: profileName, Layout: "mu300root-container",
		Kernel: kernel, Payloads: payloads, Path: root, Name: filepath.Base(root)}
	if number(manifest["format"]) == "3" {
		// BootMember checked the descriptor: the generic components, format 1
		result.BootPayload = &txn.BootPayload{Format: 1, Path: componentsPath}
	}
	if releasePath := filepath.Join(root, "desktop", "release.json"); isFile(releasePath) {
		release, err := decodeJSON(releasePath)
		if err != nil {
			return nil, err
		}
		value, present := release["image_version"]
		if !present {
			return nil, fault.MissingKey("image_version")
		}
		version, ok := value.(string)
		if !ok {
			return nil, fault.New(fault.Invalid, "The release's image version is not text / 发行说明的镜像版本不是文本")
		}
		result.ReleaseVersion = version
	}
	return result, nil
}

func verifySelected(directory string, catalog *bundle.Catalog, product string) (*txn.Package, error) {
	result, err := Inspect(directory)
	if err != nil {
		return nil, err
	}
	release, err := decodeJSON(filepath.Join(directory, "desktop", "release.json"))
	if err != nil {
		return nil, err
	}
	if result.Adapter != "mu300" || result.Profile != Profiles[product] || text(release["profile"]) != product ||
		text(release["source_commit"]) != catalog.SourceCommit ||
		text(release["image_version"]) != catalog.Products[product].ImageVersion {
		return nil, fault.New(fault.Invalid, "Fusion payload belongs to another product or release")
	}
	return result, nil
}

// asciiReplace is bytes.decode('ascii', 'replace').
func asciiReplace(data []byte) string {
	var b strings.Builder
	for _, c := range data {
		if c < 0x80 {
			b.WriteByte(c)
		} else {
			b.WriteRune(utf8.RuneError)
		}
	}
	return b.String()
}

func readAll(open bundle.Opener, name string, limit int64) ([]byte, error) {
	r, err := open(name, limit)
	if err != nil {
		return nil, err
	}
	defer r.Close()
	return io.ReadAll(io.LimitReader(r, limit+1))
}

// IsBundle reports whether PATH is a Fusion bundle (an extracted folder or a ZIP with a catalog).
func IsBundle(path string) bool {
	if isDir(path) {
		return isFile(filepath.Join(path, bundle.CatalogName))
	}
	if !isFile(path) {
		return false
	}
	r, err := zip.OpenReader(path)
	if err != nil {
		return false
	}
	defer r.Close()
	for _, f := range r.File {
		if f.Name == bundle.CatalogName {
			return true
		}
	}
	return false
}

// Bundle is an opened Fusion bundle whose catalog signature and structure are verified.
type Bundle struct {
	Open    bundle.Opener
	Catalog *bundle.Catalog
	Signer  string  // "" for an unsigned bundle the caller allowed
	Raw     []byte  // the catalog's exact bytes
	Armored *string // its signature (nil: unsigned)
	close   func()
}

// Close releases a ZIP bundle.
func (b *Bundle) Close() {
	if b.close != nil {
		b.close()
	}
}

// OpenBundle verifies the signature of the catalog's exact bytes (the program's built-in signers) and the
// catalog itself.
func OpenBundle(path string, allowUnsigned bool, now time.Time) (*Bundle, error) {
	b := &Bundle{Open: bundle.DirOpener(path)}
	if !isDir(path) {
		archive, err := zip.OpenReader(path)
		if err != nil {
			return nil, err
		}
		b.close = func() { archive.Close() }
		seen := map[string]bool{}
		for _, f := range archive.File {
			if seen[f.Name] {
				b.Close()
				return nil, fault.New(fault.Invalid, "Duplicate member in Fusion bundle")
			}
			seen[f.Name] = true
		}
		b.Open = bundle.ZipOpener(&archive.Reader)
	}
	raw, err := readAll(b.Open, bundle.CatalogName, 16<<20)
	if err != nil {
		b.Close()
		return nil, err
	}
	var armored *string
	if data, err := readAll(b.Open, signatureName, 64<<10); err == nil {
		text := asciiReplace(data)
		armored = &text
	} else if !errors.Is(err, os.ErrNotExist) && !strings.Contains(err.Error(), "is missing") {
		b.Close()
		return nil, err
	}
	if b.Signer, err = sig.CheckBundle(raw, armored, sig.Signers, allowUnsigned, now); err != nil {
		b.Close()
		return nil, err
	}
	if b.Catalog, err = bundle.ParseCatalog(raw); err != nil {
		b.Close()
		return nil, err
	}
	b.Raw, b.Armored = raw, armored
	return b, nil
}

// Product composes PRODUCT's installer into CACHE (once; a cached one is checked again) and returns its
// inspection.
func (b *Bundle) Product(product, cache string) (*txn.Package, error) {
	identity, err := b.Catalog.Identity(product)
	if err != nil {
		return nil, err
	}
	if err := os.MkdirAll(cache, 0o700); err != nil {
		return nil, err
	}
	output := filepath.Join(cache, identity)
	if info, err := os.Lstat(output); err == nil && info.Mode()&os.ModeSymlink != 0 {
		return nil, fault.New(fault.Invalid, "Unsafe cached Fusion payload")
	}
	if !isDir(output) {
		temp, err := os.MkdirTemp(cache, "fusion-")
		if err != nil {
			return nil, err
		}
		defer os.RemoveAll(temp)
		staging := filepath.Join(temp, "package")
		if err := os.Mkdir(staging, 0o700); err != nil {
			return nil, err
		}
		if err := b.Catalog.Compose(b.Open, product, staging); err != nil {
			return nil, err
		}
		if _, err := verifySelected(staging, b.Catalog, product); err != nil {
			return nil, err
		}
		if err := renameDir(staging, output); err != nil && !isDir(output) {
			return nil, err
		}
	}
	return verifySelected(output, b.Catalog, product)
}

// renameWaits are the pauses before renameDir tries again (3.1 s in all).
var renameWaits = []time.Duration{100 * time.Millisecond, 200 * time.Millisecond, 400 * time.Millisecond,
	800 * time.Millisecond, 1600 * time.Millisecond}

// renameDir moves the composed directory STAGING to OUTPUT. Windows refuses to rename a directory while another
// process has one of its files open; a virus scanner reading the files just composed does so for a moment
// (G5 observation 13: "Access is denied" once, right after the bundle was unpacked, not again). Only that
// refusal is tried again, for a few seconds; any other error, or the same one after the last pause, is returned.
func renameDir(staging, output string) error {
	err := os.Rename(staging, output)
	for _, wait := range renameWaits {
		if err == nil || !transientRename(err) {
			break
		}
		time.Sleep(wait)
		err = os.Rename(staging, output)
	}
	return err
}

// Select verifies a Fusion bundle (folder or ZIP) and composes, into CACHE, the installer of the product
// of the device SERIAL (or of the only authorized device). CLIENT is an adb without a serial.
func Select(path, cache string, client *adb.Client, serial string, allowUnsigned bool, now time.Time) (*txn.Package, error) {
	path, err := resolve(path)
	if err != nil {
		return nil, err
	}
	devices, err := client.Devices()
	if err != nil {
		return nil, err
	}
	var ready []string
	for _, d := range devices {
		if d.State == "device" {
			ready = append(ready, d.Serial)
		}
	}
	if serial == "" && len(ready) == 1 {
		serial = ready[0]
	}
	found := false
	for _, s := range ready {
		found = found || s == serial
	}
	if !found {
		return nil, fault.New(fault.Invalid, "Select one authorized Android device and verify again / 请选择一台已授权的 Android 设备，再校验安装包")
	}
	properties, err := client.For(serial).Properties()
	if err != nil {
		return nil, err
	}
	product, err := profile.Product(properties["ro.product.model"], properties["ro.product.device"], properties["ro.board.platform"])
	if err != nil {
		return nil, fault.New(fault.Invalid, "%s", err.Error())
	}
	b, err := OpenBundle(path, allowUnsigned, now)
	if err != nil {
		return nil, err
	}
	defer b.Close()
	result, err := b.Product(product, cache)
	if err != nil {
		return nil, err
	}
	result.SelectionSerial, result.Signer = serial, b.Signer
	return result, nil
}
