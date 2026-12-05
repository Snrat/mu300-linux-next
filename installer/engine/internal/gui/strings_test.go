package gui

import (
	"regexp"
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
