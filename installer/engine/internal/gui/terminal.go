package gui

import (
	"strings"
	"unicode/utf8"
)

// TerminalText is what a terminal would show for s, for the log view: the device's tools write for terminals.
// mke2fs redraws its progress with backspaces ("0/16\b\b\b\b\b     \b\b\b\b\bdone") and indents with tabs; shown
// as they are, these were boxes in the window (G5 round on rc1). A backspace moves left and a carriage return to the
// start of the line, and what follows overwrites; a tab advances to the next multiple of 8; ANSI escape sequences
// and every other control character are dropped; each line loses its trailing spaces. "\r\n" is a line break.
func TerminalText(s string) string {
	if !strings.ContainsFunc(s, needsTerminal) {
		return s
	}
	var out []string
	var line []rune
	cursor := 0
	put := func(r rune) {
		if cursor < len(line) {
			line[cursor] = r
		} else {
			line = append(line, r)
		}
		cursor++
	}
	end := func() {
		out = append(out, strings.TrimRight(string(line), " "))
		line, cursor = line[:0:0], 0
	}
	for i := 0; i < len(s); {
		r, size := utf8.DecodeRuneInString(s[i:])
		i += size
		switch {
		case r == '\n':
			end()
		case r == '\r':
			if i < len(s) && s[i] == '\n' {
				continue
			}
			cursor = 0
		case r == '\b':
			if cursor > 0 {
				cursor--
			}
		case r == '\t':
			put(' ')
			for cursor%8 != 0 {
				put(' ')
			}
		case r == 0x1b:
			i = skipEscape(s, i)
		case r == utf8.RuneError && size == 1, r < 0x20, r == 0x7f, r >= 0x80 && r <= 0x9f:
			// a broken byte or another control character: nothing a terminal would show
		default:
			put(r)
		}
	}
	end()
	return strings.Join(out, "\n")
}

func needsTerminal(r rune) bool {
	return r < 0x20 && r != '\n' || r == 0x7f || r >= 0x80 && r <= 0x9f || r == utf8.RuneError
}

// skipEscape returns where the escape sequence that starts at s[i] (just after ESC) ends: a CSI sequence ("[", its
// parameters, a final byte @ to ~) or a single character.
func skipEscape(s string, i int) int {
	if i >= len(s) {
		return i
	}
	if s[i] != '[' {
		_, size := utf8.DecodeRuneInString(s[i:])
		return i + size
	}
	for i++; i < len(s); i++ {
		if s[i] >= 0x40 && s[i] <= 0x7e {
			return i + 1
		}
	}
	return i
}
