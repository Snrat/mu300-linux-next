package storage

import (
	"encoding/json"
	"reflect"
	"strings"
	"testing"
)

// An inventory keeps text and whole numbers apart, keeps its keys in the order they were first set, writes
// them in that order and reads back only text and whole numbers, in the object's order.
func TestInventory(t *testing.T) {
	var zero Inventory
	if !zero.IsZero() || zero.String("NODE") != "" || zero.Int("SIZE") != 0 || zero.Value("NODE") != nil || zero.Len() != 0 ||
		len(zero.Keys()) != 0 {
		t.Fatal("zero inventory")
	}
	if data, err := json.Marshal(zero); err != nil || string(data) != "{}" {
		t.Errorf("zero written %s %v", data, err)
	}
	i := NewInventory()
	i.SetText("SIZE", "4096")
	i.SetText("NODE", "mmcblk0p75")
	i.SetInt("SIZE", 4096) // a number replaces the text it was read from and keeps its place
	i.SetText("STATE", "a&b<c>")
	i.SetText("CID", "CID") // a value that is also a key
	if i.IsZero() || i.String("SIZE") != "" || i.Int("SIZE") != 4096 || i.Value("NODE") != "mmcblk0p75" ||
		i.Value("SIZE") != int64(4096) || !reflect.DeepEqual(i.Keys(), []string{"SIZE", "NODE", "STATE", "CID"}) {
		t.Fatalf("set: %v", i.Keys())
	}
	if v, ok := i.Get("FREE"); ok || v != nil {
		t.Error("absent key")
	}
	// as the records and identity.json are written: in order, nothing escaped for HTML
	var b strings.Builder
	e := json.NewEncoder(&b)
	e.SetEscapeHTML(false)
	err := e.Encode(i)
	data := []byte(strings.TrimSuffix(b.String(), "\n"))
	if want := `{"SIZE":4096,"NODE":"mmcblk0p75","STATE":"a&b<c>","CID":"CID"}`; err != nil || string(data) != want {
		t.Fatalf("written %s %v\nwant    %s", data, err, want)
	}
	c := i.Clone()
	c.SetInt("FREE", 1)
	if _, ok := i.Get("FREE"); ok || i.Len() != 4 || c.Len() != 5 {
		t.Error("a clone shares its keys")
	}
	var back Inventory
	if err := json.Unmarshal(data, &back); err != nil || !reflect.DeepEqual(back, i) {
		t.Fatalf("read back %v %v", back.Keys(), err)
	}
	// the object's order is kept, whitespace allowed; a repeated key takes its last value in its first place
	if err := json.Unmarshal([]byte(` { "B" : 1 , "A" : "x" , "B" : "y" } `), &back); err != nil ||
		!reflect.DeepEqual(back.Keys(), []string{"B", "A"}) || back.String("B") != "y" || back.String("A") != "x" {
		t.Fatalf("read in order %v %v", back.Keys(), err)
	}
	for _, text := range []string{`{"SIZE": 1.5}`, `{"ROOT": null}`, `{"FLAG": true}`, `{"LIST": []}`,
		`{"MAP": {}}`, `{"BIG": 9223372036854775808}`, `[]`, `null`, `"x"`} {
		var v Inventory
		if err := json.Unmarshal([]byte(text), &v); err == nil {
			t.Errorf("%s: read", text)
		} else if strings.HasPrefix(text, `{`) && !strings.Contains(err.Error(), "neither text nor a whole number") {
			t.Errorf("%s: %v", text, err)
		} else if !strings.HasPrefix(text, `{`) && !strings.Contains(err.Error(), "not an object") {
			t.Errorf("%s: %v", text, err)
		}
	}
}
