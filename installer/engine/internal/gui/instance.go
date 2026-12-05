package gui

import (
	"errors"
	"os"
	"sync"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/lock"
)

// ErrRunning reports that another graphical installer of this user runs; it was asked to bring its window
// to the front.
var ErrRunning = errors.New("the installer is already running")

// WindowClass is the installer window's class (Gio's app.ID): on Windows a second start finds the running
// installer's window by it.
const WindowClass = "MU300.Fusion.Installer"

const instanceIdentity = "fusion-installer-gui"

// Instance is this process's claim to be the user's only graphical installer: an OS lock in the user's
// application folder, which the kernel releases when the process ends. Outside Windows it also listens on a
// local socket on which a later start asks for the window (instance_unix.go); on Windows the later start
// raises the window itself (instance_windows.go).
type Instance struct {
	lock   *lock.Lock
	listen listener
	once   sync.Once
}

// Claim makes this process the graphical installer of DIR (the user's application folder). When another
// process holds the claim, its window is brought to the front and Claim returns ErrRunning.
func Claim(dir string) (*Instance, error) {
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return nil, err
	}
	held, err := lock.Acquire(dir, instanceIdentity)
	if err != nil {
		if raiseErr := Raise(dir); raiseErr != nil {
			return nil, errors.Join(ErrRunning, raiseErr)
		}
		return nil, ErrRunning
	}
	i := &Instance{lock: held}
	if i.listen, err = listen(dir); err != nil {
		held.Release()
		return nil, err
	}
	return i, nil
}

// Serve calls RAISE for every later start that asks over the socket, until Close (on Windows the later
// start raises the window itself and Serve returns at once).
func (i *Instance) Serve(raise func()) { i.listen.serve(raise) }

// Close gives the claim up.
func (i *Instance) Close() {
	i.once.Do(func() {
		i.listen.close()
		i.lock.Release()
	})
}
