package gui

import (
	"bufio"
	"errors"
	"net"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/lock"
)

// ErrRunning reports that another graphical installer of this user runs; it was asked to bring its window
// to the front.
var ErrRunning = errors.New("the installer is already running")

const (
	instanceIdentity = "fusion-installer-gui"
	instanceSocket   = "fusion-installer.sock"
)

// Instance is this process's claim to be the user's only graphical installer: an OS lock (released by the
// kernel when the process ends) and a local socket on which a later start asks for the window.
type Instance struct {
	lock *lock.Lock
	ln   net.Listener
	once sync.Once
}

// Claim makes this process the graphical installer of DIR (the user's application folder). When another
// process holds the claim, it is told to raise its window and Claim returns ErrRunning.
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
	path := filepath.Join(dir, instanceSocket)
	// a socket left by a process that ended is stale: the lock proves no installer listens on it
	os.Remove(path)
	ln, err := net.Listen("unix", path)
	if err != nil {
		held.Release()
		return nil, err
	}
	return &Instance{lock: held, ln: ln}, nil
}

// Serve calls RAISE for every later start until Close; it returns when the listener closes.
func (i *Instance) Serve(raise func()) {
	for {
		c, err := i.ln.Accept()
		if err != nil {
			return
		}
		go func() {
			defer c.Close()
			c.SetDeadline(time.Now().Add(2 * time.Second))
			line, _ := bufio.NewReader(c).ReadString('\n')
			if strings.TrimSpace(line) == "raise" {
				raise()
			}
		}()
	}
}

// Close gives the claim up.
func (i *Instance) Close() {
	i.once.Do(func() {
		i.ln.Close()
		i.lock.Release()
	})
}

// Raise asks the installer that holds DIR's claim to bring its window to the front.
func Raise(dir string) error {
	allowForeground()
	c, err := net.DialTimeout("unix", filepath.Join(dir, instanceSocket), 2*time.Second)
	if err != nil {
		return err
	}
	defer c.Close()
	c.SetDeadline(time.Now().Add(2 * time.Second))
	_, err = c.Write([]byte("raise\n"))
	return err
}
