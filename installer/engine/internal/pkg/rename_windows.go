//go:build windows

package pkg

import (
	"errors"
	"syscall"
)

// transientRename reports a rename Windows refused because another process has a file of the directory open
// (ERROR_ACCESS_DENIED, ERROR_SHARING_VIOLATION), as a virus scanner does for a moment while it reads files just
// written.
func transientRename(err error) bool {
	var errno syscall.Errno
	return errors.As(err, &errno) && (errno == 5 || errno == 32)
}
