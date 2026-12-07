//go:build !windows

package pkg

// transientRename: elsewhere a rename is not refused because another process has a file open.
func transientRename(error) bool { return false }
