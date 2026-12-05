//go:build !windows

package gui

import (
	"bufio"
	"net"
	"os"
	"path/filepath"
	"strings"
	"time"
)

const instanceSocket = "fusion-installer.sock"

// listener is the local socket a later start asks for the window on.
type listener struct{ ln net.Listener }

func listen(dir string) (listener, error) {
	path := filepath.Join(dir, instanceSocket)
	// a socket left by a process that ended is stale: the lock proves no installer listens on it
	os.Remove(path)
	ln, err := net.Listen("unix", path)
	return listener{ln}, err
}

func (l listener) serve(raise func()) {
	for {
		c, err := l.ln.Accept()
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

func (l listener) close() { l.ln.Close() }

// Raise asks the installer that holds DIR's claim to bring its window to the front.
func Raise(dir string) error {
	c, err := net.DialTimeout("unix", filepath.Join(dir, instanceSocket), 2*time.Second)
	if err != nil {
		return err
	}
	defer c.Close()
	c.SetDeadline(time.Now().Add(2 * time.Second))
	_, err = c.Write([]byte("raise\n"))
	return err
}
