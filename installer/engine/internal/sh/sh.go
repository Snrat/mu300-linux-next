// Package sh writes the device's shell commands and reads their output.
package sh

import "strings"

// Quote is TEXT as one word of a POSIX shell command: unchanged when it holds only ASCII letters, digits
// and _@%+=:,./-, otherwise in single quotes with each ' written as '"'"' (an empty text is two single
// quotes). The device commands have always been quoted this way, so they stay byte for byte the same.
func Quote(text string) string {
	if text == "" {
		return "''"
	}
	for i := 0; i < len(text); i++ {
		c := text[i]
		if !(c >= 'a' && c <= 'z' || c >= 'A' && c <= 'Z' || c >= '0' && c <= '9' || strings.IndexByte("_@%+=:,./-", c) >= 0) {
			return "'" + strings.ReplaceAll(text, "'", `'"'"'`) + "'"
		}
	}
	return text
}

// Lines are the lines of a command's output: OUT split at each "\n", a "\r" before it dropped, and no
// empty line after a final newline. Empty output has no lines.
func Lines(out string) []string {
	if out == "" {
		return nil
	}
	lines := strings.Split(strings.TrimSuffix(out, "\n"), "\n")
	for i, line := range lines {
		lines[i] = strings.TrimSuffix(line, "\r")
	}
	return lines
}
