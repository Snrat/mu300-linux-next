package adb

import (
	"strings"
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
)

// A reboot request counts as sent when adb ran out of time or the connection broke as a restart breaks
// it; an unauthorized device, a device that is not there for another reason, or an adb that does not run
// is a failure.
func TestRebootLost(t *testing.T) {
	for _, c := range []struct {
		err  error
		lost bool
	}{
		{fault.New(fault.CommandTimeout, "Command 'adb reboot' timed out after 15 seconds"), true},
		{fault.New(fault.EOF, "eof"), true},
		{fault.New(fault.Command, "ADB command failed / ADB 命令失败: error: closed"), true},
		{fault.New(fault.Command, "ADB command failed / ADB 命令失败: error: device offline"), true},
		{fault.New(fault.Command, "ADB command failed / ADB 命令失败: error: device 'X' not found"), true},
		{fault.New(fault.Command, "ADB command failed / ADB 命令失败: error: no devices/emulators found"), true},
		{fault.New(fault.Connection, "connection reset by peer"), true},
		{fault.New(fault.Command, "ADB command failed / ADB 命令失败: error: device unauthorized."), false},
		{fault.New(fault.Command, "ADB command failed (exit 1); check the device connection / ADB 命令失败（退出码 1），请检查设备连接"), false},
		{fault.New(fault.Connection, "ADB could not run / 无法运行 ADB: exec: \"adb\": executable file not found in $PATH"), false},
		{fault.New(fault.Invalid, "closed"), false},
	} {
		if got := RebootLost(c.err); got != c.lost {
			t.Errorf("%v: %v", c.err, got)
		}
	}
}

// A failed command's message is what it wrote, stderr then stdout, at most its last 4000 bytes.
func TestFailureText(t *testing.T) {
	if got := failureText([]byte("  warning\n"), []byte("BOOTCHAIN-REFUSED: slot\r\n")); got != "warning\nBOOTCHAIN-REFUSED: slot" {
		t.Errorf("both: %q", got)
	}
	if got := failureText(nil, []byte("only stdout\n")); got != "only stdout" {
		t.Errorf("stdout: %q", got)
	}
	if got := failureText(nil, nil); got != "" {
		t.Errorf("nothing: %q", got)
	}
	long := failureText([]byte(strings.Repeat("界", 2000)), []byte("END"))
	if len(long) > 4000 || !strings.HasSuffix(long, "\nEND") || !strings.HasPrefix(long, "界") {
		t.Errorf("long: %d bytes, %q…", len(long), long[:9])
	}
}
