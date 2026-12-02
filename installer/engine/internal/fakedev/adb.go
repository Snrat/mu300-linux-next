package fakedev

import (
	"bytes"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strings"
)

// Main runs one adb command line against the device directory and returns adb's exit status.
func (f *Fake) Main(args []string, stdout, stderr io.Writer) int {
	serial := os.Getenv("ANDROID_SERIAL")
	for len(args) > 0 {
		switch args[0] {
		case "-s":
			if len(args) < 2 {
				fmt.Fprintln(stderr, "adb: -s requires an argument")
				return 1
			}
			serial, args = args[1], args[2:]
			continue
		case "-t", "-H", "-P", "-L":
			if len(args) < 2 {
				fmt.Fprintf(stderr, "adb: %s requires an argument\n", args[0])
				return 1
			}
			args = args[2:]
			continue
		}
		break
	}
	if len(args) == 0 {
		fmt.Fprintln(stderr, "adb: no command")
		return 1
	}
	command, rest := args[0], args[1:]
	switch command {
	case "devices":
		return f.devices(rest, stdout)
	case "connect":
		return f.connect(rest, stdout, stderr)
	case "disconnect":
		return f.disconnect(rest, stdout, stderr)
	case "version", "start-server", "kill-server":
		if command == "version" {
			fmt.Fprintln(stdout, "Android Debug Bridge version 1.0.41 (fusion conformance fake)")
		}
		return 0
	}
	device, code := f.target(serial, stderr)
	if code != 0 {
		f.Record(Entry{Kind: kindOf(command), Serial: serial, Cmd: strings.Join(rest, " "), Exit: code,
			By: "no-device"})
		return code
	}
	switch command {
	case "get-state":
		fmt.Fprintln(stdout, device.State)
		return f.recorded(Entry{Kind: "state", Serial: device.Serial}, 0)
	case "wait-for-device":
		return f.recorded(Entry{Kind: "state", Serial: device.Serial, Cmd: "wait-for-device"}, 0)
	case "shell":
		return f.shell(device, strings.Join(rest, " "), stdout, stderr)
	case "push":
		return f.push(device, rest, stdout, stderr)
	case "pull":
		return f.pull(device, rest, stdout, stderr)
	case "reboot":
		if _, err := f.update(func(r *Runtime) { r.Boots++ }); err != nil {
			fmt.Fprintln(stderr, err)
			return 1
		}
		return f.recorded(Entry{Kind: "reboot", Serial: device.Serial, Cmd: strings.Join(rest, " ")}, 0)
	}
	fmt.Fprintf(stderr, "fake adb: no answer for %q\n", strings.Join(args, " "))
	return f.recorded(Entry{Kind: "unknown", Serial: device.Serial, Cmd: strings.Join(args, " "), By: "unknown"},
		127)
}

func kindOf(command string) string {
	switch command {
	case "shell", "push", "pull", "reboot":
		return command
	case "get-state", "wait-for-device":
		return "state"
	}
	return "unknown"
}

// recorded writes E with exit status CODE and returns CODE; a trace that cannot be written fails the call.
func (f *Fake) recorded(e Entry, code int) int {
	e.Exit = code
	if err := f.Record(e); err != nil {
		fmt.Fprintln(os.Stderr, "fake adb:", err)
		return 1
	}
	return code
}

func (f *Fake) attached() ([]Device, error) {
	r, err := f.runtime()
	if err != nil {
		return nil, err
	}
	return append(append([]Device(nil), f.Config.Devices...), r.Connected...), nil
}

// target is the device a command goes to, as adb chooses it: the serial asked for, or the only one.
func (f *Fake) target(serial string, stderr io.Writer) (Device, int) {
	devices, err := f.attached()
	if err != nil {
		fmt.Fprintln(stderr, "fake adb:", err)
		return Device{}, 1
	}
	var found *Device
	if serial != "" {
		for i := range devices {
			if devices[i].Serial == serial {
				found = &devices[i]
			}
		}
		if found == nil {
			fmt.Fprintf(stderr, "adb: device '%s' not found\n", serial)
			return Device{}, 1
		}
	} else {
		switch len(devices) {
		case 0:
			fmt.Fprintln(stderr, "adb: no devices/emulators found")
			return Device{}, 1
		case 1:
			found = &devices[0]
		default:
			fmt.Fprintln(stderr, "adb: more than one device/emulator")
			return Device{}, 1
		}
	}
	switch found.State {
	case "device":
		return *found, 0
	case "unauthorized":
		fmt.Fprintln(stderr, "adb: device unauthorized.\nThis adb server's $ADB_VENDOR_KEYS is not set")
	default:
		fmt.Fprintf(stderr, "adb: device %s\n", found.State)
	}
	return Device{}, 1
}

