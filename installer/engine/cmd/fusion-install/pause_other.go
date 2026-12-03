//go:build !windows

package main

// consoleOwnedAlone is the Windows double-click test; elsewhere a terminal outlives the program.
func consoleOwnedAlone() bool { return false }
