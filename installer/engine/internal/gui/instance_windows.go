package gui

import "golang.org/x/sys/windows"

var procAllowSetForegroundWindow = windows.NewLazySystemDLL("user32.dll").NewProc("AllowSetForegroundWindow")

// allowForeground lets the running installer take the foreground: Windows gives that right to the process
// the user just started (this one), which passes it on before asking (ASFW_ANY).
func allowForeground() {
	if procAllowSetForegroundWindow.Find() == nil {
		const asfwAny = ^uintptr(0)
		procAllowSetForegroundWindow.Call(asfwAny)
	}
}
