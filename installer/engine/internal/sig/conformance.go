//go:build conformance

package sig

import "os"

// A conformance build (installer/conformance/run.py builds the engine with -tags conformance) also trusts
// the harness's own test key, an allowed-signers line in FUSION_CONFORMANCE_SIGNERS, so that the scenarios
// of a signed bundle (update over SSH) run against both implementations. Release builds never contain this
// file; the harness's key is derived from a fixed seed and is never a release key.
// The scenarios of an extension bundle (G8) need the same key for the extension namespaces: it comes in
// FUSION_CONFORMANCE_EXTENSION_SIGNERS and is added to ExtensionSigners only.
func init() {
	if extra := os.Getenv("FUSION_CONFORMANCE_SIGNERS"); extra != "" {
		Signers += extra
	}
	extensionSigners = os.Getenv("FUSION_CONFORMANCE_EXTENSION_SIGNERS")
}
