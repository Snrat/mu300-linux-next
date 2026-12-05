//go:build !windows

package gui

// allowForeground needs nothing outside Windows.
func allowForeground() {}
