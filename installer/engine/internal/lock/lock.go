// Package lock is the per-device OS lock of state.DeviceLock: an exclusive lock of byte 0 of
// <dir>/<sha256(identity)>.lock, which the kernel releases when the process ends (never a lease file).
// The Python backend locks the same byte of the same file, so the two exclude each other.
package lock

import (
	"crypto/sha256"
	"encoding/hex"
	"os"
	"path/filepath"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
)

// Lock is one held device lock.
type Lock struct{ file *os.File }

// Path is the lock file of IDENTITY (a serial or a CID) in DIR.
func Path(dir, identity string) string {
	sum := sha256.Sum256([]byte(identity))
	return filepath.Join(dir, hex.EncodeToString(sum[:])+".lock")
}

// Acquire takes the lock of IDENTITY or fails at once when another process holds it.
func Acquire(dir, identity string) (*Lock, error) {
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return nil, err
	}
	f, err := os.OpenFile(Path(dir, identity), os.O_RDWR|os.O_CREATE, 0o600)
	if err != nil {
		return nil, err
	}
	// Lock first: on Windows the byte is locked against other processes' writes too.
	if err := lockFile(f); err != nil {
		f.Close()
		return nil, fault.New(fault.Failed, "Another installer owns this device / 另一个安装器正在操作此设备")
	}
	if _, err := f.WriteAt([]byte{0}, 0); err != nil {
		unlockFile(f)
		f.Close()
		return nil, err
	}
	return &Lock{file: f}, nil
}

// Release gives the lock back.
func (l *Lock) Release() {
	if l != nil && l.file != nil {
		unlockFile(l.file)
		l.file.Close()
		l.file = nil
	}
}