func (f *Fake) devices(args []string, stdout io.Writer) int {
	devices, err := f.attached()
	if err != nil {
		fmt.Fprintln(os.Stderr, "fake adb:", err)
		return 1
	}
	long := len(args) > 0 && args[0] == "-l"
	var b strings.Builder
	b.WriteString("List of devices attached\n")
	for i, d := range devices {
		if !long {
			fmt.Fprintf(&b, "%s\t%s\n", d.Serial, d.State)
			continue
		}
		fmt.Fprintf(&b, "%-22s %s", d.Serial, d.State)
		if d.State == "device" {
			for _, field := range [][2]string{{"product", d.Product}, {"model", d.Model}, {"device", d.Name}} {
				if field[1] != "" {
					fmt.Fprintf(&b, " %s:%s", field[0], field[1])
				}
			}
		}
		fmt.Fprintf(&b, " transport_id:%d\n", i+1)
	}
	b.WriteString("\n")
	io.WriteString(stdout, b.String())
	return f.recorded(Entry{Kind: "devices", Cmd: strings.Join(args, " ")}, 0)
}

func endpoint(address string) string {
	if strings.HasPrefix(address, "[") {
		if strings.Contains(address, "]:") {
			return address
		}
		return address + ":5555"
	}
	if strings.Count(address, ":") == 1 {
		return address
	}
	return address + ":5555"
}

func (f *Fake) connect(args []string, stdout, stderr io.Writer) int {
	if len(args) != 1 {
		fmt.Fprintln(stderr, "adb: usage: adb connect HOST[:PORT]")
		return 1
	}
	target := endpoint(args[0])
	var known *Device
	for i := range f.Config.Connectable {
		if f.Config.Connectable[i].Serial == target {
			known = &f.Config.Connectable[i]
		}
	}
	if known == nil {
		fmt.Fprintf(stdout, "failed to connect to '%s': Connection refused\n", target)
		return f.recorded(Entry{Kind: "connect", Cmd: target}, 1)
	}
	already := false
	if _, err := f.update(func(r *Runtime) {
		for _, d := range r.Connected {
			if d.Serial == target {
				already = true
			}
		}
		if !already {
			r.Connected = append(r.Connected, *known)
		}
	}); err != nil {
		fmt.Fprintln(stderr, "fake adb:", err)
		return 1
	}
	if already {
		fmt.Fprintf(stdout, "already connected to %s\n", target)
	} else {
		fmt.Fprintf(stdout, "connected to %s\n", target)
	}
	return f.recorded(Entry{Kind: "connect", Cmd: target}, 0)
}

func (f *Fake) disconnect(args []string, stdout, stderr io.Writer) int {
	target := ""
	if len(args) == 1 {
		target = endpoint(args[0])
	} else if len(args) > 1 {
		fmt.Fprintln(stderr, "adb: usage: adb disconnect [HOST[:PORT]]")
		return 1
	}
	removed := false
	if _, err := f.update(func(r *Runtime) {
		kept := r.Connected[:0]
		for _, d := range r.Connected {
			if target == "" || d.Serial == target {
				removed = true
				continue
			}
			kept = append(kept, d)
		}
		r.Connected = kept
	}); err != nil {
		fmt.Fprintln(stderr, "fake adb:", err)
		return 1
	}
	if target != "" && !removed {
		fmt.Fprintf(stderr, "error: no such device '%s'\n", target)
		return f.recorded(Entry{Kind: "disconnect", Cmd: target}, 1)
	}
	if target == "" {
		fmt.Fprintln(stdout, "disconnected everything")
	} else {
		fmt.Fprintf(stdout, "disconnected %s\n", target)
	}
	return f.recorded(Entry{Kind: "disconnect", Cmd: target}, 0)
}

var pushPreparation = regexp.MustCompile(`^mkdir -p (\S+); chown 2000:2000 (\S+); chmod 700 (\S+)$`)

