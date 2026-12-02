//go:build linux

package fakedev

import (
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"sort"
	"strings"
)

// bwrap runs SCRIPT in bash inside a bubblewrap sandbox shaped like the device: an empty root, the host's
// programs read-only, and the device directory's root/ tree at the device's own paths (/data, /dev/block,
// /sys, /proc, ...), so commands and the scripts they run use device paths unchanged. No network, own
// PID/IPC/UTS namespaces, a private /tmp; only the device directory is writable. A storage-level command
// that goes wrong (an empty variable in `rm -rf "$T"/`, a `reboot`) cannot reach the computer it runs on.
func bwrap(f *Fake, script string, stdout, stderr io.Writer) (int, error) {
	program, err := exec.LookPath("bwrap")
	if err != nil {
		return 0, fmt.Errorf("the storage level needs bubblewrap (bwrap): %w", err)
	}
	args := []string{"--tmpfs", "/", "--ro-bind", "/usr", "/usr", "--ro-bind-try", "/etc", "/etc"}
	for _, dir := range []string{"bin", "sbin", "lib", "lib64"} {
		if target, err := os.Readlink("/" + dir); err == nil {
			args = append(args, "--symlink", target, "/"+dir)
		} else {
			args = append(args, "--ro-bind-try", "/"+dir, "/"+dir)
		}
	}
	args = append(args, "--dev", "/dev", "--tmpfs", "/tmp", "--bind", f.Dir, f.Dir)
	entries, err := os.ReadDir(f.Root())
	if err != nil {
		return 0, err
	}
	names := make([]string, 0, len(entries))
	for _, e := range entries {
		if e.IsDir() {
			names = append(names, e.Name())
		}
	}
	sort.Strings(names)
	proc := false
	for _, name := range names {
		source := filepath.Join(f.Root(), name)
		switch name {
		case "dev":
			if info, err := os.Stat(filepath.Join(source, "block")); err == nil && info.IsDir() {
				args = append(args, "--bind", filepath.Join(source, "block"), "/dev/block")
			}
		case "tmp":
		default:
			proc = proc || name == "proc"
			args = append(args, "--bind", source, "/"+name)
		}
	}
	if !proc {
		args = append(args, "--proc", "/proc")
	}
	if strings.Contains(script, "run.sh") {
		names := make([]string, 0, len(f.Config.StandIns))
		for name := range f.Config.StandIns {
			names = append(names, name)
		}
		sort.Strings(names)
		for _, name := range names {
			pushed, _ := filepath.Glob(filepath.Join(f.Root(), "data", "local", "tmp", "*", name))
			for _, path := range pushed {
				device := "/" + filepath.ToSlash(strings.TrimPrefix(path, f.Root()+string(filepath.Separator)))
				args = append(args, "--ro-bind", filepath.Join(f.Dir, filepath.FromSlash(f.Config.StandIns[name])), device)
			}
		}
	}
	for _, o := range f.Config.Overlays {
		if o.When == "" || !strings.Contains(script, o.When) {
			continue
		}
		matches, _ := filepath.Glob(filepath.Join(f.Root(), filepath.FromSlash(o.Glob)))
		sort.Strings(matches)
		for _, path := range matches {
			device := "/" + filepath.ToSlash(strings.TrimPrefix(path, f.Root()+string(filepath.Separator)))
			args = append(args, "--ro-bind", filepath.Join(f.Dir, filepath.FromSlash(o.File)), device)
		}
	}
	args = append(args,
		"--unshare-all", "--die-with-parent", "--new-session",
		"--clearenv",
		"--setenv", "PATH", filepath.Join(f.Dir, "tools")+":/usr/bin:/bin:/usr/sbin:/sbin",
		"--setenv", "FUSION_FAKEADB_STATE", f.Dir,
		"--setenv", "LC_ALL", "C",
		"--setenv", "HOME", "/",
		"--chdir", "/",
		"bash", "-c", script)
	cmd := exec.Command(program, args...)
	cmd.Stdout, cmd.Stderr = stdout, stderr
	err = cmd.Run()
	var exit *exec.ExitError
	if errors.As(err, &exit) {
		return exit.ExitCode(), nil
	}
	return 0, err
}
