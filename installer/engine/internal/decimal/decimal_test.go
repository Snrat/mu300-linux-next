package decimal

import (
	"strings"
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
)

// A command's number is read with its surrounding whitespace; anything that is not plainly a decimal
// integer is refused, with the text quoted.
func TestInt(t *testing.T) {
	for text, want := range map[string]int64{"512\n": 512, "  -7 ": -7, "+3": 3, "0": 0, "9223372036854775807": 1<<63 - 1} {
		if got, err := Int(text); err != nil || got != want {
			t.Errorf("%q: %d %v", text, got, err)
		}
	}
	for _, text := range []string{"", " \n", "1_000", "0x10", "1.5", "12a", "9223372036854775808", "- 1", "１２"} {
		_, err := Int(text)
		if fault.Of(err) != fault.Invalid || !strings.Contains(err.Error(), "Not a whole number") {
			t.Errorf("%q: %v", text, err)
		}
	}
	if _, err := Int("x\ty\n"); err == nil || !strings.Contains(err.Error(), `"x\ty"`) {
		t.Errorf("quoted: %v", err)
	}
}
