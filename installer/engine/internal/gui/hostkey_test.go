package gui

import (
	"crypto/ed25519"
	"crypto/rand"
	"crypto/rsa"
	"errors"
	"net"
	"strings"
	"testing"
	"time"

	"golang.org/x/crypto/ssh"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/remote"
)

// The key the user is asked to check is the one every login of the operation binds: on a device with dropbear's
// RSA and ed25519 keys both are its ed25519 key (G5 issue 3: the page showed the RSA key and named the ed25519 file).
func TestShownHostKeyIsTheBoundOne(t *testing.T) {
	rsaKey, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatal(err)
	}
	_, edKey, _ := ed25519.GenerateKey(rand.Reader)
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
	defer l.Close()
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
	key, err := ReadHostKey(l.Addr().String(), 10*time.Second)
	if err != nil {
		t.Fatal(err)
	}
	if key.Type != "ssh-ed25519" || key.Fingerprint != remote.Fingerprint(edSigner.PublicKey()) {
		t.Errorf("shown %s %s, want the ed25519 key", key.Type, key.Fingerprint)
	}
	c, err := remote.Dial(l.Addr().String(), "root", key.Fingerprint, 10*time.Second)
	if err != nil {
		t.Fatalf("the login with the shown key bound: %v", err)
	}
	c.Close()
	if got := HostKeyCommand(key.Type); got != "dropbearkey -y -f /etc/dropbear/dropbear_ed25519_host_key" {
		t.Errorf("command %q", got)
	}
}

// The command on the host key page names the file of the key shown.
func TestHostKeyCommandFollowsTheKeyType(t *testing.T) {
	for keyType, file := range map[string]string{
		"ssh-ed25519": "dropbear_ed25519_host_key", "ssh-rsa": "dropbear_rsa_host_key",
		"ecdsa-sha2-nistp256": "dropbear_ecdsa_host_key", "ecdsa-sha2-nistp521": "dropbear_ecdsa_host_key",
	} {
		if got := HostKeyCommand(keyType); got != "dropbearkey -y -f /etc/dropbear/"+file {
			t.Errorf("%s: %q", keyType, got)
		}
	}
	if got := HostKeyCommand("sk-ssh-ed25519@openssh.com"); !strings.Contains(got, "dropbear_*_host_key") {
		t.Errorf("an unknown type must list every key: %q", got)
	}
	for _, lang := range []Lang{"zh", "en"} {
		text := lang.T("remote.key.desc", "192.168.77.1", "ssh-rsa", HostKeyCommand("ssh-rsa"))
		if !strings.Contains(text, "dropbear_rsa_host_key") || strings.Contains(text, "ed25519") || strings.Contains(text, "%!") {
			t.Errorf("%s: %s", lang, text)
		}
	}
}
