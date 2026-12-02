package lock

import (
	"os"
	"os/exec"
	"strings"
	"testing"
)

// A second holder in another process is refused; after the first releases, it succeeds.
func TestExclusiveBetweenProcesses(t *testing.T) {
	if os.Getenv("FUSION_LOCK_CHILD") != "" {
		if _, err := Acquire(os.Getenv("FUSION_LOCK_CHILD"), "SERIAL"); err != nil {
			os.Stdout.WriteString("refused: " + err.Error())
			os.Exit(0)
		}
		os.Stdout.WriteString("acquired")
		os.Exit(0)
	}
	dir := t.TempDir()
	held, err := Acquire(dir, "SERIAL")
	if err != nil {
		t.Fatal(err)
	}
	child := func() string {
		cmd := exec.Command(os.Args[0], "-test.run", "TestExclusiveBetweenProcesses")
		cmd.Env = append(os.Environ(), "FUSION_LOCK_CHILD="+dir)
		out, _ := cmd.Output()
		return string(out)
	}
	if out := child(); !strings.HasPrefix(out, "refused: Another installer owns this device") {
		t.Errorf("while held: %q", out)
	}
	held.Release()
	if out := child(); !strings.HasPrefix(out, "acquired") {
		t.Errorf("after release: %q", out)
	}
	other, err := Acquire(dir, "OTHER")
	if err != nil {
		t.Fatal("another identity is another lock:", err)
	}
	other.Release()
}
