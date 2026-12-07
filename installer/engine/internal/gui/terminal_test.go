package gui

import (
	"strings"
	"testing"
)

func TestTerminalText(t *testing.T) {
	for _, c := range []struct{ name, in, want string }{
		{"plain text stays", "Device / 设备: U30 Air\nline two", "Device / 设备: U30 Air\nline two"},
		// what mke2fs wrote during the reinstall of the G5 round (its counters redrawn with backspaces)
		{"mke2fs progress", "Allocating group tables:  0/16\b\b\b\b\b     \b\b\b\b\bdone                            \n" +
			"Writing inode tables:  0/16\b\b\b\b\b     \b\b\b\b\bdone",
			"Allocating group tables: done\nWriting inode tables: done"},
		{"tab to the next multiple of 8", "Superblock backups stored on blocks: \n\t32768, 98304",
			"Superblock backups stored on blocks:\n        32768, 98304"},
		{"tab inside a line", "ab\tc", "ab      c"},
		{"carriage return redraws", "upload 10%\rupload 100%", "upload 100%"},
		{"a shorter redraw keeps the rest", "12345\rab", "ab345"},
		{"CRLF is a line break", "one\r\ntwo\r\n", "one\ntwo\n"},
		{"backspace at the start", "\bx", "x"},
		{"colour sequences go", "\x1b[1;31mERROR\x1b[0m done", "ERROR done"},
		{"other controls go", "a\x00b\x07c\x7fd\u0085e", "abcde"},
		{"broken bytes go", "ok\xff!", "ok!"},
		{"trailing spaces go", "done   \r\nnext ", "done\nnext"},
		{"text without controls is kept as it is", "two  spaces  ", "two  spaces  "},
		{"Chinese and backspace", "写入中\b\b完成", "写完成"},
	} {
		if got := TerminalText(c.in); got != c.want {
			t.Errorf("%s: TerminalText(%q) = %q, want %q", c.name, c.in, got, c.want)
		}
	}
}

func TestLogShowsWhatATerminalShows(t *testing.T) {
	h := newHarness(t, newFake())
	h.m.log("[INFO] Allocating group tables:  0/16\b\b\b\b\b     \b\b\b\b\bdone\n\t32768")
	got := h.m.Log[len(h.m.Log)-1]
	if strings.ContainsAny(got, "\b\t\r") || !strings.HasSuffix(got, "  [INFO] Allocating group tables: done\n        32768") {
		t.Fatalf("log line %q", got)
	}
}