func (f *Fake) shell(device Device, text string, stdout, stderr io.Writer) int {
	inner, root := SplitRoot(text)
	entry := Entry{Kind: "shell", Serial: device.Serial, Root: root, Cmd: inner}
	r, err := f.runtime()
	if err != nil {
		fmt.Fprintln(stderr, "fake adb:", err)
		return 1
	}
	for _, rule := range f.Config.Rules {
		if !rule.re.MatchString(inner) || rule.Root != nil && *rule.Root != root ||
			r.Boots < rule.MinBoots || rule.MaxBoots != nil && r.Boots > *rule.MaxBoots {
			continue
		}
		entry.By = rule.Label
		if rule.Exec {
			return f.recorded(entry, f.exec(inner, stdout, stderr))
		}
		io.WriteString(stdout, rule.Out)
		if rule.OutFile != "" {
			data, err := os.ReadFile(filepath.Join(f.Dir, filepath.FromSlash(rule.OutFile)))
			if err != nil {
				fmt.Fprintln(stderr, "fake adb:", err)
				return f.recorded(entry, 1)
			}
			stdout.Write(data)
		}
		io.WriteString(stderr, rule.Err)
		return f.recorded(entry, rule.Exit)
	}
	if f.Config.Level == "storage" {
		entry.By = "exec"
		return f.recorded(entry, f.exec(inner, stdout, stderr))
	}
	if out, name, ok := f.builtin(r, inner); ok {
		entry.By = "builtin:" + name
		io.WriteString(stdout, out)
		return f.recorded(entry, 0)
	}
	entry.By = "unknown"
	fmt.Fprintf(stderr, "fake adb: no answer for shell command %q\n", inner)
	return f.recorded(entry, 127)
}

// builtin answers the few commands every scenario needs without a rule (scripted level).
func (f *Fake) builtin(r Runtime, cmd string) (string, string, bool) {
	fields := strings.Fields(cmd)
	switch {
	case cmd == "getprop":
		return strings.Join(f.allProps(r), "\n") + "\n", "getprop", true
	case len(fields) == 2 && fields[0] == "getprop" && cmd == "getprop "+fields[1]:
		value, _ := f.prop(r, fields[1])
		return value + "\n", "getprop", true
	case len(fields) == 2 && fields[0] == "sha256sum" && cmd == "sha256sum "+fields[1]:
		path := fields[1]
		if word, ok := UnquoteWord(path); ok {
			path = word
		}
		local := f.Local(path)
		if local == "" {
			return "", "", false
		}
		sum, _, err := fileSHA256(local)
		if err != nil {
			return "", "", false
		}
		return sum + "  " + path + "\n", "sha256sum", true
	}
	if m := pushPreparation.FindStringSubmatch(cmd); m != nil && m[1] == m[2] && m[2] == m[3] {
		path := m[1]
		if word, ok := UnquoteWord(path); ok {
			path = word
		}
		if local := f.Local(path); local != "" && os.MkdirAll(local, 0o700) == nil {
			return "", "push-preparation", true
		}
	}
	return "", "", false
}

func (f *Fake) remoteLocal(remote, local string) (string, error) {
	target := f.Local(remote)
	if target == "" {
		return "", fmt.Errorf("remote path %q is outside the fake device", remote)
	}
	if strings.HasSuffix(remote, "/") {
		target = filepath.Join(target, filepath.Base(local))
	} else if info, err := os.Stat(target); err == nil && info.IsDir() {
		target = filepath.Join(target, filepath.Base(local))
	}
	return target, nil
}

