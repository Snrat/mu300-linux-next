//go:build !windows

package gui

import (
	"os"
	"os/exec"
	"runtime"
	"strings"
)

// SystemLanguage is the locale of the environment (LC_ALL, LC_MESSAGES, LANG); on macOS, where a program
// started from Finder has none, the user's AppleLocale.
func SystemLanguage() Lang {
	for _, name := range []string{"LC_ALL", "LC_MESSAGES", "LANG"} {
		if v := os.Getenv(name); v != "" && v != "C" && v != "POSIX" {
			return languageOf(v)
		}
	}
	if runtime.GOOS == "darwin" {
		if out, err := exec.Command("/usr/bin/defaults", "read", "-g", "AppleLocale").Output(); err == nil {
			return languageOf(strings.TrimSpace(string(out)))
		}
	}
	return English
}
