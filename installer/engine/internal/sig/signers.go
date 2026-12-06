package sig

import _ "embed"

// Signers is the allowed-signers list of Fusion releases, built into the program: a copy of
// installer/backend/fusion-signers (TestSignersAreTheRepositorys keeps the two the same). A bundle
// cannot bring its own list.
//
//go:embed fusion-signers
var Signers string

// ExtensionSigners is the allowed-signers list extension packages and the extension catalog are checked
// against: Signers, and in a conformance build also the harness's extension key (conformance.go), which
// must not reach Signers itself: an update over SSH uploads that list to the device.
func ExtensionSigners() string { return Signers + extensionSigners }

var extensionSigners string
