// Package pystr reproduces the Python str methods the ported modules rely on, where Go's own differ.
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

// IsSpace is Python's str.isspace() for one character: Go's unicode.IsSpace plus the separators
// U+001C to U+001F, which Python also counts as whitespace.
func IsSpace(r rune) bool {
	return unicode.IsSpace(r) || r >= 0x1c && r <= 0x1f
}

// Strip is Python's str.strip() without arguments.
func Strip(s string) string { return strings.TrimFunc(s, IsSpace) }

// SplitLines is Python's str.splitlines(): \n, \r, \r\n, \v, \f, \x1c-\x1e, \x85, U+2028 and U+2029.
func SplitLines(text string) []string {
	var lines []string
	runes := []rune(text)
	start := 0
	for i := 0; i < len(runes); i++ {
		switch runes[i] {
		case '\n', '\v', '\f', 0x1c, 0x1d, 0x1e, 0x85, 0x2028, 0x2029:
			lines = append(lines, string(runes[start:i]))
			start = i + 1
		case '\r':
			lines = append(lines, string(runes[start:i]))
			if i+1 < len(runes) && runes[i+1] == '\n' {
				i++
			}
			start = i + 1
		}
	}
	if start < len(runes) {
		lines = append(lines, string(runes[start:]))
	}
	return lines
}

// ShlexQuote is Python's shlex.quote: the text unchanged when it holds only ASCII letters, digits and
// @%+=:,./-_, otherwise single-quoted with each ' written as '"'"'.
func ShlexQuote(s string) string {
	if s == "" {
		return "''"
	}
	for i := 0; i < len(s); i++ {
		c := s[i]
		if !(c >= 'a' && c <= 'z' || c >= 'A' && c <= 'Z' || c >= '0' && c <= '9' || strings.IndexByte("_@%+=:,./-", c) >= 0) {
			return "'" + strings.ReplaceAll(s, "'", `'"'"'`) + "'"
		}
	}
	return s
}

// ReEscape is Python's re.escape (3.7 and later): a backslash before each of ()[]{}?*+-|^$\.&~# and the
// ASCII whitespace characters, every other character unchanged.
func ReEscape(s string) string {
	var b strings.Builder
	for _, r := range s {
		if r < 0x80 && strings.IndexByte("()[]{}?*+-|^$\\.&~# \t\n\r\v\f", byte(r)) >= 0 {
			b.WriteByte('\\')
		}
		b.WriteRune(r)
	}
	return b.String()
}

// Split is Python's str.split() without arguments: runs of whitespace separate, none at either end.
func Split(s string) []string { return strings.FieldsFunc(s, IsSpace) }
