package fakedev

import (
	"bytes"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"sort"
	"strings"
)

// ToolNames are the Android programs the storage level provides; the fake adb runs as each of them
// through a link named after it in tools/.
var ToolNames = []string{"getprop", "setprop", "blockdev", "su", "nsenter", "df", "tar", "find", "sync"}

// IsTool reports whether the fake adb was started as one of the tools.
func IsTool(name string) bool {
	for _, n := range ToolNames {
		if n == name {
			return true
		}
	}
	return false
}

// toolProgram is the copy of the fake adb in tools/ that the links name. A copy, not a link to the
// running executable: the sandbox's private /tmp would hide an executable that lives in the host's.
const toolProgram = "fakeadb-tool"

// tools puts this executable in tools/ and the links named after each tool beside it.
func (f *Fake) tools() error {
	self, err := os.Executable()
	if err != nil {
		return err
	}
	dir := filepath.Join(f.Dir, "tools")
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return err
	}
	program := filepath.Join(dir, toolProgram)
	mine, _, err := fileSHA256(self)
	if err != nil {
		return err
	}
	if present, _, err := fileSHA256(program); err != nil || present != mine {
		if err := copyFile(self, program, 0o755); err != nil {
			return err
		}
	}
	for _, name := range ToolNames {
		link := filepath.Join(dir, name)
		if target, err := os.Readlink(link); err == nil && target == toolProgram {
			continue
		}
		os.Remove(link)
		if err := os.Symlink(toolProgram, link); err != nil {
			return err
		}
	}
	return nil
}

// Tool runs the Android program NAME inside the storage level's sandbox.
func (f *Fake) Tool(name string, args []string, stdin io.Reader, stdout, stderr io.Writer) int {
	switch name {
	case "getprop":
		r, err := f.runtime()
		if err != nil {
			fmt.Fprintln(stderr, "getprop:", err)
			return 1
		}
		if len(args) == 0 {
			for _, line := range f.allProps(r) {
				fmt.Fprintln(stdout, line)
			}
			return 0
		}
		value, _ := f.prop(r, args[0])
		if value == "" && len(args) > 1 {
			value = args[1]
		}
		fmt.Fprintln(stdout, value)
		return 0
	case "setprop":
		if len(args) != 2 {
			fmt.Fprintln(stderr, "usage: setprop NAME VALUE")
			return 1
		}
		if _, err := f.update(func(r *Runtime) {
			if r.Props == nil {
				r.Props = map[string]string{}
			}
			r.Props[args[0]] = args[1]
		}); err != nil {
			fmt.Fprintln(stderr, "setprop:", err)
			return 1
		}
		return f.recorded(Entry{Kind: "tool", Cmd: "setprop " + args[0] + " " + args[1]}, 0)
	case "blockdev":
		return f.blockdev(args, stdout, stderr)
	case "df":
		return f.df(args, stdout, stderr)
	case "tar":
		return deterministicTar(args, stdin, stdout, stderr)
	case "find":
		return sortedFind(args, stdout, stderr)
	case "sync":
		// `sync` and `sync FILE...` alike flush the file system that holds the device's files, not every file
		// system of the computer the harness runs on: an unrelated mount that stops answering (a stalled FUSE
		// file system elsewhere in the same VM) would otherwise hang the device script forever.
		if err := syncDevice(f.Dir); err != nil {
			fmt.Fprintln(stderr, "sync:", err)
			return 1
		}
		return 0
	case "su":
		if len(args) == 2 && args[0] == "-c" {
			return run(exec.Command("bash", "-c", args[1]), stdin, stdout, stderr)
		}
		fmt.Fprintln(stderr, "su: only `su -c COMMAND` is provided")
		return 1
	case "nsenter":
		i := 0
		for i < len(args) && strings.HasPrefix(args[i], "-") {
			if args[i] == "-t" || args[i] == "--target" {
				i++
			}
			i++
		}
		if i >= len(args) {
			fmt.Fprintln(stderr, "nsenter: no program")
			return 1
		}
		return run(exec.Command(args[i], args[i+1:]...), stdin, stdout, stderr)
	}
	fmt.Fprintf(stderr, "fake adb: no tool %s\n", name)
	return 127
}

func (f *Fake) blockdev(args []string, stdout, stderr io.Writer) int {
	if len(args) != 2 {
		fmt.Fprintln(stderr, "usage: blockdev --getsize64|--getsz|--getss|--rereadpt|--flushbufs DEVICE")
		return 1
	}
	switch args[0] {
	case "--rereadpt", "--flushbufs":
		return f.recorded(Entry{Kind: "tool", Cmd: "blockdev " + args[0] + " " + f.devicePath(args[1])}, 0)
	case "--getss":
		fmt.Fprintln(stdout, f.Config.SectorSize)
		return 0
	}
	info, err := os.Stat(args[1])
	if err != nil {
		fmt.Fprintf(stderr, "blockdev: %v\n", err)
		return 1
	}
	switch args[0] {
	case "--getsize64":
		fmt.Fprintln(stdout, info.Size())
	case "--getsz":
		fmt.Fprintln(stdout, info.Size()/512)
	default:
		fmt.Fprintf(stderr, "blockdev: unknown option %s\n", args[0])
		return 1
	}
	return 0
}

