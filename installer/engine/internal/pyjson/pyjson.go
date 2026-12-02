// Package pyjson decodes JSON the way Python's json module does where it matters to the ported modules,
// and encodes values exactly like json.dumps(value, sort_keys=True, separators=(',', ':')) with the
// default ensure_ascii=True, so hashes taken over that text agree with the Python implementation.
package pyjson

import (
	"bytes"
	"encoding/json"
	"fmt"
	"math"
	"sort"
	"strconv"
	"strings"
	"unicode/utf16"
)

// Object is a JSON object with its keys in document order (Python dicts keep insertion order). A key
// that occurs twice keeps its first position and its last value, as json.loads does.
type Object struct {
	Keys   []string
	Values map[string]any
}

// Get returns the value of key and whether it is present.
func (o *Object) Get(key string) (any, bool) {
	v, ok := o.Values[key]
	return v, ok
}

// Decode parses JSON into nil, bool, json.Number, string, []any and *Object.
func Decode(data []byte) (any, error) {
	d := json.NewDecoder(bytes.NewReader(data))
	d.UseNumber()
	v, err := decodeValue(d)
	if err != nil {
		return nil, err
	}
	if _, err := d.Token(); err == nil {
		return nil, fmt.Errorf("Extra data")
	}
	return v, nil
}

func decodeValue(d *json.Decoder) (any, error) {
	tok, err := d.Token()
	if err != nil {
		return nil, err
	}
	switch t := tok.(type) {
	case json.Delim:
		switch t {
		case '{':
			o := &Object{Values: map[string]any{}}
			for d.More() {
				k, err := d.Token()
				if err != nil {
					return nil, err
				}
				key := k.(string)
				v, err := decodeValue(d)
				if err != nil {
					return nil, err
				}
				if _, seen := o.Values[key]; !seen {
					o.Keys = append(o.Keys, key)
				}
				o.Values[key] = v
			}
			if _, err := d.Token(); err != nil {
				return nil, err
			}
			return o, nil
		case '[':
			list := []any{}
			for d.More() {
				v, err := decodeValue(d)
				if err != nil {
					return nil, err
				}
				list = append(list, v)
			}
			if _, err := d.Token(); err != nil {
				return nil, err
			}
			return list, nil
		}
		return nil, fmt.Errorf("unexpected %v", t)
	default:
		return tok, nil
	}
}

// IsInt reports whether v is a JSON number Python reads as an int (no fraction, no exponent).
func IsInt(v any) bool {
	n, ok := v.(json.Number)
	return ok && !strings.ContainsAny(string(n), ".eE")
}

// Int returns the value of an int JSON number and whether it fits in an int64.
func Int(v any) (int64, bool) {
	if !IsInt(v) {
		return 0, false
	}
	i, err := strconv.ParseInt(string(v.(json.Number)), 10, 64)
	return i, err == nil
}

// Equals reports whether v == want in Python (an int or a float of the same value; not a bool).
func Equals(v any, want int64) bool {
	n, ok := v.(json.Number)
	if !ok {
		return false
	}
	if IsInt(n) {
		i, err := strconv.ParseInt(string(n), 10, 64)
		return err == nil && i == want
	}
	f, err := strconv.ParseFloat(string(n), 64)
	return err == nil && f == float64(want)
}

// Dumps encodes like json.dumps(v, sort_keys=True, separators=(',', ':'), ensure_ascii=True).
func Dumps(v any) (string, error) {
	var b strings.Builder
	if err := encode(&b, v, ",", ":"); err != nil {
		return "", err
	}
	return b.String(), nil
}

// DumpsSpaced encodes like json.dumps(v, sort_keys=True, ensure_ascii=True): the default separators.
func DumpsSpaced(v any) (string, error) {
	var b strings.Builder
	if err := encode(&b, v, ", ", ": "); err != nil {
		return "", err
	}
	return b.String(), nil
}

// FromGo converts a Go value (maps, slices, numbers, ordered maps: anything encoding/json writes) to the
// values Dumps takes.
func FromGo(v any) (any, error) {
	data, err := json.Marshal(v)
	if err != nil {
		return nil, err
	}
	return Decode(data)
}

