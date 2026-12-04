package omap

import (
	"bytes"
	"encoding/json"
	"testing"
)

// encode is how the engine writes JSON (records, identity.json, protocol messages): no HTML escaping.
func written(t *testing.T, v any, indent bool) string {
	var b bytes.Buffer
	e := json.NewEncoder(&b)
	e.SetEscapeHTML(false)
	if indent {
		e.SetIndent("", "  ")
	}
	if err := e.Encode(v); err != nil {
		t.Fatal(err)
	}
	return string(bytes.TrimSuffix(b.Bytes(), []byte{'\n'}))
}

func TestOrderAndPythonDictSemantics(t *testing.T) {
	m := Of("b", 1, "a", "x<y&z", "c", []int{})
	m.Set("b", 2) // an existing key keeps its place
	m.Set("d", Of("z", true, "y", nil))
	m.Delete("c")
	if got, want := written(t, m, false), `{"b":2,"a":"x<y&z","d":{"z":true,"y":null}}`; got != want {
		t.Errorf("got %s, want %s", got, want)
	}
	// json.dump(indent=2) of the same dict
	want := "{\n  \"b\": 2,\n  \"a\": \"x<y&z\",\n  \"d\": {\n    \"z\": true,\n    \"y\": null\n  }\n}"
	if got := written(t, m, true); got != want {
		t.Errorf("indented:\n%s", got)
	}
	if keys := m.Keys(); len(keys) != 3 || keys[0] != "b" || keys[2] != "d" {
		t.Errorf("keys %v", keys)
	}
}

// A map read back keeps every object's key order, numbers as written.
func TestUnmarshalKeepsOrder(t *testing.T) {
	text := `{"z":1,"a":{"y":2.50,"b":[{"k":null,"c":"x"},3]},"m":true}`
	var m Map
	if err := json.Unmarshal([]byte(text), &m); err != nil {
		t.Fatal(err)
	}
	if got := written(t, &m, false); got != text {
		t.Fatalf("round trip: %s", got)
	}
	if n, ok := m.Value("z").(json.Number); !ok || n.String() != "1" {
		t.Errorf("number: %#v", m.Value("z"))
	}
	if inner, ok := m.Value("a").(*Map); !ok || inner.Keys()[0] != "y" {
		t.Errorf("nested: %#v", m.Value("a"))
	}
	for _, bad := range []string{`[1]`, `{"a":`, `"x"`} {
		var other Map
		if err := json.Unmarshal([]byte(bad), &other); err == nil {
			t.Errorf("%s: no error", bad)
		}
	}
}
