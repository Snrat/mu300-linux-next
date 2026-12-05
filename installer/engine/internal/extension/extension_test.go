package extension

import (
	"archive/zip"
	"bytes"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"flag"
	"io"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/vectortest"
)

// testdata/vectors.json is this package's golden file: the inputs (the first ones made by the Python
// generator of the port, the later ones by goVectors) and the outcome this implementation gives each.
// `go test ./internal/extension -run TestUpdate -update` rewrites the outcomes; review the diff.
var update = flag.Bool("update", false, "rewrite testdata/vectors.json from this implementation")

const vectorFile = "testdata/vectors.json"

// expect is an outcome: a value, or an error with its text and, for a refused package, its code.
type expect struct {
	Value json.RawMessage `json:"value,omitempty"`
	Error *string         `json:"error,omitempty"`
	Code  string          `json:"code,omitempty"`
}

func outcome(t *testing.T, got any, err error) expect {
	t.Helper()
	if err != nil {
		text := err.Error()
		var code string
		if e, ok := err.(*Error); ok {
			code = e.Code
		}
		return expect{Error: &text, Code: code}
	}
	return expect{Value: json.RawMessage(vectortest.Canonical(t, got))}
}

func check(t *testing.T, name string, want expect, got any, err error) {
	t.Helper()
	have := outcome(t, got, err)
	switch {
	case want.Error == nil && have.Error != nil:
		t.Errorf("%s: unexpected error %s", name, *have.Error)
	case want.Error != nil && have.Error == nil:
		t.Errorf("%s: no error, want %s", name, *want.Error)
	case want.Error != nil && (*want.Error != *have.Error || want.Code != have.Code):
		t.Errorf("%s:\n want %s %s\n have %s %s", name, want.Code, *want.Error, have.Code, *have.Error)
	case want.Error == nil && vectortest.Canonical(t, want.Value) != vectortest.Canonical(t, have.Value):
		t.Errorf("%s:\n want %s\n have %s", name, want.Value, have.Value)
	}
}

func decode(t *testing.T, encoded string) []byte {
	t.Helper()
	data, err := base64.StdEncoding.DecodeString(encoded)
	if err != nil {
		t.Fatal(err)
	}
	return data
}

func write(t *testing.T, name, encoded string) string {
	t.Helper()
	path := filepath.Join(t.TempDir(), name)
	if err := os.WriteFile(path, decode(t, encoded), 0o600); err != nil {
		t.Fatal(err)
	}
	return path
}

func value(e *Extension) map[string]any {
	var group, signature any
	if e.Group != "" {
		group = e.Group
	}
	if e.Signature != nil {
		signature = *e.Signature
	}
	packages := [][]any{}
	for _, p := range e.Packages {
		packages = append(packages, []any{p.File, p.SHA256, p.Bytes})
	}
	licenses := e.Licenses
	if licenses == nil {
		licenses = []string{}
	}
	return map[string]any{"id": e.ID, "name": e.Name, "version": e.Version, "description": e.Description,
		"group": group, "openwrt": e.OpenWrt, "arch": e.Arch, "platforms": e.Platforms, "packages": packages,
		"world": e.World, "sources": e.Sources, "licenses": licenses, "signature": signature,
		"manifest_sha256": e.ManifestSHA256, "payload_bytes": e.PayloadBytes(), "record": e.Record()}
}

type loadVector struct {
	Name   string `json:"name"`
	Zip    string `json:"zip"`
	Expect expect `json:"expect"`
}

type vectors struct {
	Load          []loadVector `json:"load"`
	Compatibility []struct {
		Name   string    `json:"name"`
		Zip    string    `json:"zip"`
		Target [3]string `json:"target"`
		Expect expect    `json:"expect"`
	} `json:"compatibility"`
	Groups []struct {
		Name       string       `json:"name"`
		Extensions [][2]*string `json:"extensions"`
		Choices    [][2]any     `json:"choices"`
		Expect     expect       `json:"expect"`
	} `json:"groups"`
	Origin []struct {
		Name          string  `json:"name"`
		Zip           string  `json:"zip"`
		Signers       string  `json:"signers"`
		AllowUnsigned bool    `json:"allow_unsigned"`
		Replacement   *string `json:"replacement"`
		Expect        expect  `json:"expect"`
	} `json:"origin"`
	PayloadTarget []struct {
		Name   string `json:"name"`
		TarGz  string `json:"tar_gz"`
		Expect expect `json:"expect"`
	} `json:"payload_target"`
}

