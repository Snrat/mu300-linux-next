package adb

import (
	"bytes"
	"context"
	"errors"
	"os/exec"
	"strconv"
	"strings"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pystr"
)

// LegacyTimeout is the desktop installer's ADB budget (Android.call's 1800 seconds).
const LegacyTimeout = 1800 * time.Second

// LegacyCall is desktop/installer.py's Android.call: adb ARGS for this device, its raw output on success.
// A nonzero exit is a RuntimeError with stderr and stdout; the budget running out is a TimeoutError that
// warns against repeating a storage write.
func (c *Client) LegacyCall(timeout time.Duration, args ...string) ([]byte, error) {
	argv := c.Command(args...)
	label := "legacy ADB " + strings.Join(quoteAll(args), " ")
	c.log("BEGIN %s", label)
	ctx, cancel := context.WithTimeout(context.Background(), timeout)
	defer cancel()
	cmd := exec.CommandContext(ctx, c.Exe, argv...)
	hide(cmd)
	var stdout, stderr bytes.Buffer
	cmd.Stdout, cmd.Stderr = &stdout, &stderr
	err := cmd.Run()
	if ctx.Err() == context.DeadlineExceeded {
		c.log("FAILED %s: timeout", label)
		return nil, fault.New(fault.Timeout, "ADB operation timed out; do not retry a storage write blindly")
	}
	var exit *exec.ExitError
	if err != nil && !errors.As(err, &exit) {
		c.log("FAILED %s: %v", label, err)
		return nil, fault.New(fault.NotFound, "%s", err.Error())
	}
	if exit != nil {
		message := pystr.Strip(Decode(stderr.Bytes()) + "\n" + Decode(stdout.Bytes()))
		if message == "" {
			message = "ADB " + args[0] + " failed, exit " + strconv.Itoa(exit.ExitCode()) + "; check the device connection"
		}
		c.log("FAILED %s: %s", label, message)
		return nil, fault.New(fault.Failed, "%s", message)
	}
	c.log("END %s", label)
	return stdout.Bytes(), nil
}

// LegacyShell is Android.shell: SCRIPT through `su -c` when ROOT and the plain shell is not root
// (SU true), otherwise `sh -c`, its output decoded without CR.
func (c *Client) LegacyShell(script string, root, su bool, timeout time.Duration) (string, error) {
	prefix := "sh -c "
	if root && su {
		prefix = "su -c "
	}
	out, err := c.LegacyCall(timeout, "shell", prefix+pystr.ShlexQuote(script))
	if err != nil {
		return "", err
	}
	return strings.ReplaceAll(Decode(out), "\r", ""), nil
}
