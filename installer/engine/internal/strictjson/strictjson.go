// Package strictjson decodes the JSON documents the engine reads from packages (an extension's manifest, a
// bundle's catalog) strictly: valid UTF-8, exactly one value, and no key twice in any object, where
// encoding/json would silently keep the last one. Numbers stay as written (json.Number).
package strictjson

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"strconv"
	"strings"
	"unicode/utf8"
)

// Decode reads RAW into nil, bool, json.Number, string, []any and map[string]any.
func Decode(raw []byte) (any, error) {
	if !utf8.Valid(raw) {
		return nil, errors.New("not UTF-8")
	}
	if !json.Valid(raw) {
		var v any
		err := json.Unmarshal(raw, &v)
		if err == nil {
			err = errors.New("not one JSON value")
		}
		return nil, err
	}
	d := json.NewDecoder(bytes.NewReader(raw))
	d.UseNumber()
	return decodeValue(d)
}

// decodeValue is the next value of D (valid JSON), its objects checked for repeated keys.
func decodeValue(d *json.Decoder) (any, error) {
	t, err := d.Token()
	if err != nil {
		return nil, err
	}
	switch t {
	case json.Delim('{'):
		o := map[string]any{}
		for d.More() {
			k, err := d.Token()
			if err != nil {
				return nil, err
			}
			key := k.(string) // valid JSON: an object key is a string
			if _, twice := o[key]; twice {
				return nil, fmt.Errorf("the key %s appears twice in an object", strconv.Quote(key))
			}
			if o[key], err = decodeValue(d); err != nil {
				return nil, err
			}
		}
		_, err = d.Token()
		return o, err
	case json.Delim('['):
		list := []any{}
		for d.More() {
			v, err := decodeValue(d)
			if err != nil {
				return nil, err
			}
			list = append(list, v)
		}
		_, err = d.Token()
		return list, err
	}
	return t, nil
}

// Shown is a decoded value as a refusal names it: its JSON, nothing escaped for HTML, a number as written.
func Shown(v any) string {
	var b bytes.Buffer
	e := json.NewEncoder(&b)
	e.SetEscapeHTML(false)
	if err := e.Encode(v); err != nil {
		return fmt.Sprint(v)
	}
	return strings.TrimSuffix(b.String(), "\n")
}

// WholeNumber is an integer JSON number (no fraction or exponent) that fits in an int64: not a boolean, a
// float or text.
func WholeNumber(v any) (int64, bool) {
	n, ok := v.(json.Number)
	if !ok || strings.ContainsAny(string(n), ".eE") {
		return 0, false
	}
	i, err := strconv.ParseInt(string(n), 10, 64)
	return i, err == nil
}

// Number is N as the decoder gives a whole number.
func Number(n int64) json.Number { return json.Number(strconv.FormatInt(n, 10)) }
