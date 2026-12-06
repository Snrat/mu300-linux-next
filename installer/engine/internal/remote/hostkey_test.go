package remote

import (
	"crypto/ed25519"
	"crypto/rand"
	"crypto/rsa"
	"errors"
	"net"
	"testing"
	"time"

	"golang.org/x/crypto/ssh"
)

// twoKeyServer is an SSH server with dropbear's two host keys (RSA and ed25519, RSA added first) that accepts the
// password "root" and nothing else; it returns its address and the ed25519 key.
func twoKeyServer(t *testing.T) (string, ssh.PublicKey) {
	t.Helper()
	rsaKey, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatal(err)
	}
	_, edKey, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	rsaSigner, _ := ssh.NewSignerFromKey(rsaKey)
	edSigner, _ := ssh.NewSignerFromKey(edKey)
	config := &ssh.ServerConfig{PasswordCallback: func(_ ssh.ConnMetadata, password []byte) (*ssh.Permissions, error) {
		if string(password) == "root" {
			return nil, nil
		}
		return nil, errors.New("wrong password")
	}}
	config.AddHostKey(rsaSigner)
	config.AddHostKey(edSigner)
	l, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { l.Close() })
	go func() {
		for {
			c, err := l.Accept()
			if err != nil {
				return
			}
			go func() {
				_, chans, reqs, err := ssh.NewServerConn(c, config)
				if err != nil {
					c.Close()
					return
				}
				go ssh.DiscardRequests(reqs)
				for ch := range chans {
					ch.Reject(ssh.Prohibited, "no sessions here")
				}
			}()
		}
	}()
	return l.Addr().String(), edSigner.PublicKey()
}

// A device with an ed25519 and an RSA host key is bound by its ed25519 key, as the reference (paramiko) binds it:
// x/crypto/ssh's default order would take the RSA key (found on the U30 Air, G5 issue 3).
func TestHostKeyIsEd25519WhenTheDeviceHasOne(t *testing.T) {
	addr, ed := twoKeyServer(t)
	c, err := Dial(addr, "root", "", 10*time.Second)
	if err != nil {
		t.Fatal(err)
	}
	c.Close()
	if c.Fingerprint != Fingerprint(ed) {
		t.Errorf("bound %s, the ed25519 key is %s", c.Fingerprint, Fingerprint(ed))
	}
	again, err := Dial(addr, "root", Fingerprint(ed), 10*time.Second)
	if err != nil {
		t.Fatalf("the same device again: %v", err)
	}
	again.Close()
}
