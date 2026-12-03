//go:build conformance

package txn

import (
	"os"
	"strings"
)

// A conformance build (installer/conformance/run.py) ends the process at one point of the ledger when
// FUSION_CONFORMANCE_CRASH names it, EFFECT:POINT (EFFECT a name or its prefix; POINT before, begin, end or
// done), as installer/conformance/crash_backend.py does to the Python backend: the scenario then starts the
// engine again and resumes. Release builds never contain this file.
func init() {
	effect, point, ok := strings.Cut(os.Getenv("FUSION_CONFORMANCE_CRASH"), ":")
	if !ok || effect == "" {
		return
	}
	Crash = func(name, at string) {
		if at == point && strings.HasPrefix(name, effect) {
			os.Exit(137)
		}
	}
}
