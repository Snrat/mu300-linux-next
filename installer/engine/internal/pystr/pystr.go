// Package pystr keeps Python's repr() of a str for the extension and bundle messages that the Python test
// vectors still fix word for word. It goes with those vectors (G6d-4, G6d-5).
package pystr

import (
	"fmt"
	"strings"
	"unicode"
)

// Repr is Python's repr() of a str: single quotes unless the text holds a single quote and no double
// quote; backslash, the quote, \t \n \r escaped; characters Python does not print as \xNN, \uNNNN or
// \UNNNNNNNN.
func Repr(s string) string {
	quote := '\''
	if strings.ContainsRune(s, '\'') && !strings.ContainsRune(s, '"') {
		quote = '"'
	}
	var b strings.Builder
	b.WriteRune(quote)
	for _, r := range s {
		switch {
		case r == '\\' || r == quote:
			b.WriteRune('\\')
			b.WriteRune(r)
		case r == '\t':
			b.WriteString(`\t`)
		case r == '\n':
			b.WriteString(`\n`)
		case r == '\r':
			b.WriteString(`\r`)
		case unicode.IsPrint(r): // Python's str.isprintable(): no control, format, separator but ' '
			b.WriteRune(r)
		case r < 0x100:
			fmt.Fprintf(&b, `\x%02x`, r)
		case r < 0x10000:
			fmt.Fprintf(&b, `\u%04x`, r)
		default:
			fmt.Fprintf(&b, `\U%08x`, r)
		}
	}
	b.WriteRune(quote)
	return b.String()
}
