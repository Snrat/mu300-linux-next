package service

import (
	"errors"
	"regexp"
	"slices"
	"strings"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/sh"
)

// usb_config.py: before a confirmed task's backups and writes, a wired device leaves MTP (a stuck MTP has
// Windows reset the device); one setprop, then the same device must come back with the same boot.

var usbFunction = regexp.MustCompile(`^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$`)

func usbError(message string) error { return fault.New(fault.USBPreparation, "%s", message) }

func usbFunctions(value string) ([]string, error) {
	if strings.TrimSpace(value) == "" || len([]rune(value)) > 255 {
		return nil, usbError("Cannot read the current USB composition / 无法读取当前 USB 组合，请重新连接设备后重试")
	}
	parts := strings.Split(strings.TrimSpace(value), ",")
	for i := range parts {
		parts[i] = strings.TrimSpace(parts[i])
		if !usbFunction.MatchString(parts[i]) {
			return nil, usbError("Invalid USB composition; no change was made / USB 组合格式异常，未执行更改")
		}
	}
	return parts, nil
}

// withoutMTP is the composition without MTP (adb kept), or "" when there is no MTP to remove.
func withoutMTP(value string) (string, error) {
	current, err := usbFunctions(value)
	if err != nil {
		return "", err
	}
	hasMTP := false
	var target []string
	for _, part := range current {
		if strings.EqualFold(part, "mtp") {
			hasMTP = true
		} else {
			target = append(target, part)
		}
	}
	if !hasMTP {
		return "", nil
	}
	hasADB := false
	for _, part := range target {
		hasADB = hasADB || strings.EqualFold(part, "adb")
		if strings.EqualFold(part, "none") {
			return "", usbError("Invalid USB composition; no change was made / USB 组合格式异常，未执行更改")
		}
	}
	if !hasADB {
		target = append(target, "adb")
	}
	return strings.Join(target, ","), nil
}

// sameFunctions reports whether VALUE (sys.usb.state) names the functions of TARGET, in any order.
func sameFunctions(value, target string) bool {
	split := func(text string) []string {
		parts := strings.Split(strings.ToLower(text), ",")
		for i := range parts {
			parts[i] = strings.TrimSpace(parts[i])
		}
		slices.Sort(parts)
		return parts
	}
	return slices.Equal(split(value), split(target))
}

func transportError(err error) bool {
	switch fault.Of(err) {
	case fault.Command, fault.Connection, fault.IO, fault.Timeout, fault.CommandTimeout:
		return true
	}
	return false
}

// usbQuiet is how long a device that shows no sign of the switch must keep its connection after setprop.
const usbQuiet = 5 * time.Second

// prepareUSB is usb_config.prepare for the client's (wired) device. setprop only queues the switch, and the old
// connection answers until Android drops it: two good rounds count once the connection dropped or sys.usb.state
// has the new functions (contract D71). Some devices never show either, so after usbQuiet they count as well.
func prepareUSB(c *adb.Client, bootID string, notify func(string), boundary func() error) error {
	if c.Serial == "" || adb.WirelessSerial(c.Serial) {
		return nil
	}
	if c.Su == nil {
		return usbError("Verify root before preparing USB / 请先完成 root 检查再准备 USB 连接")
	}
	if err := boundary(); err != nil {
		return err
	}
	out, err := c.Shell("getprop sys.usb.config", false, adb.DefaultTimeout)
	if err != nil {
		return err
	}
	target, err := withoutMTP(strings.TrimSpace(out))
	if err != nil || target == "" {
		return err
	}
	if bootID == "" {
		return usbError("Cannot verify device identity before USB reconnection / 无法核实设备身份，未更改 USB 组合")
	}
	notify("usb_preparing")
	failed := func(err error) error {
		notify("usb_prepare_failed")
		return err
	}
	deadline := time.Now().Add(120 * time.Second)
	stable := 0
	if err := boundary(); err != nil {
		return failed(err)
	}
	_, err = c.Shell("setprop sys.usb.config "+sh.Quote(target), true, 10*time.Second)
	if err != nil && !transportError(err) {
		return failed(err)
	}
	switched, quiet := err != nil, time.Now().Add(usbQuiet)
	for time.Now().Before(deadline) {
		if err := boundary(); err != nil {
			return failed(err)
		}
		err := func() error {
			devices, err := c.Devices()
			if err != nil {
				return err
			}
			var selected *adb.Device
			for i := range devices {
				if devices[i].Serial == c.Serial {
					selected = &devices[i]
				}
			}
			if selected == nil || selected.State != "device" {
				switched, stable = true, 0
				return nil
			}
			budget := min(5*time.Second, max(100*time.Millisecond, time.Until(deadline)))
			state, err := c.Shell(`printf 'CONFIG=%s\nSTATE=%s\nBOOT=%s\n' "$(getprop sys.usb.config)" "$(getprop sys.usb.state)" "$(cat /proc/sys/kernel/random/boot_id)"`, false, budget)
			if err != nil {
				return err
			}
			fields := map[string]string{}
			for _, line := range sh.Lines(state) {
				if k, v, ok := strings.Cut(line, "="); ok {
					fields[k] = v
				}
			}
			if fields["BOOT"] != "" && fields["BOOT"] != bootID {
				return usbError("Device rebooted or changed during USB reconnection; inspect again / USB 重连期间设备已重启或发生变化，请重新检查")
			}
			if !switched && sameFunctions(fields["STATE"], target) {
				switched, stable = true, 0 // the rounds before had the old connection
			}
			if fields["BOOT"] == bootID {
				stable++
			} else {
				stable = 0
			}
			if stable >= 2 && (switched || !time.Now().Before(quiet)) {
				id, err := c.Shell("id -u", true, budget)
				if err != nil {
					return err
				}
				if strings.TrimSpace(id) != "0" {
					return usbError("Root is unavailable after USB reconnection / USB 重连后 root 不可用，请重新授权")
				}
				notify("usb_ready")
				return errDone
			}
			return nil
		}()
		switch {
		case err == errDone:
			return nil
		case err != nil && transportError(err):
			switched, stable = true, 0
		case err != nil:
			return failed(err)
		}
		time.Sleep(min(500*time.Millisecond, max(0, time.Until(deadline))))
	}
	return failed(usbError("USB reconnection timed out; reconnect the cable and allow USB/ADB access, then retry / USB 重连超时，请重新插线、允许 USB／ADB 授权后重试"))
}

var errDone = errors.New("done")
