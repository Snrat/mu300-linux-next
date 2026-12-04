//go:build !linux

package fakedev

// syncDevice: the storage level, whose device scripts call sync, runs only on Linux.
func syncDevice(string) error { return nil }
