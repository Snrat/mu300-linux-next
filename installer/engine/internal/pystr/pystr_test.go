package pystr

import (
	"reflect"
	"testing"
)

func TestStripMatchesPython(t *testing.T) {
	// "\x1c\x1d\x1e\x1f \t\n\r\v\f\x85\xa0" are all whitespace to Python's str.strip()
	if got := Strip("\x1c\x1f \t\u0085\u00a0MU300\u2028\n"); got != "MU300" {
		t.Fatalf("%q", got)
	}
	if got := Strip("\u200bx"); got != "\u200bx" {
		t.Fatalf("zero-width space is not whitespace in Python: %q", got)
	}
}

func TestSplitLinesMatchesPython(t *testing.T) {
	cases := map[string][]string{
		"a\nb":          {"a", "b"},
		"a\r\nb\r":      {"a", "b"},
		"a\n\nb\n":      {"a", "", "b"},
		"":              nil,
		"a\x1cb\u2028c": {"a", "b", "c"},
		"a\x1fb":        {"a\x1fb"}, // \x1f is whitespace but not a line break
	}
	for in, want := range cases {
		if got := SplitLines(in); !reflect.DeepEqual(got, want) {
			t.Errorf("%q: %q, want %q", in, got, want)
		}
	}
}
