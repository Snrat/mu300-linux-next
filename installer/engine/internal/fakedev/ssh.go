package fakedev

import (
	"bytes"
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"net"
	"os"
	"path/filepath"
	"regexp"

	"golang.org/x/crypto/ssh"
)

// HostKey is the device's SSH host key, derived from its seed so that every run sees one fingerprint.
func (c *SSHConfig) HostKey() (ssh.Signer, error) {
	seed := sha256.Sum256([]byte("fusion conformance host key/" + c.KeySeed))
	return ssh.NewSignerFromKey(ed25519.NewKeyFromSeed(seed[:]))
}

// Fingerprint is the host key's SHA-256 over its wire form, as the installers compute it.
func (c *SSHConfig) Fingerprint() (string, error) {
	signer, err := c.HostKey()
	if err != nil {
		return "", err
	}
	sum := sha256.Sum256(signer.PublicKey().Marshal())
	return hex.EncodeToString(sum[:]), nil
}

// ServeSSH answers SSH as the installed OpenWrt does (dropbear: root password, exec, no SFTP) until the
// listener fails. READY receives the listening address.
func (f *Fake) ServeSSH(ready func(net.Addr)) error {
	cfg := f.Config.SSH
	if cfg == nil {
		return errors.New("device.json has no ssh section")
	}
	signer, err := cfg.HostKey()
	if err != nil {
		return err
	}
	config := &ssh.ServerConfig{
		ServerVersion: "SSH-2.0-dropbear",
		PasswordCallback: func(c ssh.ConnMetadata, password []byte) (*ssh.Permissions, error) {
			ok := c.User() == "root" && string(password) == cfg.Password
			code := 0
			if !ok {
				code = 1
			}
			f.Record(Entry{Kind: "ssh-auth", Cmd: c.User(), Exit: code})
			if !ok {
				return nil, errors.New("permission denied")
			}
			return nil, nil
		},
	}
	config.AddHostKey(signer)
	listener, err := net.Listen("tcp", cfg.Listen)
	if err != nil {
		return err
	}
	defer listener.Close()
	if ready != nil {
		ready(listener.Addr())
	}
	for {
		conn, err := listener.Accept()
		if err != nil {
			return err
		}
		go f.serveSSH(conn, config)
	}
}

func (f *Fake) serveSSH(conn net.Conn, config *ssh.ServerConfig) {
	defer conn.Close()
	r, err := f.runtime()
	if err != nil || r.Boots < f.Config.SSH.After {
		return // still Android: OpenWrt's address does not answer yet
	}
	server, channels, requests, err := ssh.NewServerConn(conn, config)
	if err != nil {
		return
	}
	defer server.Close()
	go ssh.DiscardRequests(requests)
	for incoming := range channels {
		if incoming.ChannelType() != "session" {
			incoming.Reject(ssh.UnknownChannelType, "only sessions")
			continue
		}
		channel, requests, err := incoming.Accept()
		if err != nil {
			continue
		}
		go f.session(channel, requests)
	}
}

var upload = regexp.MustCompile(`^(?:umask 077; )?cat > (\S+)$`)

func (f *Fake) session(channel ssh.Channel, requests <-chan *ssh.Request) {
	defer channel.Close()
	for req := range requests {
		if req.Type != "exec" {
			req.Reply(false, nil)
			continue
		}
		var payload struct{ Command string }
		if err := ssh.Unmarshal(req.Payload, &payload); err != nil {
			req.Reply(false, nil)
			return
		}
		req.Reply(true, nil)
		code := f.sshExec(payload.Command, channel, channel, channel.Stderr())
		channel.CloseWrite()
		channel.SendRequest("exit-status", false, ssh.Marshal(struct{ Status uint32 }{uint32(code)}))
		return
	}
}

// sshExec runs one exec request: an upload through cat, a rule, or (storage level) the command itself.
func (f *Fake) sshExec(cmd string, stdin io.Reader, stdout, stderr io.Writer) int {
	entry := Entry{Kind: "ssh", Cmd: cmd}
	if m := upload.FindStringSubmatch(cmd); m != nil {
		path := m[1]
		if word, ok := UnquoteWord(path); ok {
			path = word
		}
		local := f.Local(path)
		data, err := io.ReadAll(stdin)
		if err == nil && local != "" {
			if err = os.MkdirAll(dirOf(local), 0o700); err == nil {
				err = os.WriteFile(local, data, 0o600)
			}
		}
		sum := sha256.Sum256(data)
		entry.By, entry.SHA256, entry.Size = "builtin:upload", hex.EncodeToString(sum[:]), int64(len(data))
		if err == nil && local != "" && len(data) <= 64<<20 {
			// kept as uploaded, like the fake adb's pushes: the harness compares what an upload holds
			pushed := filepath.Join(f.Dir, "pushed")
			if err = os.MkdirAll(pushed, 0o700); err == nil {
				err = os.WriteFile(filepath.Join(pushed, entry.SHA256), data, 0o600)
			}
		}
		if err != nil || local == "" {
			fmt.Fprintln(stderr, "cat: cannot write", path)
			return f.recorded(entry, 1)
		}
		return f.recorded(entry, 0)
	}
	r, err := f.runtime()
	if err != nil {
		fmt.Fprintln(stderr, err)
		return 1
	}
	for _, rule := range f.Config.SSH.Rules {
		if !rule.re.MatchString(cmd) || r.Boots < rule.MinBoots || rule.MaxBoots != nil && r.Boots > *rule.MaxBoots {
			continue
		}
		entry.By = rule.Label
		if rule.Exec {
			return f.recorded(entry, f.exec(rule.Rewritten(cmd, f.Dir), stdout, stderr))
		}
		io.WriteString(stdout, rule.Out)
		if len(rule.Outs) > 0 || rule.Reboot {
			calls := 0
			if _, err := f.update(func(r *Runtime) {
				if r.Calls == nil {
					r.Calls = map[string]int{}
				}
				calls = r.Calls[rule.Label]
				r.Calls[rule.Label] = calls + 1
			}); err != nil {
				fmt.Fprintln(stderr, err)
				return f.recorded(entry, 1)
			}
			if len(rule.Outs) > 0 {
				io.WriteString(stdout, rule.Outs[min(calls, len(rule.Outs)-1)])
			}
			if rule.Reboot && calls+1 >= len(rule.Outs) {
				// recorded before the restart: the answer belongs to the boot that gave it
				code := f.recorded(entry, rule.Exit)
				if _, err := f.update(func(r *Runtime) { r.Boots++ }); err != nil {
					fmt.Fprintln(stderr, err)
					return 1
				}
				io.WriteString(stderr, rule.Err)
				return code
			}
		}
		if rule.OutFile != "" {
			data, err := os.ReadFile(f.Dir + string(os.PathSeparator) + rule.OutFile)
			if err != nil {
				fmt.Fprintln(stderr, err)
				return f.recorded(entry, 1)
			}
			stdout.Write(data)
		}
		io.WriteString(stderr, rule.Err)
		return f.recorded(entry, rule.Exit)
	}
	if f.Config.Level == "storage" {
		entry.By = "exec"
		var out bytes.Buffer
		code := f.exec(cmd, &out, stderr)
		stdout.Write(out.Bytes())
		return f.recorded(entry, code)
	}
	entry.By = "unknown"
	fmt.Fprintf(stderr, "fake ssh: no answer for %q\n", cmd)
	return f.recorded(entry, 127)
}

func dirOf(path string) string {
	for i := len(path) - 1; i >= 0; i-- {
		if os.IsPathSeparator(path[i]) {
			return path[:i]
		}
	}
	return "."
}
