// Package remote is the engine's SSH client for the installed OpenWrt (dropbear): user root, password
// only (no keys, no agent), the host key's fingerprint bound for the whole operation (contract D7),
// files sent through `cat` (dropbear has no SFTP) and checked by SHA-256 by the caller.
package remote

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"io"
	"net"
	"os"
	"strings"
	"sync"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/sh"
	"golang.org/x/crypto/ssh"
)

// Client is one SSH connection.
type Client struct {
	conn        *ssh.Client
	Fingerprint string
	stop        chan struct{}
	once        sync.Once
}

// ErrHostKeyChanged is returned when the device presents another host key than the bound one.
var ErrHostKeyChanged = errors.New("host key changed")

// HostKeyAlgorithms is the order the engine asks for the device's host key, the reference's (paramiko's) order:
// dropbear has an ed25519 and an RSA key, and x/crypto/ssh's default order would pick RSA. The key the user is
// shown (the graphical installer's probe) and every login of the operation use this same order.
var HostKeyAlgorithms = []string{
	ssh.KeyAlgoED25519,
	ssh.KeyAlgoECDSA256, ssh.KeyAlgoECDSA384, ssh.KeyAlgoECDSA521,
	ssh.KeyAlgoRSASHA512, ssh.KeyAlgoRSASHA256, ssh.KeyAlgoRSA,
}

// Fingerprint is the SHA-256 of a host key's wire form (hashlib.sha256(key.asbytes()) in the backend).
func Fingerprint(key ssh.PublicKey) string {
	sum := sha256.Sum256(key.Marshal())
	return hex.EncodeToString(sum[:])
}

// Dial logs in to root@HOST (port 22 unless HOST names one) with PASSWORD. EXPECTED, when not empty,
// is the fingerprint the device must present.
func Dial(host, password, expected string, timeout time.Duration) (*Client, error) {
	address := host
	if _, _, err := net.SplitHostPort(host); err != nil {
		address = net.JoinHostPort(strings.Trim(host, "[]"), "22")
	}
	c := &Client{stop: make(chan struct{})}
	config := &ssh.ClientConfig{
		User: "root",
		Auth: []ssh.AuthMethod{ssh.Password(password),
			ssh.KeyboardInteractive(func(_, _ string, questions []string, _ []bool) ([]string, error) {
				answers := make([]string, len(questions))
				for i := range answers {
					answers[i] = password
				}
				return answers, nil
			})},
		HostKeyCallback: func(_ string, _ net.Addr, key ssh.PublicKey) error {
			c.Fingerprint = Fingerprint(key)
			if expected != "" && c.Fingerprint != expected {
				return ErrHostKeyChanged
			}
			return nil
		},
		HostKeyAlgorithms: HostKeyAlgorithms,
		Timeout:           timeout,
	}
	conn, err := ssh.Dial("tcp", address, config)
	if err != nil {
		switch {
		case errors.Is(err, ErrHostKeyChanged):
			return nil, fault.New(fault.Recovery, "The device at %s presents another SSH host key than at the start of this operation / "+
				"%s 的 SSH 主机密钥与本次操作开始时不同", host, host)
		case strings.Contains(err.Error(), "unable to authenticate"):
			return nil, fault.New(fault.Authentication, "Authentication failed.")
		}
		return nil, fault.New(fault.SSH, "%s", err.Error())
	}
	c.conn = conn
	go c.keepalive()
	return c, nil
}

func (c *Client) keepalive() {
	ticker := time.NewTicker(15 * time.Second)
	defer ticker.Stop()
	for {
		select {
		case <-c.stop:
			return
		case <-ticker.C:
			c.conn.SendRequest("keepalive@openssh.com", true, nil)
		}
	}
}

// Close ends the connection.
func (c *Client) Close() {
	c.once.Do(func() {
		close(c.stop)
		c.conn.Close()
	})
}

// Result is one command's output and exit status (-1 when the connection closed before a status).
type Result struct {
	Stdout, Stderr []byte
	Status         int
}

// Run runs COMMAND with STDIN (may be nil) and waits at most TIMEOUT.
func (c *Client) Run(command string, stdin io.Reader, timeout time.Duration) (Result, error) {
	session, err := c.conn.NewSession()
	if err != nil {
		return Result{Status: -1}, fault.New(fault.SSH, "%s", err.Error())
	}
	defer session.Close()
	var stdout, stderr bytes.Buffer
	session.Stdout, session.Stderr, session.Stdin = &stdout, &stderr, stdin
	done := make(chan error, 1)
	go func() { done <- session.Run(command) }()
	select {
	case err = <-done:
	case <-time.After(timeout):
		session.Close()
		return Result{Stdout: stdout.Bytes(), Stderr: stderr.Bytes(), Status: -1}, fault.New(fault.Timeout, "timed out")
	}
	result := Result{Stdout: stdout.Bytes(), Stderr: stderr.Bytes()}
	var exit *ssh.ExitError
	var missing *ssh.ExitMissingError
	switch {
	case err == nil:
	case errors.As(err, &exit):
		result.Status = exit.ExitStatus()
	case errors.As(err, &missing), errors.Is(err, io.EOF):
		result.Status = -1
	default:
		return result, fault.New(fault.SSH, "%s", err.Error())
	}
	return result, nil
}

// Upload streams LOCAL into REMOTE through `cat`.
func (c *Client) Upload(local, remote string, timeout time.Duration) error {
	f, err := os.Open(local)
	if err != nil {
		return err
	}
	defer f.Close()
	return c.UploadFrom(f, remote, timeout)
}

// UploadFrom streams DATA into REMOTE through `cat`.
func (c *Client) UploadFrom(data io.Reader, remote string, timeout time.Duration) error {
	result, err := c.Run("cat > "+sh.Quote(remote), data, timeout)
	if err != nil {
		return err
	}
	if result.Status != 0 {
		detail := strings.TrimSpace(string(result.Stderr))
		if len(detail) > 400 {
			detail = detail[:400]
		}
		if detail == "" {
			detail = "exit status " + itoa(result.Status)
		}
		return fault.New(fault.Remote, "%s", "cannot write "+remote+" on the device: "+detail)
	}
	return nil
}

func itoa(n int) string {
	if n < 0 {
		return "-" + itoa(-n)
	}
	if n < 10 {
		return string(rune('0' + n))
	}
	return itoa(n/10) + string(rune('0'+n%10))
}
