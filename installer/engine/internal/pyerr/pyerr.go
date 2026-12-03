// Package pyerr gives the engine's errors the class names of the Python backend's exceptions. Protocol 1
// reports a failed request as "<class>: <message>" (installer/PROTOCOL.md); the Go engine reports the
// same class for the same failure, so that a frontend and the conformance baselines see no difference.
package pyerr

import (
	"errors"
	"fmt"
	"os"
)

// Error is a failure with the Python class name it corresponds to.
type Error struct {
	Kind    string
	Message string
}

func (e *Error) Error() string { return e.Message }

func build(kind, format string, args []any) error {
	if len(args) == 0 {
		return &Error{Kind: kind, Message: format}
	}
	return &Error{Kind: kind, Message: fmt.Sprintf(format, args...)}
}

// Value is ValueError: the request or the evidence is not acceptable.
func Value(format string, args ...any) error { return build("ValueError", format, args) }

// Runtime is RuntimeError.
func Runtime(format string, args ...any) error { return build("RuntimeError", format, args) }

// Recovery is RecoveryRequired: an interrupted or inconsistent state that must be read back first.
func Recovery(format string, args ...any) error { return build("RecoveryRequired", format, args) }

// Connection is ConnectionError.
func Connection(format string, args ...any) error { return build("ConnectionError", format, args) }

// AdbCommand is the backend's AdbCommandError: a complete adb command returned nonzero.
func AdbCommand(format string, args ...any) error { return build("AdbCommandError", format, args) }

// Timeout is subprocess.TimeoutExpired.
func Timeout(format string, args ...any) error { return build("TimeoutExpired", format, args) }

// Key is KeyError for a missing parameter NAME; Python prints the key in quotes.
func Key(name string) error { return &Error{Kind: "KeyError", Message: "'" + name + "'"} }

// Kind is the Python class name of ERR. Errors of the ported modules (bundle, sig, profile) are
// ValueErrors in Python; file system errors are OSErrors.
func Kind(err error) string {
	var e *Error
	if errors.As(err, &e) {
		return e.Kind
	}
	// an error of a ported module that has its own Python class (extension.Error)
	var named interface{ PythonKind() string }
	if errors.As(err, &named) {
		return named.PythonKind()
	}
	var path *os.PathError
	if errors.As(err, &path) {
		return "OSError"
	}
	return "ValueError"
}

// Format is the protocol's text for ERR: "<class>: <message>".
func Format(err error) string { return Kind(err) + ": " + err.Error() }

// New is an error of any other Python class KIND.
func New(kind, message string) error { return &Error{Kind: kind, Message: message} }
