package fakedev

import (
	"sort"
	"strings"
)

// UnquoteWord parses S as exactly one POSIX shell word, the form Python's shlex.quote writes (and the
// Go engine's quoting): single-quoted runs, double-quoted runs with their four escapes, and backslash
// escapes outside quotes. It reports false for anything else, an unterminated quote or a second word.
func UnquoteWord(s string) (string, bool) {
	var b strings.Builder
	i := 0
	for i < len(s) {
		c := s[i]
		switch {
		case c == '\'':
			end := strings.IndexByte(s[i+1:], '\'')
			if end < 0 {
				return "", false
			}
			b.WriteString(s[i+1 : i+1+end])
			i += end + 2
		case c == '"':
			i++
			closed := false
			for i < len(s) {
				d := s[i]
				if d == '"' {
					closed = true
					i++
					break
				}
				if d == '\\' && i+1 < len(s) && strings.IndexByte("$`\"\\\n", s[i+1]) >= 0 {
					if s[i+1] != '\n' {
						b.WriteByte(s[i+1])
					}
					i += 2
					continue
				}
				if d == '$' || d == '`' {
					return "", false // an expansion: not a literal word
				}
				b.WriteByte(d)
				i++
			}
			if !closed {
				return "", false
			}
		case c == '\\':
			if i+1 >= len(s) {
				return "", false
			}
			if s[i+1] != '\n' {
				b.WriteByte(s[i+1])
			}
			i += 2
		case c == ' ' || c == '\t' || c == '\n':
			return "", false
		case strings.IndexByte("|&;<>()$`*?[#~", c) >= 0:
			return "", false
		default:
			b.WriteByte(c)
			i++
		}
	}
	return b.String(), true
}

// SplitRoot takes apart the command text of `adb shell`: "su -c WORD" is WORD in a root shell,
// "sh -c WORD" WORD in the plain shell; anything else is itself, in the plain shell.
func SplitRoot(cmd string) (string, bool) {
	for _, prefix := range []string{"su -c ", "sh -c "} {
		if rest, ok := strings.CutPrefix(cmd, prefix); ok {
			if word, ok := UnquoteWord(rest); ok {
				return word, prefix == "su -c "
			}
		}
	}
	return cmd, false
}

// boundary: a device path is rewritten only where a shell word, an assignment's value or a parameter
// expansion's default (${VAR:-/sys/...}) can begin.
func boundary(c byte) bool {
	return strings.IndexByte(" \t\n'\"=:(<>|;&`{-+,", c) >= 0
}

// Rewrite maps the device paths of a shell command into root/ (the storage level).
func (f *Fake) Rewrite(cmd string) string {
	prefixes := append([]string(nil), f.Config.Mapped...)
	sort.Slice(prefixes, func(i, j int) bool { return len(prefixes[i]) > len(prefixes[j]) })
	root := f.Root()
	var b strings.Builder
	for i := 0; i < len(cmd); {
		matched := ""
		if cmd[i] == '/' && (i == 0 || boundary(cmd[i-1])) {
			for _, p := range prefixes {
				if strings.HasPrefix(cmd[i:], p) {
					matched = p
					break
				}
			}
		}
		if matched != "" {
			b.WriteString(root)
			b.WriteString(matched)
			i += len(matched)
			continue
		}
		b.WriteByte(cmd[i])
		i++
	}
	return b.String()
}
