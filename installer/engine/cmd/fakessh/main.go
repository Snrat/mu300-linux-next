// Command fakessh is the conformance harness's OpenWrt SSH side: it serves the device directory
// FUSION_FAKEADB_STATE (its "ssh" section) and records every login and command in the same trace as the
// fake adb. The harness runs it inside a private network namespace where the device's address exists.
// A test tool; it is never part of a release.
package main

import (
	"fmt"
	"net"
	"os"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fakedev"
)

func main() {
	state := os.Getenv("FUSION_FAKEADB_STATE")
	if state == "" {
		fmt.Fprintln(os.Stderr, "fake ssh: FUSION_FAKEADB_STATE names no device directory")
		os.Exit(1)
	}
	f, err := fakedev.Open(state)
	if err != nil {
		fmt.Fprintln(os.Stderr, "fake ssh:", err)
		os.Exit(1)
	}
	err = f.ServeSSH(func(addr net.Addr) {
		// the harness waits for this line before it starts the installer
		fmt.Println("listening", addr.String())
	})
	fmt.Fprintln(os.Stderr, "fake ssh:", err)
	os.Exit(1)
}
