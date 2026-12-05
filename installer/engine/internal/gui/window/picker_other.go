//go:build !windows && cgo

package window

// pickerAvailable: outside Windows the paths are typed (a native picker would need cgo or a helper program).
const pickerAvailable = false

func pick(uintptr, pickKind, string, string) (string, bool) { return "", false }
