package extension

import (
	"encoding/base64"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/vectortest"
)

// expect is a vector's outcome in Python: a value, or an error with its ExtensionError code (nil for an
// exception from outside extension.py) and its text, compared when Exact.
type expect struct {
	Value json.RawMessage `json:"value"`
	Error *string         `json:"error"`
	Code  *string         `json:"code"`
	Exact bool            `json:"exact"`
}

func check(t *testing.T, name string, want expect, got any, err error) {
	t.Helper()
	if want.Error == nil {
		if err != nil {
			t.Errorf("%s: unexpected error %v", name, err)
			return
		}
		var value any
		if err := json.Unmarshal(want.Value, &value); err != nil {
			t.Fatal(err)
		}
		if a, b := vectortest.Canonical(t, value), vectortest.Canonical(t, got); a != b {
			t.Errorf("%s:\n python %s\n go     %s", name, a, b)
		}
		return
	}
	if err == nil {
		t.Errorf("%s: no error, Python refused: %s", name, *want.Error)
		return
	}
	var e *Error
	switch {
	case want.Code == nil && errors.As(err, &e):
		t.Errorf("%s: an ExtensionError (%v); Python raised from outside extension.py: %s", name, err, *want.Error)
	case want.Code != nil && (!errors.As(err, &e) || e.Code != *want.Code):
		t.Errorf("%s: %v, Python %s: %s", name, err, *want.Code, *want.Error)
	case want.Exact && err.Error() != *want.Error:
		t.Errorf("%s:\n python %s\n go     %s", name, *want.Error, err.Error())
	}
}

func write(t *testing.T, name, encoded string) string {
	t.Helper()
	data, err := base64.StdEncoding.DecodeString(encoded)
	if err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(t.TempDir(), name)
	if err := os.WriteFile(path, data, 0o600); err != nil {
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

type vectors struct {
	Load []struct {
		Name   string `json:"name"`
		Zip    string `json:"zip"`
		Expect expect `json:"expect"`
	} `json:"load"`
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
	vectortest.Load(t, filepath.Join("testdata", "vectors.json"), &v)
	if len(v.Load) == 0 || len(v.Origin) == 0 || len(v.PayloadTarget) == 0 {
		t.Fatal("no vectors")
	}
	return v
}

// testdata/vectors.json: installer/engine/vectors/generate.py extension, decided by extension.py.
func TestLoad(t *testing.T) {
	for _, v := range load(t).Load {
		ext, err := Load(write(t, "x.fusion-ext.zip", v.Zip))
		var got any
		if err == nil {
			got = value(ext)
		}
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
		var list []*Extension
		for _, e := range v.Extensions {
			id := *e[0]
			ext := &Extension{ID: id, Name: strings.ToUpper(id[:1]) + id[1:]}
			if e[1] != nil {
				ext.Group = *e[1]
			}
			list = append(list, ext)
		}
		choices := [][2]any{}
		for _, g := range GroupChoices(list) {
			ids := []any{}
			for _, m := range g.Members {
				ids = append(ids, m.ID)
			}
			choices = append(choices, [2]any{g.Name, ids})
		}
		if a, b := vectortest.Canonical(t, v.Choices), vectortest.Canonical(t, choices); a != b {
			t.Errorf("%s: group choices python %s go %s", v.Name, a, b)
		}
		check(t, v.Name, v.Expect, nil, CheckGroups(list))
	}
}

func TestOrigin(t *testing.T) {
	for _, v := range load(t).Origin {
		ext, err := Load(write(t, "x.fusion-ext.zip", v.Zip))
		if err != nil {
			t.Fatal(v.Name, err)
		}
		if v.Replacement != nil {
			ext.Path = write(t, "later.fusion-ext.zip", *v.Replacement)
		}
		principal, err := CheckOrigin(ext, v.Signers, v.AllowUnsigned, "--allow-unsigned-extension", time.Now())
		var got any
		if principal != "" {
			got = principal
		}
		check(t, v.Name, v.Expect, got, err)
	}
}

func TestPayloadTarget(t *testing.T) {
	for _, v := range load(t).PayloadTarget {
		target, err := PayloadTarget(write(t, "mu300-openwrt.tar.gz", v.TarGz))
		check(t, v.Name, v.Expect, []string{target.OpenWrt, target.Arch, target.Platform}, err)
	}
}

// Python's limits that a vector would make too large: more than 4096 members.
func TestTooManyMembers(t *testing.T) {
	a := &archive{members: make([]member, maxMembers+1)}
	if _, _, err := a.validateMembers(); err == nil || !strings.HasPrefix(err.Error(), "Too many files in the package") {
		t.Fatal(err)
	}
}

func TestSafeMember(t *testing.T) {
	for _, bad := range []string{`apk\evil.apk`, `..\x`, "a/../b", "/abs", "C:x", "", "a\x00b", "./x", "a//b"} {
		if safeMember(bad) {
			t.Errorf("%q accepted", bad)
		}
	}
	for _, good := range []string{"extension.json", "apk/a.apk", "LICENSES/", "LICENSES/a/b.txt", "LICENSES//"} {
		if !safeMember(good) {
			t.Errorf("%q refused", good)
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