func load(t *testing.T) vectors {
	var v vectors
	vectortest.Load(t, vectorFile, &v)
	if len(v.Load) == 0 || len(v.Origin) == 0 || len(v.PayloadTarget) == 0 {
		t.Fatal("no vectors")
	}
	return v
}

func loadOutcome(t *testing.T, encoded string) (any, error) {
	ext, err := Load(write(t, "x.fusion-ext.zip", encoded))
	if err != nil {
		return nil, err
	}
	return value(ext), nil
}

func groupList(extensions [][2]*string) []*Extension {
	var list []*Extension
	for _, e := range extensions {
		id := *e[0]
		ext := &Extension{ID: id, Name: strings.ToUpper(id[:1]) + id[1:]}
		if e[1] != nil {
			ext.Group = *e[1]
		}
		list = append(list, ext)
	}
	return list
}

func groupChoices(list []*Extension) [][2]any {
	choices := [][2]any{}
	for _, g := range GroupChoices(list) {
		ids := []any{}
		for _, m := range g.Members {
			ids = append(ids, m.ID)
		}
		choices = append(choices, [2]any{g.Name, ids})
	}
	return choices
}

func originOutcome(t *testing.T, zipData string, replacement *string, signers string, allowUnsigned bool) (any, error) {
	ext, err := Load(write(t, "x.fusion-ext.zip", zipData))
	if err != nil {
		t.Fatal(err)
	}
	if replacement != nil {
		ext.Path = write(t, "later.fusion-ext.zip", *replacement)
	}
	principal, err := CheckOrigin(ext, signers, allowUnsigned, "--allow-unsigned-extension", time.Now())
	if principal == "" {
		return nil, err
	}
	return principal, err
}

func targetOutcome(t *testing.T, tarGz string) (any, error) {
	target, err := PayloadTarget(write(t, "mu300-openwrt.tar.gz", tarGz))
	return []string{target.OpenWrt, target.Arch, target.Platform}, err
}

func TestLoad(t *testing.T) {
	for _, v := range load(t).Load {
		got, err := loadOutcome(t, v.Zip)
		check(t, v.Name, v.Expect, got, err)
	}
}

func TestCompatibility(t *testing.T) {
	for _, v := range load(t).Compatibility {
		ext, err := Load(write(t, "x.fusion-ext.zip", v.Zip))
		if err != nil {
			t.Fatal(v.Name, err)
		}
		check(t, v.Name, v.Expect, nil, CheckCompatibility(ext, v.Target[0], v.Target[1], v.Target[2]))
	}
}

func TestGroups(t *testing.T) {
	for _, v := range load(t).Groups {
		list := groupList(v.Extensions)
		if a, b := vectortest.Canonical(t, v.Choices), vectortest.Canonical(t, groupChoices(list)); a != b {
			t.Errorf("%s: group choices want %s have %s", v.Name, a, b)
		}
		check(t, v.Name, v.Expect, nil, CheckGroups(list))
	}
}

func TestOrigin(t *testing.T) {
	for _, v := range load(t).Origin {
		got, err := originOutcome(t, v.Zip, v.Replacement, v.Signers, v.AllowUnsigned)
		check(t, v.Name, v.Expect, got, err)
	}
}

func TestPayloadTarget(t *testing.T) {
	for _, v := range load(t).PayloadTarget {
		got, err := targetOutcome(t, v.TarGz)
		check(t, v.Name, v.Expect, got, err)
	}
}

