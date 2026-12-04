//go:build linux

package fakedev

import (
	"os"

	"golang.org/x/sys/unix"
)

// syncDevice flushes the file system that holds DIR (syncfs), and no other.
func syncDevice(dir string) error {
	d, err := os.Open(dir)
	if err != nil {
		return err
	}
	defer d.Close()
	return unix.Syncfs(int(d.Fd()))
}
