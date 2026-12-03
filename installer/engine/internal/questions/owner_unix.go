//go:build !windows

package questions

import (
	"errors"
	"os"
	"syscall"
)

// checkOwner refuses a file of another user or one the group or others may read or write.
func checkOwner(info os.FileInfo) error {
	st, ok := info.Sys().(*syscall.Stat_t)
	if !ok {
		return errors.New("no owner")
	}
	if int(st.Uid) != os.Geteuid() || info.Mode().Perm()&0o077 != 0 {
		return errors.New("not private")
	}
	return nil
}