// TestUpdate rewrites the golden file with -update: goVectors' inputs added or replaced, every outcome
// decided by this implementation.
func TestUpdate(t *testing.T) {
	if !*update {
		t.Skip("-update not given")
	}
	v := load(t)
	at := map[string]int{}
	for i, l := range v.Load {
		at[l.Name] = i
	}
	for _, made := range goVectors(t, v.Load) {
		if i, ok := at[made.Name]; ok {
			v.Load[i] = made
		} else {
			v.Load = append(v.Load, made)
		}
	}
	for i := range v.Load {
		got, err := loadOutcome(t, v.Load[i].Zip)
		v.Load[i].Expect = outcome(t, got, err)
	}
	for i, c := range v.Compatibility {
		ext, err := Load(write(t, "x.fusion-ext.zip", c.Zip))
		if err != nil {
			t.Fatal(c.Name, err)
		}
		v.Compatibility[i].Expect = outcome(t, nil, CheckCompatibility(ext, c.Target[0], c.Target[1], c.Target[2]))
	}
	for i, g := range v.Groups {
		list := groupList(g.Extensions)
		v.Groups[i].Choices = groupChoices(list)
		v.Groups[i].Expect = outcome(t, nil, CheckGroups(list))
	}
	for i, o := range v.Origin {
		got, err := originOutcome(t, o.Zip, o.Replacement, o.Signers, o.AllowUnsigned)
		v.Origin[i].Expect = outcome(t, got, err)
	}
	for i, p := range v.PayloadTarget {
		got, err := targetOutcome(t, p.TarGz)
		v.PayloadTarget[i].Expect = outcome(t, got, err)
	}
	var b bytes.Buffer
	e := json.NewEncoder(&b)
	e.SetEscapeHTML(false)
	e.SetIndent("", " ")
	file := struct {
		Source  string  `json:"source"`
		Vectors vectors `json:"vectors"`
	}{"installer/engine/internal/extension/extension_test.go (go test -run TestUpdate -update)", v}
	if err := e.Encode(file); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(vectorFile, b.Bytes(), 0o644); err != nil {
		t.Fatal(err)
	}
}

// ---- the inputs goVectors makes from stored ones: the archive and manifest rules of this reader

// layout is where a ZIP's records are: its end record and each member's central and local header.
type layout struct {
	end     int
	central map[string]int
	local   map[string]int
}

func layoutOf(t *testing.T, data []byte) layout {
	t.Helper()
	le := binary.LittleEndian
	end := len(data) - endLength // the stored archives have no comment
	if le.Uint32(data[end:]) != endRecord {
		t.Fatal("no end record")
	}
	l := layout{end: end, central: map[string]int{}, local: map[string]int{}}
	q := int(le.Uint32(data[end+16:]))
	for n := 0; n < int(le.Uint16(data[end+10:])); n++ {
		nameLength := int(le.Uint16(data[q+28:]))
		name := string(data[q+centralLength : q+centralLength+nameLength])
		l.central[name], l.local[name] = q, int(le.Uint32(data[q+42:]))
		q += centralLength + nameLength + int(le.Uint16(data[q+30:])) + int(le.Uint16(data[q+32:]))
	}
	return l
}

// renamed is DATA with member OLD renamed to NEW (the same length) in both headers, FLAGS set in both.
func renamed(t *testing.T, data []byte, old, new string, flags uint16) []byte {
	t.Helper()
	if len(old) != len(new) {
		t.Fatal("renamed: lengths differ")
	}
	out := append([]byte(nil), data...)
	l := layoutOf(t, out)
	c, h := l.central[old], l.local[old]
	copy(out[c+centralLength:], new)
	copy(out[h+localLength:], new)
	le := binary.LittleEndian
	le.PutUint16(out[c+8:], le.Uint16(out[c+8:])|flags)
	le.PutUint16(out[h+6:], le.Uint16(out[h+6:])|flags)
	return out
}

// rebuilt is DATA's members written again by archive/zip (deflated, 0644, a fixed date), extension.json
// replaced by MANIFEST.
func rebuilt(t *testing.T, data, manifest []byte) []byte {
	t.Helper()
	r, err := zip.NewReader(bytes.NewReader(data), int64(len(data)))
	if err != nil {
		t.Fatal(err)
	}
	var out bytes.Buffer
	w := zip.NewWriter(&out)
	for _, f := range r.File {
		header := &zip.FileHeader{Name: f.Name, Method: zip.Deflate, Modified: time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC)}
		header.SetMode(0o644)
		dst, err := w.CreateHeader(header)
		if err != nil {
			t.Fatal(err)
		}
		content := manifest
		if f.Name != Manifest {
			src, err := f.Open()
			if err != nil {
				t.Fatal(err)
			}
			content, err = io.ReadAll(src)
			src.Close()
			if err != nil {
				t.Fatal(err)
			}
		}
		if _, err := dst.Write(content); err != nil {
			t.Fatal(err)
		}
	}
	if err := w.Close(); err != nil {
		t.Fatal(err)
	}
	return out.Bytes()
}

