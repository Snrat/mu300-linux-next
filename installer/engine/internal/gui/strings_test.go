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
