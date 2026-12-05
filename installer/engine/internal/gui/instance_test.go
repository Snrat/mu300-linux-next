package gui

import (
	"errors"
	"os"
	"os/exec"
	"testing"
	"time"
)

func waitRaised(t *testing.T, raised chan struct{}) {
	t.Helper()
	select {
	case <-raised:
	case <-time.After(5 * time.Second):
		t.Fatal("the running installer was not asked to raise its window")
	}
}

// shortDir is a temporary folder with a short path: a Unix socket path is limited to about 100 bytes.
func shortDir(t *testing.T) string {
	dir, err := os.MkdirTemp("", "fgi")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { os.RemoveAll(dir) })
	return dir
}

func TestSecondClaimRaisesTheFirst(t *testing.T) {
	dir := shortDir(t)
	first, err := Claim(dir)
	if err != nil {
		t.Fatal(err)
	}
	raised := make(chan struct{}, 4)
	go first.Serve(func() { raised <- struct{}{} })
	if _, err := Claim(dir); !errors.Is(err, ErrRunning) {
		t.Fatalf("second claim: %v", err)
	}
	waitRaised(t, raised)
	first.Close()
	// the claim is free again once the first installer ends
	again, err := Claim(dir)
	if err != nil {
		t.Fatalf("claim after close: %v", err)
	}
	again.Close()
}

// A second process (this test binary started again) finds the first one running and raises it.
func TestSecondProcessRaisesTheFirst(t *testing.T) {
	if dir := os.Getenv("FUSION_GUI_INSTANCE_DIR"); dir != "" {
		_, err := Claim(dir)
		if !errors.Is(err, ErrRunning) {
			os.Exit(3)
		}
		os.Exit(0)
	}
	dir := shortDir(t)
	first, err := Claim(dir)
	if err != nil {
		t.Fatal(err)
	}
	defer first.Close()
	raised := make(chan struct{}, 4)
	go first.Serve(func() { raised <- struct{}{} })
	cmd := exec.Command(os.Args[0], "-test.run=^TestSecondProcessRaisesTheFirst$")
	cmd.Env = append(os.Environ(), "FUSION_GUI_INSTANCE_DIR="+dir)
	if out, err := cmd.CombinedOutput(); err != nil {
		t.Fatalf("second process: %v\n%s", err, out)
	}
	waitRaised(t, raised)
}

// A socket left by an installer that crashed does not block the next start.
func TestStaleSocketIsReplaced(t *testing.T) {
	dir := shortDir(t)
	if err := os.WriteFile(dir+string(os.PathSeparator)+instanceSocket, []byte("stale"), 0o600); err != nil {
		t.Fatal(err)
	}
	i, err := Claim(dir)
	if err != nil {
		t.Fatalf("claim over a stale socket: %v", err)
	}
	i.Close()
}
