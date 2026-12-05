package gui

import (
	"errors"
	"os"
	"testing"
)

// shortDir is a temporary folder with a short path: a Unix socket path is limited to about 100 bytes.
func shortDir(t *testing.T) string {
	dir, err := os.MkdirTemp("", "fgi")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { os.RemoveAll(dir) })
	return dir
}

// While one installer holds the claim another start is refused; once it ends the claim is free again.
func TestSecondClaimIsRefused(t *testing.T) {
	quickRaise(t)
	dir := shortDir(t)
	first, err := Claim(dir)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := Claim(dir); !errors.Is(err, ErrRunning) {
		t.Fatalf("second claim: %v", err)
	}
	first.Close()
	again, err := Claim(dir)
	if err != nil {
		t.Fatalf("claim after close: %v", err)
	}
	again.Close()
	// a claim given up and taken again leaves nothing that blocks the next start
	third, err := Claim(dir)
	if err != nil {
		t.Fatalf("third claim: %v", err)
	}
	third.Close()
}
