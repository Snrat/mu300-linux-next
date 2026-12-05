package sh

import (
	"reflect"
	"testing"
)

// A word is left as it is when it is safe in a shell, otherwise single-quoted.
func TestQuote(t *testing.T) {
	for in, want := range map[string]string{
		"":                        "''",
		"/data/local/tmp/a-b_c.d": "/data/local/tmp/a-b_c.d",
		"user@host:1,2+3=4%":      "user@host:1,2+3=4%",
		"two words":               "'two words'",
		"it's":                    `'it'"'"'s'`,
		"$(x)":                    "'$(x)'",
		"中":                       "'中'",
	} {
		if got := Quote(in); got != want {
			t.Errorf("%q: %s, want %s", in, got, want)
		}
	}
}

// Output lines end at "\n" (or "\r\n"); a final newline adds no empty line.
func TestLines(t *testing.T) {
	for in, want := range map[string][]string{
		"":              nil,
		"a":             {"a"},
		"a\nb\n":        {"a", "b"},
		"a\r\nb\r\n":    {"a", "b"},
		"a\n\nb":        {"a", "", "b"},
		"\n":            {""},
		"a b\tc\x1cd\n": {"a b\tc\x1cd"},
	} {
		if got := Lines(in); !reflect.DeepEqual(got, want) {
			t.Errorf("%q: %q, want %q", in, got, want)
		}
	}
}
