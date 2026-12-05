package storage

import (
	"bytes"
	"encoding/json"
	"fmt"
)

// Inventory is parse_inventory's result: every KEY=VALUE line of the inventory script as text, and the
// geometry (START, SIZE, DISK_SIZE, FREE and SECTOR_SIZE, with the probe's ROOT_START and ROOT_SIZE) as
// whole numbers. The keys keep the order they were first set in (the script's order, then the keys the
// parser and the probe add), and its JSON is one object in that order; the zero Inventory was never read.
type Inventory struct{ e *entries }

type entries struct {
	order []string
	strs  map[string]string
	nums  map[string]int64
}

// NewInventory is an empty inventory.
func NewInventory() Inventory {
	return Inventory{&entries{strs: map[string]string{}, nums: map[string]int64{}}}
}

// IsZero reports an inventory that was never read.
func (i Inventory) IsZero() bool { return i.e == nil }

// add puts KEY at the end of the order unless it is already there.
func (i Inventory) add(key string) {
	if _, ok := i.Get(key); !ok {
		i.e.order = append(i.e.order, key)
	}
}

// SetText sets KEY to the text VALUE; a key already there keeps its place.
func (i Inventory) SetText(key, value string) {
	i.add(key)
	delete(i.e.nums, key)
	i.e.strs[key] = value
}

// SetInt sets KEY to the whole number N; a key already there keeps its place.
func (i Inventory) SetInt(key string, n int64) {
	i.add(key)
	delete(i.e.strs, key)
	i.e.nums[key] = n
}

// String is KEY's text, "" when it is absent or a number.
func (i Inventory) String(key string) string {
	if i.e == nil {
		return ""
	}
	return i.e.strs[key]
}

// Int is KEY's number, 0 when it is absent or text.
func (i Inventory) Int(key string) int64 {
	if i.e == nil {
		return 0
	}
	return i.e.nums[key]
}

// Get is KEY's value (a string or an int64) and whether it is present.
func (i Inventory) Get(key string) (any, bool) {
	if i.e == nil {
		return nil, false
	}
	if s, ok := i.e.strs[key]; ok {
		return s, true
	}
	if n, ok := i.e.nums[key]; ok {
		return n, true
	}
	return nil, false
}

// Value is KEY's value, nil when it is absent.
func (i Inventory) Value(key string) any {
	v, _ := i.Get(key)
	return v
}

// Keys are the keys in their order.
func (i Inventory) Keys() []string {
	if i.e == nil {
		return []string{}
	}
	return append([]string{}, i.e.order...)
}

// Len is the number of keys.
func (i Inventory) Len() int {
	if i.e == nil {
		return 0
	}
	return len(i.e.order)
}

// Clone is a copy that shares nothing with I.
func (i Inventory) Clone() Inventory {
	c := NewInventory()
	for _, k := range i.Keys() {
		if s, ok := i.e.strs[k]; ok {
			c.SetText(k, s)
		} else {
			c.SetInt(k, i.e.nums[k])
		}
	}
	return c
}

// MarshalJSON writes the inventory as one object in its order, nothing escaped for HTML.
func (i Inventory) MarshalJSON() ([]byte, error) {
	var b bytes.Buffer
	b.WriteByte('{')
	for n, k := range i.Keys() {
		if n > 0 {
			b.WriteByte(',')
		}
		if err := encode(&b, k); err != nil {
			return nil, err
		}
		b.WriteByte(':')
		if err := encode(&b, i.Value(k)); err != nil {
			return nil, err
		}
	}
	b.WriteByte('}')
	return b.Bytes(), nil
}

// encode appends V's JSON to B, nothing escaped for HTML.
func encode(b *bytes.Buffer, v any) error {
	var one bytes.Buffer
	e := json.NewEncoder(&one)
	e.SetEscapeHTML(false)
	if err := e.Encode(v); err != nil {
		return err
	}
	b.Write(bytes.TrimSuffix(one.Bytes(), []byte{'\n'}))
	return nil
}

// UnmarshalJSON reads an inventory as MarshalJSON writes it, keeping the object's order: every value text
// or a whole number. A repeated key takes its last value and keeps its first place.
func (i *Inventory) UnmarshalJSON(data []byte) error {
	d := json.NewDecoder(bytes.NewReader(data))
	d.UseNumber()
	if t, err := d.Token(); err != nil || t != json.Delim('{') {
		return fmt.Errorf("storage: the inventory is not an object")
	}
	read := NewInventory()
	for d.More() {
		t, err := d.Token()
		if err != nil {
			return err
		}
		k := t.(string) // inside an object the decoder yields only string keys
		var v json.RawMessage
		if err := d.Decode(&v); err != nil {
			return err
		}
		var s string
		if len(v) > 0 && v[0] == '"' && json.Unmarshal(v, &s) == nil {
			read.SetText(k, s)
			continue
		}
		var n int64
		if bytes.Equal(v, []byte("null")) || json.Unmarshal(v, &n) != nil {
			return fmt.Errorf("storage: %s is neither text nor a whole number", k)
		}
		read.SetInt(k, n)
	}
	if _, err := d.Token(); err != nil {
		return err
	}
	*i = read
	return nil
}
