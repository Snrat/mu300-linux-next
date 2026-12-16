package extension

import (
	"archive/tar"
	"archive/zip"
	"bytes"
	"compress/gzip"
	"crypto/ed25519"
	"crypto/sha256"
	"crypto/sha512"
	"encoding/base64"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"io"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// The key the bundle tests sign with: derived from a fixed seed, trusted only by testSigners.
var testKey = ed25519.NewKeyFromSeed(bytes.Repeat([]byte{7}, 32))

func wireString(b []byte) []byte {
	out := binary.BigEndian.AppendUint32(nil, uint32(len(b)))
	return append(out, b...)
}

func publicBlob(key ed25519.PrivateKey) []byte {
	return append(wireString([]byte("ssh-ed25519")), wireString(key.Public().(ed25519.PublicKey))...)
}

// sshSign is `ssh-keygen -Y sign` of MESSAGE for NAMESPACE (OpenSSH PROTOCOL.sshsig, sha512).
func sshSign(key ed25519.PrivateKey, namespace string, message []byte) string {
	digest := sha512.Sum512(message)
	signed := []byte("SSHSIG")
	for _, part := range [][]byte{[]byte(namespace), nil, []byte("sha512"), digest[:]} {
		signed = append(signed, wireString(part)...)
	}
	value := append(wireString([]byte("ssh-ed25519")), wireString(ed25519.Sign(key, signed))...)
	blob := binary.BigEndian.AppendUint32([]byte("SSHSIG"), 1)
	for _, part := range [][]byte{publicBlob(key), []byte(namespace), nil, []byte("sha512"), value} {
		blob = append(blob, wireString(part)...)
	}
	text := base64.StdEncoding.EncodeToString(blob)
	var lines []string
	for len(text) > 70 {
		lines, text = append(lines, text[:70]), text[70:]
	}
	lines = append(lines, text)
	return "-----BEGIN SSH SIGNATURE-----\n" + strings.Join(lines, "\n") + "\n-----END SSH SIGNATURE-----\n"
}

func testSigners(key ed25519.PrivateKey) string {
	return `test namespaces="mu300-fusion-extensions,mu300-fusion-extension" ssh-ed25519 ` +
		base64.StdEncoding.EncodeToString(publicBlob(key)) + "\n"
}

type zipMember struct {
	name   string
	data   []byte
	method uint16
}

func zipOf(t *testing.T, members []zipMember) []byte {
	t.Helper()
	var out bytes.Buffer
	w := zip.NewWriter(&out)
	w.RegisterCompressor(12, func(out io.Writer) (io.WriteCloser, error) { return nopCloser{out}, nil })
	for _, m := range members {
		h := &zip.FileHeader{Name: m.name, Method: m.method, Modified: time.Date(2026, 12, 6, 0, 0, 0, 0, time.UTC)}
		h.SetMode(0o644)
		if strings.HasSuffix(m.name, "/") {
			h.SetMode(0o755 | os.ModeDir)
		}
		f, err := w.CreateHeader(h)
		if err != nil {
			t.Fatal(err)
		}
		f.Write(m.data)
	}
	if err := w.Close(); err != nil {
		t.Fatal(err)
	}
	return out.Bytes()
}

type nopCloser struct{ io.Writer }

func (nopCloser) Close() error { return nil }

func sum(data []byte) string {
	s := sha256.Sum256(data)
	return hex.EncodeToString(s[:])
}

// testPackage is a signed package of ID for OpenWrt 25.12.6 aarch64_generic ums9620, and its manifest.
func testPackage(t *testing.T, id, version, group string) ([]byte, []byte) {
	apk := []byte("apk of " + id)
	manifest := map[string]any{"format": 1, "id": id, "name": strings.ToUpper(id), "version": version,
		"description": "test", "openwrt": "25.12.6", "arch": "aarch64_generic", "platforms": []string{"ums9620"},
		"packages": []any{map[string]any{"file": "apk/" + id + "-1.apk", "sha256": sum(apk), "bytes": len(apk)}},
		"world":    []string{id}, "sources": []any{map[string]any{"name": id, "url": "https://example.invalid/", "license": "MIT"}}}
	if group != "" {
		manifest["group"] = group
	}
	raw, _ := json.Marshal(manifest)
	return zipOf(t, []zipMember{{Manifest, raw, zip.Store}, {"apk/" + id + "-1.apk", apk, zip.Deflate},
		{Signature, []byte(sshSign(testKey, Namespace, raw)), zip.Store}}), raw
}

type testEntry struct {
	id, version, group, openwrt string
	data, manifest              []byte
	system                      string // min_system, "" for none
}

func (e testEntry) file() string { return e.id + "-" + e.version + Suffix }

func catalogOf(entries []testEntry) []byte {
	var list []any
	for _, e := range entries {
		item := map[string]any{"id": e.id, "name": strings.ToUpper(e.id), "version": e.version, "openwrt": e.openwrt,
			"arch": "aarch64_generic", "platforms": []string{"ums9620"}, "file": e.file(), "bytes": len(e.data),
			"payload_bytes": 9, "sha256": sum(e.data), "manifest_sha256": sum(e.manifest),
			"description": map[string]any{"zh": "测试", "en": "test"},
			"sources":     []any{map[string]any{"name": e.id, "url": "https://example.invalid/", "license": "MIT"}}}
		if e.group != "" {
			item["group"] = e.group
		}
		if e.system != "" {
			item["min_system"] = e.system
		}
		list = append(list, item)
	}
	raw, _ := json.MarshalIndent(map[string]any{"format": 1, "kind": "mu300-fusion-extensions", "published": "2026-12-06",
		"extensions": list}, "", "  ")
	return raw
}

// testBundle is a bundle of alpha and beta (group proxy) for this system and gamma for another OpenWrt, and
// its entries; CHANGE edits the members before they are written.
func testBundle(t *testing.T, change func(catalog []byte, members []zipMember) []zipMember) (string, []testEntry) {
	t.Helper()
	var entries []testEntry
	for _, e := range []testEntry{{id: "alpha", version: "1.0-1", group: "proxy", openwrt: "25.12.6"},
		{id: "beta", version: "2.0-1", group: "proxy", openwrt: "25.12.6"}, {id: "gamma", version: "1.0-1", openwrt: "24.10.0"}} {
		e.data, e.manifest = testPackage(t, e.id, e.version, e.group)
		entries = append(entries, e)
	}
	catalog := catalogOf(entries)
	members := []zipMember{{CatalogFile, catalog, zip.Store}, {CatalogSignature, []byte(sshSign(testKey, CatalogNamespace, catalog)), zip.Store}}
	for _, e := range entries {
		members = append(members, zipMember{e.file(), e.data, zip.Store})
	}
	if change != nil {
		members = change(catalog, members)
	}
	path := filepath.Join(t.TempDir(), BundleFile)
	if err := os.WriteFile(path, zipOf(t, members), 0o600); err != nil {
		t.Fatal(err)
	}
	return path, entries
}

var testTarget = Target{OpenWrt: "25.12.6", Arch: "aarch64_generic", Platform: "ums9620"}

func TestBundle(t *testing.T) {
	path, entries := testBundle(t, nil)
	if !IsBundle(path) {
		t.Fatal("a bundle")
	}
	b, err := OpenBundle(path, testSigners(testKey), time.Now())
	if err != nil {
		t.Fatal(err)
	}
	if b.Signer != "test" || b.Published != "2026-12-06" || len(b.Entries) != 3 {
		t.Fatalf("%+v", b)
	}
	fit, others := b.Fit(testTarget)
	if len(fit) != 2 || fit[0].ID != "alpha" || fit[1].ID != "beta" || fit[1].Group != "proxy" || others != 1 {
		t.Fatalf("fit %+v, %d others", fit, others)
	}
	if fit, others := b.Fit(Target{OpenWrt: "25.12.6", Arch: "aarch64_generic", Platform: "ums9632"}); len(fit) != 0 || others != 3 {
		t.Fatalf("another platform: %+v %d", fit, others)
	}
	folder := t.TempDir()
	file, digest, err := Extract(path, fit[1].File, folder)
	if err != nil || digest != fit[1].SHA256 || file != filepath.Join(folder, "beta-2.0-1.fusion-ext.zip") {
		t.Fatalf("extract %s %s %v", file, digest, err)
	}
	ext, err := Load(file)
	if err != nil || ext.ID != "beta" || ext.ManifestSHA256 != sum(entries[1].manifest) || ext.Signature == nil {
		t.Fatalf("load %+v %v", ext, err)
	}
	if _, err := CheckOrigin(ext, testSigners(testKey), false, "--x", time.Now()); err != nil {
		t.Fatal(err)
	}
	if _, _, err := Extract(path, "delta-1.fusion-ext.zip", folder); err == nil || !strings.Contains(err.Error(), "has no package") {
		t.Fatalf("absent package: %v", err)
	}
	if _, _, err := Extract(path, CatalogFile, folder); err == nil || !strings.Contains(err.Error(), "has no package") {
		t.Fatalf("the catalog is no package: %v", err)
	}
	if _, _, err := Extract(path, fit[1].File, folder); err == nil {
		t.Fatal("an existing file is not overwritten")
	}
	// a package, garbage and a missing file are not bundles
	pkg, _ := testPackage(t, "alpha", "1.0-1", "")
	packageFile := filepath.Join(t.TempDir(), "alpha.fusion-ext.zip")
	os.WriteFile(packageFile, pkg, 0o600)
	garbage := filepath.Join(t.TempDir(), "x.zip")
	os.WriteFile(garbage, []byte("not a zip"), 0o600)
	for _, p := range []string{packageFile, garbage, filepath.Join(t.TempDir(), "absent.zip")} {
		if IsBundle(p) {
			t.Errorf("%s is no bundle", p)
		}
	}
	// a ZIP with both the manifest and the catalog is a package, as mu300-ext decides
	both := filepath.Join(t.TempDir(), "both.zip")
	os.WriteFile(both, zipOf(t, []zipMember{{CatalogFile, []byte("{}"), zip.Store}, {Manifest, []byte("{}"), zip.Store}}), 0o600)
	if IsBundle(both) {
		t.Error("a manifest makes a package")
	}
}

// Deflated members are read too: busybox unzip on the device takes stored and deflated data.
func TestBundleDeflated(t *testing.T) {
	path, _ := testBundle(t, func(_ []byte, members []zipMember) []zipMember {
		for i := range members {
			members[i].method = zip.Deflate
		}
		return members
	})
	b, err := OpenBundle(path, testSigners(testKey), time.Now())
	if err != nil {
		t.Fatal(err)
	}
	fit, _ := b.Fit(testTarget)
	if _, digest, err := Extract(path, fit[0].File, t.TempDir()); err != nil || digest != fit[0].SHA256 {
		t.Fatal(digest, err)
	}
}

func TestBundleRefusals(t *testing.T) {
	other := ed25519.NewKeyFromSeed(bytes.Repeat([]byte{9}, 32))
	resign := func(catalog []byte, members []zipMember) []zipMember {
		members[0].data = catalog
		members[1].data = []byte(sshSign(testKey, CatalogNamespace, catalog))
		return members
	}
	edit := func(catalog []byte, old, new string) []byte {
		return []byte(strings.Replace(string(catalog), old, new, 1))
	}
	for _, c := range []struct {
		name   string
		change func([]byte, []zipMember) []zipMember
		code   string
		want   string
	}{
		{"no signature", func(_ []byte, m []zipMember) []zipMember { return append(m[:1], m[2:]...) }, CodeFormat,
			"The extension bundle has no fusion-extensions.json.sig"},
		{"no catalog", func(_ []byte, m []zipMember) []zipMember { return m[1:] }, CodeFormat, "The extension bundle has no fusion-extensions.json"},
		{"another key", func(c []byte, m []zipMember) []zipMember {
			m[1].data = []byte(sshSign(other, CatalogNamespace, c))
			return m
		},
			CodeOrigin, "The extension catalog's signature is not valid"},
		{"the package namespace", func(c []byte, m []zipMember) []zipMember {
			m[1].data = []byte(sshSign(testKey, Namespace, c))
			return m
		},
			CodeOrigin, "Signature is for another purpose"},
		{"a changed catalog", func(c []byte, m []zipMember) []zipMember {
			m[0].data = edit(c, `"2026-12-06"`, `"2026-12-07"`)
			return m
		},
			CodeOrigin, "not valid"},
		{"an unlisted file", func(_ []byte, m []zipMember) []zipMember {
			return append(m, zipMember{"readme.txt", []byte("x"), zip.Store})
		},
			CodeIntegrity, "Files the bundle's catalog does not list: readme.txt"},
		{"a missing package", func(_ []byte, m []zipMember) []zipMember { return m[:3] }, CodeIntegrity,
			"Packages the bundle's catalog lists are missing: beta-2.0-1.fusion-ext.zip, gamma-1.0-1.fusion-ext.zip"},
		{"a changed package", func(_ []byte, m []zipMember) []zipMember {
			d := append([]byte(nil), m[2].data...)
			d[len(d)-30] ^= 1
			m[2].data = d
			return m
		}, CodeIntegrity, "alpha-1.0-1.fusion-ext.zip in the extension bundle differs from the size or SHA-256 in its catalog"},
		{"a longer package", func(_ []byte, m []zipMember) []zipMember { m[3].data = append(m[3].data, 0); return m }, CodeIntegrity,
			"beta-2.0-1.fusion-ext.zip in the extension bundle differs"},
		{"a directory", func(_ []byte, m []zipMember) []zipMember { return append(m, zipMember{"extra/", nil, zip.Store}) }, CodeFormat,
			`Unexpected entry in the bundle: "extra/"`},
		{"a sub-path", func(_ []byte, m []zipMember) []zipMember {
			return append(m, zipMember{"sub/a.txt", []byte("x"), zip.Store})
		}, CodeFormat,
			`Unexpected entry in the bundle: "sub/a.txt"`},
		{"the same name twice", func(_ []byte, m []zipMember) []zipMember {
			return append(m, zipMember{"ALPHA-1.0-1.fusion-ext.zip", []byte("x"), zip.Store})
		}, CodeFormat, "Duplicate entry in the bundle: ALPHA-1.0-1.fusion-ext.zip"},
		{"an unsafe name", func(_ []byte, m []zipMember) []zipMember {
			return append(m, zipMember{"a\x01b", []byte("x"), zip.Store})
		}, CodeFormat,
			`Unsafe path in the bundle: "a\x01b"`},
		{"compression the device cannot read", func(_ []byte, m []zipMember) []zipMember { m[2].method = 12; return m }, CodeFormat,
			"Unsupported compression in the bundle"},
		{"a key twice", func(c []byte, m []zipMember) []zipMember {
			return resign(edit(c, `"format": 1,`, `"format": 1, "format": 1,`), m)
		},
			CodeFormat, "The extension catalog is not valid JSON"},
		{"another format", func(c []byte, m []zipMember) []zipMember { return resign(edit(c, `"format": 1`, `"format": 2`), m) },
			CodeFormat, "Unsupported extension catalog format: 2"},
		{"a fractional format", func(c []byte, m []zipMember) []zipMember { return resign(edit(c, `"format": 1`, `"format": 1.0`), m) },
			CodeFormat, "Unsupported extension catalog format: 1.0"},
		{"another kind", func(c []byte, m []zipMember) []zipMember {
			return resign(edit(c, `"mu300-fusion-extensions"`, `"x"`), m)
		},
			CodeFormat, "This is not a Fusion extension catalog"},
		{"a bad date", func(c []byte, m []zipMember) []zipMember { return resign(edit(c, `"2026-12-06"`, `"6.12.2026"`), m) },
			CodeFormat, "Catalog field published must be YYYY-MM-DD"},
		{"another file name", func(c []byte, m []zipMember) []zipMember {
			return resign(edit(c, `"alpha-1.0-1.fusion-ext.zip"`, `"alpha.fusion-ext.zip"`), m)
		}, CodeFormat, "Catalog field extensions[alpha].file must be alpha-1.0-1.fusion-ext.zip"},
		{"a blank name", func(c []byte, m []zipMember) []zipMember {
			return resign(edit(c, `"name": "ALPHA"`, `"name": " \u001f"`), m)
		},
			CodeFormat, "Catalog field extensions[alpha].name is missing or invalid"},
		{"a size as text", func(c []byte, m []zipMember) []zipMember {
			return resign(edit(c, `"payload_bytes": 9`, `"payload_bytes": "9"`), m)
		},
			CodeFormat, "Catalog field extensions[alpha].payload_bytes is missing or invalid"},
		{"a repeated platform", func(c []byte, m []zipMember) []zipMember {
			return resign(edit(c, `"ums9620"`, `"ums9620", "ums9620"`), m)
		}, CodeFormat, "Catalog field extensions[alpha].platforms is missing or invalid"},
		{"an id that is not its file's", func(c []byte, m []zipMember) []zipMember {
			return resign(edit(c, `"id": "beta"`, `"id": "alpha"`), m)
		}, CodeFormat, "file must be alpha-2.0-1.fusion-ext.zip"},
	} {
		t.Run(c.name, func(t *testing.T) {
			path, _ := testBundle(t, c.change)
			_, err := OpenBundle(path, testSigners(testKey), time.Now())
			e, ok := err.(*Error)
			if !ok || e.Code != c.code || !strings.Contains(e.Message, c.want) {
				t.Fatalf("%v, want %s: %s", err, c.code, c.want)
			}
		})
	}
}

func TestCatalogEntries(t *testing.T) {
	entries := []testEntry{{id: "alpha", version: "1", openwrt: "25.12.6", data: []byte("a"), manifest: []byte("m")},
		{id: "alpha", version: "2", openwrt: "24.10.0", group: "proxy", data: []byte("b"), manifest: []byte("m")}}
	if _, _, err := ParseCatalog(catalogOf(entries)); err == nil || !strings.Contains(err.Error(), "gives alpha more than one group") {
		t.Fatalf("two groups: %v", err)
	}
	entries[1].group, entries[1].openwrt = "", "25.12.6"
	if _, _, err := ParseCatalog(catalogOf(entries)); err == nil || !strings.Contains(err.Error(), "lists alpha for OpenWrt 25.12.6 (aarch64_generic) twice") {
		t.Fatalf("twice: %v", err)
	}
	entries[1].openwrt = "24.10.0"
	published, list, err := ParseCatalog(catalogOf(entries))
	if err != nil || published != "2026-12-06" || len(list) != 2 || list[1].OpenWrt != "24.10.0" || list[0].Group != "" {
		t.Fatalf("%s %+v %v", published, list, err)
	}
	if _, _, err := ParseCatalog(bytes.Repeat([]byte(" "), maxCatalogBytes+1)); err == nil || !strings.Contains(err.Error(), "too large") {
		t.Fatalf("too large: %v", err)
	}
}

// An entry may name the oldest Fusion release its package runs on: it does not fit an older system, a test
// build of that release included, nor one that does not say which it is.
func TestMinSystem(t *testing.T) {
	entries := []testEntry{{id: "alpha", version: "1", openwrt: "25.12.6", data: []byte("a"), manifest: []byte("m")},
		{id: "beta", version: "1", openwrt: "25.12.6", data: []byte("b"), manifest: []byte("m"), system: "fusion-1.4.0"}}
	_, list, err := ParseCatalog(catalogOf(entries))
	if err != nil || list[0].MinSystem != "" || list[1].MinSystem != "fusion-1.4.0" {
		t.Fatalf("%+v %v", list, err)
	}
	b := &Bundle{Entries: list}
	for system, want := range map[string]int{"fusion-1.4.0": 2, "fusion-1.10.0": 2, "fusion-1.4.0-rc1": 1, "fusion-1.3.9": 1, "": 1} {
		target := testTarget
		target.System = system
		if fit, others := b.Fit(target); len(fit) != want || others != 2-want {
			t.Errorf("%q: %d fit, %d others", system, len(fit), others)
		}
		if newer := b.Newer(target); len(newer) != 2-want {
			t.Errorf("%q: %+v need a newer system", system, newer)
		}
		ext := &Extension{Name: "Beta", MinSystem: "fusion-1.4.0"}
		if err := CheckSystem(ext, system); (err == nil) != (want == 2) {
			t.Errorf("%q: %v", system, err)
		}
		if err := CheckSystem(&Extension{Name: "Alpha"}, system); err != nil {
			t.Errorf("%q: %v", system, err)
		}
	}
	// for another platform it is no matter of the system's age
	if newer := b.Newer(Target{OpenWrt: "25.12.6", Arch: "aarch64_generic", Platform: "ums9632", System: "fusion-1.3.3"}); len(newer) != 0 || list[1].MinSystem != "fusion-1.4.0" {
		t.Errorf("%+v", newer)
	}
	err = CheckSystem(&Extension{Name: "Beta", MinSystem: "fusion-1.4.0"}, "fusion-1.3.3")
	if e, ok := err.(*Error); !ok || e.Code != CodeIncompatible ||
		!strings.Contains(e.Message, "Beta needs system fusion-1.4.0 or newer, but this package installs fusion-1.3.3") {
		t.Fatalf("%v", err)
	}
	for _, bad := range []string{"1.4.0", "fusion-1.4", "fusion-1.4.0 ", "fusion-1.4.0-" + strings.Repeat("a", 60)} {
		entries[1].system = bad
		if _, _, err := ParseCatalog(catalogOf(entries)); err == nil || !strings.Contains(err.Error(), "min_system") {
			t.Errorf("%q: %v", bad, err)
		}
	}
}

// The payload's release record says which Fusion release it is; without a usable one the rest still counts.
func TestPayloadTargetSystem(t *testing.T) {
	for record, want := range map[string]string{
		`{"private_version": "fusion-1.3.4-r20261220.000000-gabc-sdef", "profile": "mu300"}`: "fusion-1.3.4",
		`{"image_version": "u30pro-fusion-1.4.0-rc1-r20261220.000000-gabc"}`:                 "fusion-1.4.0-rc1",
		`{"private_version": "20261001.1"}`:                                                  "",
		`not json`:                                                                           "",
		``:                                                                                   "",
	} {
		var buffer bytes.Buffer
		z := gzip.NewWriter(&buffer)
		w := tar.NewWriter(z)
		files := [][2]string{{"./etc/openwrt_release", "DISTRIB_RELEASE='25.12.6'\n"}, {"./etc/apk/arch", "aarch64_generic\n"}}
		if record != "" {
			files = append(files, [2]string{"./etc/mu300/release.json", record})
		}
		for _, f := range files {
			w.WriteHeader(&tar.Header{Name: f[0], Mode: 0o644, Size: int64(len(f[1])), Typeflag: tar.TypeReg})
			w.Write([]byte(f[1]))
		}
		w.Close()
		z.Close()
		path := filepath.Join(t.TempDir(), "mu300-openwrt.tar.gz")
		os.WriteFile(path, buffer.Bytes(), 0o600)
		target, err := PayloadTarget(path)
		if err != nil || target != (Target{OpenWrt: "25.12.6", Arch: "aarch64_generic", Platform: "ums9620", System: want}) {
			t.Errorf("%s: %+v %v", record, target, err)
		}
	}
}

// A package's own manifest names it the same way.
func TestManifestMinSystem(t *testing.T) {
	read := func(value any) (*Extension, error) {
		_, raw := testPackage(t, "alpha", "1.0-1", "")
		var manifest map[string]any
		json.Unmarshal(raw, &manifest)
		manifest["min_system"] = value
		raw, _ = json.Marshal(manifest)
		path := filepath.Join(t.TempDir(), "alpha.fusion-ext.zip")
		os.WriteFile(path, zipOf(t, []zipMember{{Manifest, raw, zip.Store}, {"apk/alpha-1.apk", []byte("apk of alpha"), zip.Store}}), 0o600)
		return Load(path)
	}
	if ext, err := read("fusion-1.4.0"); err != nil || ext.MinSystem != "fusion-1.4.0" {
		t.Fatalf("%+v %v", ext, err)
	}
	if ext, err := read(nil); err != nil || ext.MinSystem != "" {
		t.Fatalf("%+v %v", ext, err)
	}
	for _, bad := range []any{"1.4.0", 14, ""} {
		if _, err := read(bad); err == nil || !strings.Contains(err.Error(), "min_system") {
			t.Errorf("%v: %v", bad, err)
		}
	}
}
