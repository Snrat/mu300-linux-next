//go:build !linux

package fakedev

import (
	"errors"
	"io"
)

// bwrap: the storage level runs only on Linux, where bubblewrap provides the sandbox.
func bwrap(*Fake, string, io.Writer, io.Writer) (int, error) {
	return 0, errors.New("the storage level runs only on Linux with bubblewrap; use a scripted scenario here")
}
