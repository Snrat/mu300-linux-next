// Package fault holds the engine's failures. Each one has a Kind, which callers branch on (a device that
// went away, a state that must be read back first, evidence that is refused) and which the protocol and
// the command line report as the failure's code. The message is the bilingual text for people; it never
// carries the kind.
package fault

import (
	"errors"
	"fmt"
	"os"
)

// Kind says what went wrong. Kinds are distinct values rather than strings, so that a comparison with a
// string can never compile.
type Kind int

const (
	// Invalid: the request, a package or the evidence is not acceptable. An error of no other kind is
	// Invalid.
	Invalid Kind = iota + 1
	// Failed: a step failed that has no kind of its own (a command of the desktop installer's ADB path).
	Failed
	// Recovery: an interrupted or inconsistent state that must be read back first.
	Recovery
	// Connection: the link to the device failed.
	Connection
	// Command: a complete device command returned nonzero.
	Command
	// CommandTimeout: a command did not finish within its limit.
	CommandTimeout
	// Timeout: waiting for a state ended without it.
	Timeout
	// IO: a file of the computer could not be read or written.
	IO
	// EOF: a connection ended in the middle of an answer.
	EOF
	// Missing: a required value is absent (MissingKey).
	Missing
	// WrongType: a value has the wrong type.
	WrongType
	// OutOfRange: an index past the end of a list.
	OutOfRange
	// Attribute: an object lacks a field it needs.
	Attribute
	// Encoding: text that is not valid UTF-8.
	Encoding
	// BadJSON: a request or a file that is not JSON.
	BadJSON
	// NotFound: a file or a record that does not exist.
	NotFound
	// Cancelled: the user asked the operation to stop; it stopped at a safe point.
	Cancelled
	// Pending: the operation continues after the device restarts.
	Pending
	// DecisionRequired: the user has a decision to make before the operation continues.
	DecisionRequired
	// FormatRequired: the plan formats data and needs the user's confirmation.
	FormatRequired
	// CapacityMismatch: a file system's size differs from its allocation.
	CapacityMismatch
	// BadMisc: misc holds no valid boot control record.
	BadMisc
	// BadData: a binary structure is too short.
	BadData
	// SSH: the SSH connection failed.
	SSH
	// Authentication: SSH authentication failed.
	Authentication
	// Permission: the device refused the account.
	Permission
	// Remote: the device's updater reported a failure.
	Remote
	// BadArchive: an archive cannot be read.
	BadArchive
	// USBPreparation: the device's USB functions could not be prepared.
	USBPreparation
	// PackageFile: a file of the package is missing or differs from its manifest.
	PackageFile
	// Extension kinds: an extension package that is malformed, damaged, unsuitable for the payload, in
	// conflict with another, or of an unknown origin; Extension for any other extension failure.
	ExtensionFormat
	ExtensionIntegrity
	ExtensionIncompatible
	ExtensionConflict
	ExtensionOrigin
	Extension
)

var codes = map[Kind]string{
	Invalid: "invalid", Failed: "failed", Recovery: "recovery_required", Connection: "connection",
	Command: "command_failed", CommandTimeout: "command_timeout", Timeout: "timeout", IO: "io", EOF: "eof",
	Missing: "missing", WrongType: "wrong_type", OutOfRange: "out_of_range", Attribute: "attribute",
	Encoding: "encoding", BadJSON: "bad_json", NotFound: "not_found", Cancelled: "cancelled", Pending: "pending",
	DecisionRequired: "decision_required", FormatRequired: "format_required", CapacityMismatch: "capacity_mismatch",
	BadMisc: "bad_misc", BadData: "bad_data", SSH: "ssh", Authentication: "authentication", Permission: "permission",
	Remote: "remote", BadArchive: "bad_archive", USBPreparation: "usb_preparation", PackageFile: "package_file",
	ExtensionFormat: "extension_format", ExtensionIntegrity: "extension_integrity",
	ExtensionIncompatible: "extension_incompatible", ExtensionConflict: "extension_conflict",
	ExtensionOrigin: "extension_origin", Extension: "extension",
}

// String is the kind's code, as the protocol and the command line report it.
func (k Kind) String() string {
	if code, ok := codes[k]; ok {
		return code
	}
	return fmt.Sprintf("kind(%d)", int(k))
}

// Error is a failure of a kind.
type Error struct {
	Kind    Kind
	Message string
}

func (e *Error) Error() string { return e.Message }

// New is a failure of KIND. With ARGS the message is FORMAT filled in (fmt.Sprintf); without them it is
// FORMAT as it stands, so a message that contains "%" can be passed unchanged.
func New(kind Kind, format string, args ...any) error {
	if len(args) == 0 {
		return &Error{Kind: kind, Message: format}
	}
	return &Error{Kind: kind, Message: fmt.Sprintf(format, args...)}
}

// MissingKey is the failure of a request or a record that lacks the value NAME; the message is the name in
// quotes.
func MissingKey(name string) error { return &Error{Kind: Missing, Message: "'" + name + "'"} }

// Of is the kind of ERR: its own, an extension package's, IO for a file system error, Invalid otherwise.
func Of(err error) Kind {
	var e *Error
	if errors.As(err, &e) {
		return e.Kind
	}
	var kinded interface{ FaultKind() Kind }
	if errors.As(err, &kinded) {
		return kinded.FaultKind()
	}
	var path *os.PathError
	if errors.As(err, &path) {
		return IO
	}
	return Invalid
}

// In reports whether ERR is of one of KINDS.
func In(err error, kinds ...Kind) bool {
	kind := Of(err)
	for _, k := range kinds {
		if k == kind {
			return true
		}
	}
	return false
}
