// Command fakeadb is the conformance harness's adb: it answers as the Android device described by the
// directory FUSION_FAKEADB_STATE and records every call there (see internal/fakedev). Started through a
// link named after one of fakedev.ToolNames (getprop, setprop, blockdev, su, nsenter, df, tar, find, sync)
// it is that program inside the storage level's sandbox. A test tool; it is never part of a release.
package main

import (
	"fmt"
	"os"
	"path/filepath"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fakedev"
)

func main() {
	state := os.Getenv("FUSION_FAKEADB_STATE")
	if state == "" {
		fmt.Fprintln(os.Stderr, "fake adb: FUSION_FAKEADB_STATE names no device directory")
		os.Exit(1)
	}
	f, err := fakedev.Open(state)
	if err != nil {
		fmt.Fprintln(os.Stderr, "fake adb:", err)
		os.Exit(1)
	}
	name := strings.TrimSuffix(filepath.Base(os.Args[0]), ".exe")
	if fakedev.IsTool(name) {
		os.Exit(f.Tool(name, os.Args[1:], os.Stdin, os.Stdout, os.Stderr))
	}
	os.Exit(f.Main(os.Args[1:], os.Stdout, os.Stderr))
}
