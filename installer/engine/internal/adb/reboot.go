package adb

import (
	"strings"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
)

// RebootTimeout bounds the reboot request; a device that restarts often drops the connection before adb
// returns.
const RebootTimeout = 15 * time.Second

// Reboot asks the device to restart (adb reboot). A request the device may have taken is a success: adb
// ran out of time, or the connection broke as a restart breaks it (LOST is then true). Any other failure
// (an unauthorized device, adb that does not run) is returned, so a caller never waits for a restart that
// was not asked for.
func (c *Client) Reboot() (lost bool, err error) {
	if _, err = c.Call(RebootTimeout, true, "reboot"); err == nil {
		return false, nil
	}
	if RebootLost(err) {
		return true, nil
	}
	return false, err
}

// RebootLost reports whether ERR, from a reboot request, is the connection lost to the restart.
func RebootLost(err error) bool {
	switch fault.Of(err) {
	case fault.CommandTimeout, fault.EOF:
		return true
	case fault.Command, fault.Connection, fault.IO:
		if strings.HasPrefix(err.Error(), "ADB could not run") {
			return false // adb itself did not start: no request reached the device
		}
		text := strings.ToLower(err.Error())
		for _, word := range []string{"closed", "offline", "not found", "no devices", "reset", "eof", "disconnected"} {
			if strings.Contains(text, word) {
				return true
			}
		}
	}
	return false
}
