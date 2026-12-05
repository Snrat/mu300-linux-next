package pystr

import "testing"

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
