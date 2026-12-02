//go:build windows

package adb

import (
	"os/exec"
	"syscall"
)

// hide keeps adb from opening a console window (CREATE_NO_WINDOW), as the backend does.
func hide(cmd *exec.Cmd) {
	cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true, CreationFlags: 0x08000000}
}
