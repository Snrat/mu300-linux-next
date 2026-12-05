package gui

import (
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"
)

var verb = regexp.MustCompile(`%[-+# 0-9.]*[a-zA-Z]`)

// Every text exists in both languages with the same format verbs.
func TestTextsInBothLanguages(t *testing.T) {
	for key, text := range zh {
		other, ok := en[key]
		if !ok {
			t.Errorf("%s has no English text", key)
			continue
		}
		a, b := verb.FindAllString(text, -1), verb.FindAllString(other, -1)
		if len(a) != len(b) {
			t.Errorf("%s: verbs %v in Chinese, %v in English", key, a, b)
			continue
		}
		for i := range a {
			if a[i] != b[i] {
				t.Errorf("%s: verb %d is %s in Chinese, %s in English", key, i, a[i], b[i])
			}
		}
	}
	for key := range en {
		if _, ok := zh[key]; !ok {
			t.Errorf("%s has no Chinese text", key)
		}
	}
}

// The keys the code derives (status., stage., method., notice., purpose.) exist.
func TestDerivedKeys(t *testing.T) {
	for _, status := range []string{"running", "waiting_user", "waiting_device", "failed", "completed", "cancelled", "ready"} {
		if _, ok := zh["status."+status]; !ok {
			t.Errorf("status %s has no text", status)
		}
	}
	for _, p := range Purposes {
		for _, key := range []string{"purpose." + p, "purpose." + p + ".desc"} {
			if _, ok := zh[key]; !ok {
				t.Errorf("%s has no text", key)
			}
		}
	}
	for _, method := range OtherMethods {
		for _, key := range []string{"method." + method, "method." + method + ".desc"} {
			if _, ok := zh[key]; !ok {
				t.Errorf("%s has no text", key)
			}
		}
	}
	for _, mode := range []string{"update", "rollback"} {
		if _, ok := zh["remote."+mode+".title"]; !ok {
			t.Errorf("remote %s has no title", mode)
		}
	}
	if Chinese.T("no.such.key") != "no.such.key" {
		t.Error("a missing text shows its key")
	}
}

// usedKey is a text key written literally in the source: l.T("key"), Lang.T("key"), m.Say(kind, "key"),
// m.refuse("key") and the like.
var usedKey = regexp.MustCompile(`(?:(?:\.T|refuse)\(|Say\("[a-z]+", )"([a-z][a-z0-9_.]*)"`)

// Every key the code writes literally has a text in both languages (a missing one would show itself).
func TestUsedKeysHaveTexts(t *testing.T) {
	files, _ := filepath.Glob("*.go")
	more, _ := filepath.Glob("window/*.go")
	for _, name := range append(files, more...) {
		if strings.HasSuffix(name, "_test.go") {
			continue
		}
		data, err := os.ReadFile(name)
		if err != nil {
			t.Fatal(err)
		}
		for _, match := range usedKey.FindAllStringSubmatch(string(data), -1) {
			key := match[1]
			if strings.HasSuffix(key, ".") {
				continue // a prefix the code completes
			}
			if _, ok := zh[key]; !ok {
				t.Errorf("%s uses %q, which has no text", name, key)
			}
		}
	}
}