func encode(b *strings.Builder, v any, item, key string) error {
	switch t := v.(type) {
	case nil:
		b.WriteString("null")
	case bool:
		if t {
			b.WriteString("true")
		} else {
			b.WriteString("false")
		}
	case json.Number:
		s, err := number(t)
		if err != nil {
			return err
		}
		b.WriteString(s)
	case string:
		str(b, t)
	case []any:
		b.WriteByte('[')
		for i, element := range t {
			if i > 0 {
				b.WriteString(item)
			}
			if err := encode(b, element, item, key); err != nil {
				return err
			}
		}
		b.WriteByte(']')
	case *Object:
		keys := append([]string(nil), t.Keys...)
		sort.Slice(keys, func(i, j int) bool { return less(keys[i], keys[j]) })
		b.WriteByte('{')
		for i, k := range keys {
			if i > 0 {
				b.WriteString(item)
			}
			str(b, k)
			b.WriteString(key)
			if err := encode(b, t.Values[k], item, key); err != nil {
				return err
			}
		}
		b.WriteByte('}')
	default:
		return fmt.Errorf("pyjson: cannot encode %T", v)
	}
	return nil
}

// less orders keys as Python sorts str: by code point.
func less(a, b string) bool {
	ra, rb := []rune(a), []rune(b)
	for i := 0; i < len(ra) && i < len(rb); i++ {
		if ra[i] != rb[i] {
			return ra[i] < rb[i]
		}
	}
	return len(ra) < len(rb)
}

// number renders an int as Python does (its decimal value) and a float as Python's float repr.
func number(n json.Number) (string, error) {
	if IsInt(n) {
		i, ok := intLiteral(string(n))
		if !ok {
			return "", fmt.Errorf("pyjson: bad number %s", n)
		}
		return i, nil
	}
	f, err := strconv.ParseFloat(string(n), 64)
	if err != nil || math.IsInf(f, 0) || math.IsNaN(f) {
		return "", fmt.Errorf("pyjson: unsupported number %s", n)
	}
	return floatRepr(f), nil
}

// intLiteral renders an integer literal as Python prints the int ("-0" becomes "0"; JSON has no
// leading zeros), at any size.
func intLiteral(s string) (string, bool) {
	neg := strings.HasPrefix(s, "-")
	digits := strings.TrimPrefix(s, "-")
	if digits == "" {
		return "", false
	}
	for _, c := range digits {
		if c < '0' || c > '9' {
			return "", false
		}
	}
	if strings.Trim(digits, "0") == "" {
		return "0", true
	}
	if neg {
		return "-" + digits, true
	}
	return digits, true
}

// floatRepr is Python's repr(float): the shortest round-trip digits, exponent form outside
// 1e-4 <= |f| < 1e16, a ".0" on integral values.
func floatRepr(f float64) string {
	abs := math.Abs(f)
	if abs != 0 && (abs < 1e-4 || abs >= 1e16) {
		s := strconv.FormatFloat(f, 'e', -1, 64) // e.g. 1e+16, 1.5e-07
		mant, exp, _ := strings.Cut(s, "e")
		sign := exp[0]
		exp = strings.TrimLeft(exp[1:], "0")
		if len(exp) < 2 {
			exp = strings.Repeat("0", 2-len(exp)) + exp
		}
		return mant + "e" + string(sign) + exp
	}
	s := strconv.FormatFloat(f, 'f', -1, 64)
	if !strings.Contains(s, ".") {
		s += ".0"
	}
	return s
}

// str writes a JSON string with ensure_ascii=True escaping.
func str(b *strings.Builder, s string) {
	b.WriteByte('"')
	for _, r := range s {
		switch r {
		case '"':
			b.WriteString(`\"`)
		case '\\':
			b.WriteString(`\\`)
		case '\n':
			b.WriteString(`\n`)
		case '\r':
			b.WriteString(`\r`)
		case '\t':
			b.WriteString(`\t`)
		case '\b':
			b.WriteString(`\b`)
		case '\f':
			b.WriteString(`\f`)
		default:
			switch { // Python escapes everything outside ' '..'~' (DEL included), in lower-case hex
			case r < 0x20 || r > 0x7e && r < 0x10000:
				fmt.Fprintf(b, `\u%04x`, r)
			case r >= 0x10000:
				hi, lo := utf16.EncodeRune(r)
				fmt.Fprintf(b, `\u%04x\u%04x`, hi, lo)
			default:
				b.WriteRune(r)
			}
		}
	}
	b.WriteByte('"')
}
