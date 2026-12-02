//go:build linux

package fakedev

import (
	"errors"
	"fmt"
	"io"
	"os/exec"
	"path/filepath"
)

// bwrap runs SCRIPT in bash inside bubblewrap: the host read-only, no network, own PID/IPC/UTS
// namespaces, a private /tmp, and only the device directory writable. A storage-level command that goes
// wrong (an empty variable in `rm -rf "$T"/`, a `reboot`) cannot reach the computer it runs on.
func bwrap(f *Fake, script string, stdout, stderr io.Writer) (int, error) {
	program, err := exec.LookPath("bwrap")
	if err != nil {
		return 0, fmt.Errorf("the storage level needs bubblewrap (bwrap): %w", err)
	}
	bash, err := exec.LookPath("bash")
	if err != nil {
		return 0, err
	}
	args := []string{
		"--ro-bind", "/", "/",
		"--dev", "/dev",
		"--proc", "/proc",
		"--tmpfs", "/tmp",
		"--bind", f.Dir, f.Dir,
		"--unshare-all", "--die-with-parent", "--new-session",
		"--clearenv",
		"--setenv", "PATH", filepath.Join(f.Dir, "tools") + ":/usr/bin:/bin:/usr/sbin:/sbin",
		"--setenv", "FUSION_FAKEADB_STATE", f.Dir,
		"--setenv", "LC_ALL", "C",
		"--setenv", "HOME", f.Root(),
		"--chdir", f.Root(),
		bash, "-c", script,
	}
	cmd := exec.Command(program, args...)
	cmd.Stdout, cmd.Stderr = stdout, stderr
	err = cmd.Run()
	var exit *exec.ExitError
	if errors.As(err, &exit) {
		return exit.ExitCode(), nil
	}
	return 0, err
}
