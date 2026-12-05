// Package omap is an insertion-ordered JSON object: the order a Python dict keeps, so that files the
// engine writes (identity.json, transaction.json) are byte for byte the backend's.
package omap

import (
	"bytes"
	"encoding/json"
	"errors"
)

// Map is an ordered string-keyed map. Setting an existing key keeps its place, as in a Python dict.
type Map struct {
	keys   []string
	values map[string]any
}

// New is an empty map.
func New() *Map { return &Map{values: map[string]any{}} }

// Of is a map of KEY, VALUE pairs in order.
func Of(pairs ...any) *Map {
	m := New()
	for i := 0; i+1 < len(pairs); i += 2 {
		m.Set(pairs[i].(string), pairs[i+1])
	}
	return m
}

// Set stores VALUE under KEY.
func (m *Map) Set(key string, value any) {
	if _, ok := m.values[key]; !ok {
		m.keys = append(m.keys, key)
	}
	m.values[key] = value
}

// Get returns KEY's value. A nil map has no keys.
func (m *Map) Get(key string) (any, bool) {
	if m == nil {
		return nil, false
	}
	v, ok := m.values[key]
	return v, ok
}

// Value returns KEY's value, nil when absent.
func (m *Map) Value(key string) any {
	if m == nil {
		return nil
	}
	return m.values[key]
}

// Int is KEY's whole number: a json.Number read from JSON, or an int64 or int the engine set. It is 0 when
// KEY is absent or holds anything else.
func (m *Map) Int(key string) int64 {
	switch n := m.Value(key).(type) {
	case int64:
		return n
	case int:
		return int64(n)
	case json.Number:
		if i, err := n.Int64(); err == nil {
			return i
		}
	}
	return 0
}

// String is KEY's text, "" when KEY is absent or holds anything else.
func (m *Map) String(key string) string {
	s, _ := m.Value(key).(string)
	return s
}

// Delete removes KEY.
func (m *Map) Delete(key string) {
	if _, ok := m.values[key]; !ok {
		return
	}
	delete(m.values, key)
	for i, k := range m.keys {
		if k == key {
			m.keys = append(m.keys[:i], m.keys[i+1:]...)
			break
		}
	}
}

// Keys are the keys in order.
func (m *Map) Keys() []string {
	if m == nil {
		return nil
	}
	return append([]string(nil), m.keys...)
}

// Len is the number of keys.
func (m *Map) Len() int {
	if m == nil {
		return 0
	}
	return len(m.keys)
}

// MarshalJSON writes the keys in order, without HTML escaping (Python's json writes < > & as they are).
func (m *Map) MarshalJSON() ([]byte, error) {
	var b bytes.Buffer
	b.WriteByte('{')
	for i, k := range m.keys {
		if i > 0 {
			b.WriteByte(',')
		}
		key, err := encode(k)
		if err != nil {
			return nil, err
		}
		value, err := encode(m.values[k])
		if err != nil {
			return nil, err
		}
		b.Write(key)
		b.WriteByte(':')
		b.Write(value)
	}
	b.WriteByte('}')
	return b.Bytes(), nil
}

func encode(v any) ([]byte, error) {
	var b bytes.Buffer
	e := json.NewEncoder(&b)
	e.SetEscapeHTML(false)
	if err := e.Encode(v); err != nil {
		return nil, err
	}
	return bytes.TrimSuffix(b.Bytes(), []byte{'\n'}), nil
}

// UnmarshalJSON reads a JSON object keeping its keys' order: nested objects become maps too, arrays []any
// and numbers json.Number.
func (m *Map) UnmarshalJSON(data []byte) error {
	d := json.NewDecoder(bytes.NewReader(data))
	d.UseNumber()
	value, err := decodeValue(d)
	if err != nil {
		return err
	}
	read, ok := value.(*Map)
	if !ok {
		return errors.New("omap: not a JSON object")
	}
	*m = *read
	return nil
}

func decodeValue(d *json.Decoder) (any, error) {
	token, err := d.Token()
	if err != nil {
		return nil, err
	}
	switch t := token.(type) {
	case json.Delim:
		switch t {
		case '{':
			m := New()
			for d.More() {
				key, err := d.Token()
				if err != nil {
					return nil, err
				}
				value, err := decodeValue(d)
				if err != nil {
					return nil, err
				}
				m.Set(key.(string), value)
			}
			_, err := d.Token()
			return m, err
		case '[':
			list := []any{}
			for d.More() {
				value, err := decodeValue(d)
				if err != nil {
					return nil, err
				}
				list = append(list, value)
			}
			_, err := d.Token()
			return list, err
		}
		return nil, errors.New("omap: unexpected delimiter")
	}
	return token, nil
}