// df answers `df [-P] [-k] PATH...` from device.json's "df" (the host's free space would make every run
// differ): the mount point with the longest matching prefix describes each path.
func (f *Fake) df(args []string, stdout, stderr io.Writer) int {
	var paths []string
	for _, a := range args {
		if strings.HasPrefix(a, "-") {
			if strings.Trim(a, "-Pk") != "" {
				fmt.Fprintf(stderr, "df: option %s is not provided\n", a)
				return 1
			}
			continue
		}
		paths = append(paths, a)
	}
	if len(paths) == 0 {
		fmt.Fprintln(stderr, "df: name the paths")
		return 1
	}
	fmt.Fprintln(stdout, "Filesystem     1024-blocks    Used Available Capacity Mounted on")
	for _, p := range paths {
		device := f.devicePath(p)
		mount := ""
		for m := range f.Config.Df {
			if (device == m || strings.HasPrefix(device, strings.TrimSuffix(m, "/")+"/")) && len(m) > len(mount) {
				mount = m
			}
		}
		if mount == "" {
			fmt.Fprintf(stderr, "df: %s: no mount point in device.json\n", device)
			return 1
		}
		d := f.Config.Df[mount]
		capacity := int64(0)
		if d.Blocks > 0 {
			capacity = (d.Used*100 + d.Blocks - 1) / d.Blocks
		}
		fmt.Fprintf(stdout, "%-14s %11d %7d %9d %7d%% %s\n", d.Filesystem, d.Blocks, d.Used, d.Available, capacity, mount)
	}
	return 0
}

func hostTool(name string) string {
	for _, dir := range []string{"/usr/bin", "/bin", "/usr/sbin", "/sbin"} {
		if info, err := os.Stat(filepath.Join(dir, name)); err == nil && !info.IsDir() {
			return filepath.Join(dir, name)
		}
	}
	return name
}

// deterministicTar is the host's tar; an archive it creates has sorted names, time 0 and owner 0, so the
// same files give the same bytes on every machine (Android's toybox tar the installers call makes them
// the same way for this purpose: the harness compares their hashes).
func deterministicTar(args []string, stdin io.Reader, stdout, stderr io.Writer) int {
	create := false
	for _, a := range args {
		if a == "--create" || strings.HasPrefix(a, "-") && !strings.HasPrefix(a, "--") && strings.Contains(a, "c") {
			create = true
		}
	}
	if create {
		args = append([]string{"--sort=name", "--mtime=@0", "--owner=0", "--group=0", "--numeric-owner",
			"--format=gnu"}, args...)
	}
	return run(exec.Command(hostTool("tar"), args...), stdin, stdout, stderr)
}

// sortedFind is the host's find with its results in sorted order, also for -exec ... {} + and ;.
func sortedFind(args []string, stdout, stderr io.Writer) int {
	at := -1
	for i, a := range args {
		if a == "-exec" {
			at = i
			break
		}
	}
	end := -1
	if at >= 0 {
		for i := at + 1; i < len(args); i++ {
			if args[i] == "+" || args[i] == ";" {
				end = i
				break
			}
		}
	}
	search := args
	if end > 0 {
		search = append(append([]string{}, args[:at]...), args[end+1:]...)
	}
	var out bytes.Buffer
	cmd := exec.Command(hostTool("find"), append(search, "-print0")...)
	cmd.Stdout, cmd.Stderr = &out, stderr
	code := run(cmd, nil, &out, stderr)
	paths := strings.Split(strings.TrimSuffix(out.String(), "\x00"), "\x00")
	if out.Len() == 0 {
		paths = nil
	}
	sort.Strings(paths)
	if end < 0 {
		for _, p := range paths {
			fmt.Fprintln(stdout, p)
		}
		return code
	}
	command := args[at+1 : end]
	expand := func(files []string) []string {
		var out []string
		for _, a := range command {
			if a == "{}" {
				out = append(out, files...)
			} else {
				out = append(out, a)
			}
		}
		return out
	}
	if args[end] == "+" {
		if len(paths) == 0 {
			return code
		}
		line := expand(paths)
		if c := run(exec.Command(line[0], line[1:]...), nil, stdout, stderr); c != 0 {
			return c
		}
		return code
	}
	for _, p := range paths {
		line := expand([]string{p})
		if c := run(exec.Command(line[0], line[1:]...), nil, stdout, stderr); c != 0 {
			code = c
		}
	}
	return code
}

// devicePath turns a path of root/ back into the device's, for the trace.
func (f *Fake) devicePath(local string) string {
	if rest, ok := strings.CutPrefix(local, f.Root()); ok && strings.HasPrefix(rest, "/") {
		return rest
	}
	return local
}

func run(cmd *exec.Cmd, stdin io.Reader, stdout, stderr io.Writer) int {
	cmd.Stdin, cmd.Stdout, cmd.Stderr = stdin, stdout, stderr
	err := cmd.Run()
	var exit *exec.ExitError
	if errors.As(err, &exit) {
		return exit.ExitCode()
	}
	if err != nil {
		fmt.Fprintln(stderr, err)
		return 127
	}
	return 0
}
