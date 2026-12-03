package update

import (
	"io"
	"strings"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/remote"
)

// Conn is one SSH login to the device: Run returns the exit status (-1 when the connection closed before
// one), standard output and standard error; Put streams DATA into a device file.
type Conn interface {
	Run(command string) (int, string, string, error)
	Put(data io.Reader, path string) error
	Close()
}

// Dialer opens the logins of one run to HOST. The first login's host key is bound: every later one,
// including the one after the device restarts, must present the same key (contract D7).
type Dialer struct {
	Host        string
	Fingerprint string
}

// Open logs in with PASSWORD.
func (d *Dialer) Open(password string) (Conn, error) {
	c, err := remote.Dial(d.Host, password, d.Fingerprint, 15*time.Second)
	if err != nil {
		return nil, err
	}
	d.Fingerprint = c.Fingerprint
	return sshConn{c}, nil
}

type sshConn struct{ c *remote.Client }

func (s sshConn) Run(command string) (int, string, string, error) {
	result, err := s.c.Run(command, nil, 120*time.Second)
	if err != nil {
		return -1, "", "", err
	}
	return result.Status, strings.ToValidUTF8(string(result.Stdout), "�"),
		strings.ToValidUTF8(string(result.Stderr), "�"), nil
}

func (s sshConn) Put(data io.Reader, path string) error { return s.c.UploadFrom(data, path, time.Hour) }

func (s sshConn) Close() { s.c.Close() }
