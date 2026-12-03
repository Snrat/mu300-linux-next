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

// The expected texts are repr(str) from CPython 3.14.
func TestReprMatchesPython(t *testing.T) {
	cases := map[string]string{
		"plain":                        `'plain'`,
		"it's":                         `"it's"`,
		`say "hi"`:                     `'say "hi"'`,
		`both ' and "`:                 `'both \' and "'`,
		`back\slash`:                   `'back\\slash'`,
		"ctl\x01\x1f\x7f":              `'ctl\x01\x1f\x7f'`,
		"nbsp\u00a0 zw\u200b ls\u2028": `'nbsp\xa0 zw\u200b ls\u2028'`,
		"\u4e2d\u6587 \u00e9":          "'\u4e2d\u6587 \u00e9'",
		"\U0001f600 \U000e0001":        "'\U0001f600 \\U000e0001'",
	}
	for in, want := range cases {
		if got := Repr(in); got != want {
			t.Errorf("%q: got %s, want %s", in, got, want)
		}
	}
}

// The expected texts are re.escape(str) from CPython 3.12.
func TestReEscapeMatchesPython(t *testing.T) {
	cases := map[string]string{
		"/data/local/tmp/mu300-desktop-0123456789ab/run.sh": `/data/local/tmp/mu300\-desktop\-0123456789ab/run\.sh`,
		"a b\tc()[]{}?*+-|^$" + `\` + ".&~#":                `a\ b\` + "\t" + `c\(\)\[\]\{\}\?\*\+\-\|\^\$\\\.\&\~\#`,
		"x\n\r\v\f!\"%',/:;<=>@_`中":                         `x\` + "\n" + `\` + "\r" + `\` + "\v" + `\` + "\f" + "!\"%',/:;<=>@_`中",
	}
	for in, want := range cases {
		if got := ReEscape(in); got != want {
			t.Errorf("%q: got %q, want %q", in, got, want)
		}
	}
}
