package sig

import _ "embed"

// Signers is the allowed-signers list of Fusion releases, built into the program: a copy of
// installer/backend/fusion-signers (TestSignersAreTheRepositorys keeps the two the same). A bundle
// cannot bring its own list.
//
//go:embed fusion-signers
var Signers string
