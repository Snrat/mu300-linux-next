package canon

import (
	"encoding/json"
	"testing"
)

type ordered struct {
	B string `json:"b"`
	A int64  `json:"a"`
}

// Keys are sorted at every level, numbers keep their text, nothing is escaped for HTML; for ASCII text this
// is also what Python's json.dumps(sort_keys=True, separators=(',', ':')) writes.
func TestJSON(t *testing.T) {
	v := map[string]any{"z": []any{ordered{"x<y&z", 2}, json.Number("1.50")}, "a": map[string]any{"d": nil, "c": true},
		"format": 1}
	got, err := JSON(v)
	want := `{"a":{"c":true,"d":null},"format":1,"z":[{"a":2,"b":"x<y&z"},1.50]}`
	if err != nil || string(got) != want {
		t.Fatalf("%s %v\nwant %s", got, err, want)
	}
	if !Equal(map[string]any{"a": int64(5), "b": "t"}, map[string]any{"b": "t", "a": json.Number("5")}) ||
		Equal(map[string]any{"a": 1}, map[string]any{"a": 2}) {
		t.Error("equal")
	}
	if _, err := JSON(func() {}); err == nil || Equal(func() {}, func() {}) {
		t.Error("a value JSON cannot hold")
	}
}

// Every character above U+007E becomes an escape, as json.dumps writes it with ensure_ascii.
func TestASCII(t *testing.T) {
	got, err := ASCII(map[string]any{"p": "donn\u00e9es \u2028\U0001f600~\x7f<", "n": json.Number("420")})
	u := func(hex string) string { return string(rune(92)) + "u" + hex } // a JSON escape
	want := `{"n":420,"p":"donn` + u("00e9") + `es ` + u("2028") + u("d83d") + u("de00") + `~` + u("007f") + `<"}`
	if err != nil || string(got) != want {
		t.Fatalf("%s %v\nwant %s", got, err, want)
	}
	if _, err := ASCII(func() {}); err == nil {
		t.Error("a value JSON cannot hold")
	}
}