func (f *Fake) push(device Device, args []string, stdout, stderr io.Writer) int {
	files := args[:0:0]
	for _, a := range args {
		if a != "--sync" {
			files = append(files, a)
		}
	}
	if len(files) != 2 {
		fmt.Fprintln(stderr, "fake adb: push takes one local file and one remote path")
		return f.recorded(Entry{Kind: "push", Serial: device.Serial, Cmd: strings.Join(args, " ")}, 1)
	}
	local, remote := files[0], files[1]
	sum, size, err := fileSHA256(local)
	if err != nil {
		fmt.Fprintf(stderr, "adb: error: cannot stat '%s': %v\n", local, err)
		return f.recorded(Entry{Kind: "push", Serial: device.Serial, Remote: remote}, 1)
	}
	target, err := f.remoteLocal(remote, local)
	if err == nil {
		err = copyFile(local, target, 0o644)
	}
	if err == nil && f.Config.Level == "storage" && filepath.Base(target) == "busybox" {
		err = hostBusybox(target)
	}
	if err != nil {
		fmt.Fprintln(stderr, "adb: error:", err)
		return f.recorded(Entry{Kind: "push", Serial: device.Serial, Remote: remote, SHA256: sum, Size: size}, 1)
	}
	// Small files (scripts, settings) are kept as pushed: their text holds the run's random names, which
	// the harness normalises before it compares their hashes.
	if size <= 64<<10 {
		if err := copyFile(local, filepath.Join(f.Dir, "pushed", sum), 0o600); err != nil {
			fmt.Fprintln(stderr, "fake adb:", err)
			return 1
		}
	}
	fmt.Fprintf(stdout, "%s: 1 file pushed, 0 skipped. (%d bytes)\n", local, size)
	return f.recorded(Entry{Kind: "push", Serial: device.Serial, Remote: remote, SHA256: sum, Size: size}, 0)
}

// hostBusybox keeps the pushed (ARM64) busybox beside TARGET and puts the host's busybox in its place,
// so that the storage level can run the installer's "$BB" commands.
func hostBusybox(target string) error {
	host, err := exec.LookPath("busybox")
	if err != nil {
		return nil // the scenario's rules have to answer every "$BB" command
	}
	if err := os.Rename(target, target+".pushed"); err != nil {
		return err
	}
	script := "#!/bin/sh\nexec " + host + " \"$@\"\n"
	return os.WriteFile(target, []byte(script), 0o755)
}

func (f *Fake) pull(device Device, args []string, stdout, stderr io.Writer) int {
	if len(args) != 2 {
		fmt.Fprintln(stderr, "fake adb: pull takes one remote file and one local path")
		return f.recorded(Entry{Kind: "pull", Serial: device.Serial, Cmd: strings.Join(args, " ")}, 1)
	}
	remote, local := args[0], args[1]
	source := f.Local(remote)
	info, err := os.Stat(source)
	if source == "" || err != nil || !info.Mode().IsRegular() {
		fmt.Fprintf(stderr, "adb: error: failed to stat remote object '%s': No such file or directory\n", remote)
		return f.recorded(Entry{Kind: "pull", Serial: device.Serial, Remote: remote}, 1)
	}
	if info, err := os.Stat(local); err == nil && info.IsDir() {
		local = filepath.Join(local, filepath.Base(source))
	}
	sum, size, err := fileSHA256(source)
	if err == nil {
		err = copyFile(source, local, 0o644)
	}
	if err != nil {
		fmt.Fprintln(stderr, "adb: error:", err)
		return f.recorded(Entry{Kind: "pull", Serial: device.Serial, Remote: remote}, 1)
	}
	fmt.Fprintf(stdout, "%s: 1 file pulled, 0 skipped. (%d bytes)\n", remote, size)
	return f.recorded(Entry{Kind: "pull", Serial: device.Serial, Remote: remote, SHA256: sum, Size: size}, 0)
}

// exec runs CMD at the storage level and returns its exit status.
func (f *Fake) exec(cmd string, stdout, stderr io.Writer) int {
	if f.Config.Level != "storage" {
		fmt.Fprintln(stderr, "fake adb: exec rules need the storage level")
		return 127
	}
	if err := f.tools(); err != nil {
		fmt.Fprintln(stderr, "fake adb:", err)
		return 1
	}
	sandbox := f.Sandbox
	if sandbox == nil {
		sandbox = bwrap
	}
	// A device answers with device paths: what the sandbox prints under root/ (readlink -f, sha256sum,
	// error messages) is mapped back before it reaches the installer.
	var out, errs bytes.Buffer
	code, err := sandbox(f, f.Rewrite(cmd), &out, &errs)
	root := []byte(f.Root())
	stdout.Write(bytes.ReplaceAll(out.Bytes(), root, nil))
	stderr.Write(bytes.ReplaceAll(errs.Bytes(), root, nil))
	if err != nil {
		fmt.Fprintln(stderr, "fake adb:", err)
		return 1
	}
	return code
}