func member(t *testing.T, data []byte, name string) []byte {
	t.Helper()
	r, err := zip.NewReader(bytes.NewReader(data), int64(len(data)))
	if err != nil {
		t.Fatal(err)
	}
	f, err := r.Open(name)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	content, err := io.ReadAll(f)
	if err != nil {
		t.Fatal(err)
	}
	return content
}

// goVectors are the inputs for the rules this reader adds to the ported ones, made from the stored
// vectors "good" and "stored, no license".
func goVectors(t *testing.T, stored []loadVector) []loadVector {
	t.Helper()
	var good, plain []byte
	for _, v := range stored {
		switch v.Name {
		case "good":
			good = decode(t, v.Zip)
		case "stored, no license":
			plain = decode(t, v.Zip)
		}
	}
	if good == nil || plain == nil {
		t.Fatal("goVectors: the stored base vectors are missing")
	}
	le := binary.LittleEndian
	edit := func(data []byte, change func(out []byte, l layout)) []byte {
		out := append([]byte(nil), data...)
		change(out, layoutOf(t, out))
		return out
	}
	const apk, license = "apk/alpha-1.0-r1.apk", "LICENSES/alpha.txt"
	manifest := member(t, good, Manifest)
	if !bytes.Contains(manifest, []byte(`"bytes": 440}`)) || !bytes.Contains(manifest, []byte(`"name": "Alpha"`)) {
		t.Fatal("goVectors: the manifest changed")
	}
	made := map[string][]byte{
		"a non-ASCII UTF-8 name":     renamed(t, good, license, "LICENSES/alph\xc3\xa9txt", 0x800),
		"a space in a name":          renamed(t, good, license, "LICENSES/alpha txt", 0),
		"bytes after the end record": append(append([]byte(nil), good...), 'x'),
		"bytes before the archive":   append([]byte("prefix"), good...),
		"a ZIP64 end record":         edit(good, func(out []byte, l layout) { le.PutUint32(out[l.end+16:], 0xffffffff) }),
		"split over disks":           edit(good, func(out []byte, l layout) { le.PutUint16(out[l.end+4:], 1) }),
		"more members than allowed": edit(good, func(out []byte, l layout) {
			le.PutUint16(out[l.end+8:], maxMembers+1)
			le.PutUint16(out[l.end+10:], maxMembers+1)
		}),
		"a member the end record does not count": edit(good, func(out []byte, l layout) {
			n := le.Uint16(out[l.end+10:]) - 1
			le.PutUint16(out[l.end+8:], n)
			le.PutUint16(out[l.end+10:], n)
		}),
		"a stored member with two sizes": edit(plain, func(out []byte, l layout) {
			c := l.central[Manifest]
			le.PutUint32(out[c+24:], le.Uint32(out[c+24:])+1)
		}),
		"overlapping members": edit(good, func(out []byte, l layout) {
			c := l.central[Manifest]
			le.PutUint32(out[c+20:], le.Uint32(out[c+20:])+1000)
		}),
		"a stored APK with another CRC": edit(plain, func(out []byte, l layout) {
			h := l.local[apk]
			out[h+localLength+int(le.Uint16(out[h+26:]))+int(le.Uint16(out[h+28:]))] ^= 1
		}),
		"manifest key twice in a package": rebuilt(t, good, bytes.Replace(manifest, []byte(`"bytes": 440}`),
			[]byte(`"bytes": 440, "bytes": 440}`), 1)),
		"manifest followed by more JSON": rebuilt(t, good, append(append([]byte(nil), manifest...), " {}"...)),
		"manifest name of information separators": rebuilt(t, good, bytes.Replace(manifest, []byte(`"name": "Alpha"`),
			[]byte(`"name": "\u001c\u001f"`), 1)),
		"manifest rebuilt by archive/zip": rebuilt(t, good, manifest),
	}
	var out []loadVector
	for _, name := range []string{"a non-ASCII UTF-8 name", "a space in a name", "bytes after the end record",
		"bytes before the archive", "a ZIP64 end record", "split over disks", "more members than allowed",
		"a member the end record does not count", "a stored member with two sizes", "overlapping members",
		"a stored APK with another CRC", "manifest key twice in a package", "manifest followed by more JSON",
		"manifest name of information separators", "manifest rebuilt by archive/zip"} {
		out = append(out, loadVector{Name: name, Zip: base64.StdEncoding.EncodeToString(made[name])})
	}
	if len(out) != len(made) {
		t.Fatal("goVectors: a vector without an order")
	}
	return out
}

