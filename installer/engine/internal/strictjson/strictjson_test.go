package strictjson

import (
	"encoding/json"
	"testing"
)

// One value, valid UTF-8, no key twice at any depth; numbers kept as written.
func TestDecode(t *testing.T) {
	v, err := Decode([]byte(` {"a": [1, 1.0, -0, {"b": null}], "c": "\u00e9", "d": "<&>"} `))
	if err != nil || Shown(v) != `{"a":[1,1.0,-0,{"b":null}],"c":"é","d":"<&>"}` {
		t.Fatalf("decoded %s %v", Shown(v), err)
	}
	for _, bad := range []string{`{"a": 1, "a": 1}`, `{"a": {"b": 1, "b": 2}}`, `[{"x": 1, "x": 1}]`, `{} {}`, `{`, ``,
		"\xef\xbb\xbf{}", "{\"a\": \"\xff\"}", `NaN`, `{"a": Infinity}`} {
		if _, err := Decode([]byte(bad)); err == nil {
			t.Errorf("%q decoded", bad)
		}
	}
	if _, err := Decode([]byte(`{"a": 1, "a": 1}`)); err == nil || err.Error() != `the key "a" appears twice in an object` {
		t.Errorf("repeated key: %v", err)
	}
	if _, err := Decode([]byte("{\"a\": \"\xff\"}")); err == nil || err.Error() != "not UTF-8" {
		t.Errorf("invalid UTF-8: %v", err)
	}
}

func TestWholeNumber(t *testing.T) {
	for text, want := range map[string]int64{"1": 1, "-0": 0, "9223372036854775807": 1<<63 - 1} {
		if n, ok := WholeNumber(json.Number(text)); !ok || n != want {
			t.Errorf("%s: %d %v", text, n, ok)
		}
	}
	for _, bad := range []any{json.Number("1.0"), json.Number("1e0"), json.Number("1E0"), json.Number("99999999999999999999"),
		true, "1", nil, 1} {
		if _, ok := WholeNumber(bad); ok {
			t.Errorf("%v is a whole number", bad)
		}
	}
}

func TestShown(t *testing.T) {
	for want, v := range map[string]any{`true`: true, `null`: nil, `"1"`: "1", `[1,"a",null]`: []any{json.Number("1"), "a", nil},
		`1.5e+20`: json.Number("1.5e+20"), `{"a":1,"b":2}`: map[string]any{"b": json.Number("2"), "a": json.Number("1")}} {
		if got := Shown(v); got != want {
			t.Errorf("shown %s, want %s", got, want)
		}
	}
}