func TestSafeMember(t *testing.T) {
	for _, bad := range []string{`apk\evil.apk`, `..\x`, "a/../b", "/abs", "C:x", "", "a\x00b", "./x", "a//b",
		"LICENSES/\xc3\xa9", "LICENSES/\x7f", "LICENSES/\xff", "LICENSES/\tx"} {
		if safeMember(bad) {
			t.Errorf("%q accepted", bad)
		}
	}
	for _, good := range []string{"extension.json", "apk/a.apk", "LICENSES/", "LICENSES/a/b.txt", "LICENSES//",
		"LICENSES/a b~!.txt"} {
		if !safeMember(good) {
			t.Errorf("%q refused", good)
		}
	}
}

// The manifest's JSON: one value, valid UTF-8, no key twice at any depth; numbers kept as written.
func TestDecodeManifest(t *testing.T) {
	v, err := decodeManifest([]byte(` {"a": [1, 1.0, -0, {"b": null}], "c": "\u00e9"} `))
	if err != nil || shown(v) != `{"a":[1,1.0,-0,{"b":null}],"c":"é"}` {
		t.Fatalf("decoded %s %v", shown(v), err)
	}
	for _, bad := range []string{`{"a": 1, "a": 1}`, `{"a": {"b": 1, "b": 2}}`, `[{"x": 1, "x": 1}]`, `{} {}`, `{`, ``,
		"\xef\xbb\xbf{}", "{\"a\": \"\xff\"}"} {
		if _, err := decodeManifest([]byte(bad)); err == nil {
			t.Errorf("%q decoded", bad)
		}
	}
	if _, err := decodeManifest([]byte(`{"a": 1, "a": 1}`)); err == nil || err.Error() != `the key "a" appears twice in an object` {
		t.Errorf("repeated key: %v", err)
	}
	if n, ok := wholeNumber(json.Number("1")); !ok || n != 1 {
		t.Error("1")
	}
	for _, bad := range []any{json.Number("1.0"), json.Number("1e0"), json.Number("99999999999999999999"), true, "1", nil} {
		if _, ok := wholeNumber(bad); ok {
			t.Errorf("%v is a whole number", bad)
		}
	}
}

// Blank text: Go's white space and the information separators that Python's str.strip() also removes.
func TestBlank(t *testing.T) {
	for _, s := range []string{"", " ", "\t\r\n", "\x1c\x1d\x1e\x1f", " 　"} {
		if !blank(s) {
			t.Errorf("%q is not blank", s)
		}
	}
	for _, s := range []string{"a", " a ", "\x1b", "\x00"} {
		if blank(s) {
			t.Errorf("%q is blank", s)
		}
	}
}

// An extension refusal has the fault kind of its code; its message is the text alone.
func TestFaultKind(t *testing.T) {
	for code, kind := range map[string]fault.Kind{CodeFormat: fault.ExtensionFormat, CodeIntegrity: fault.ExtensionIntegrity,
		CodeIncompatible: fault.ExtensionIncompatible, CodeConflict: fault.ExtensionConflict, CodeOrigin: fault.ExtensionOrigin,
		"other": fault.Extension} {
		err := error(&Error{Code: code, Message: "m"})
		if got := fault.Of(err); got != kind || err.Error() != "m" {
			t.Errorf("%s: %s %q", code, got, err.Error())
		}
	}
}
