package probe

import (
	"strings"
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/evidence"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gpt"
)

// An unallocated range's start: upstream's unfinished making of room before any filesystem magic, an old
// ext4 or F2FS, or nothing; only the first refuses a new installation or an expansion (G9c-2).
func TestSignature(t *testing.T) {
	head := func(edit func(b []byte)) []byte { b := make([]byte, 2048); edit(b); return b }
	cases := map[string][]byte{
		"upstream-prepared": head(func(b []byte) { copy(b, evidence.PreparedMarker+"0123456789abcdef\n"); b[1080], b[1081] = 0x53, 0xef }),
		"ext4":              head(func(b []byte) { b[1080], b[1081] = 0x53, 0xef }),
		"f2fs":              head(func(b []byte) { copy(b[1024:], []byte{0x10, 0x20, 0xf5, 0xf2}) }),
		"":                  head(func(b []byte) { copy(b, "MU300-PREPARED-V2 not upstream's") }),
	}
	for want, raw := range cases {
		if got := signature(raw); got != want {
			t.Errorf("%q: %q", want, got)
		}
	}
	space := &gpt.Space{GapSignatures: []gpt.Signature{{Offset: 52023296, Kind: "ext4"}}}
	if err := UnfinishedPreparation(space); err != nil {
		t.Errorf("an old ext4 refused: %v", err)
	}
	space.GapSignatures = append(space.GapSignatures, gpt.Signature{Offset: 52027392, Kind: "upstream-prepared"})
	if err := UnfinishedPreparation(space); err == nil || !strings.Contains(err.Error(), "52027392") {
		t.Errorf("upstream's preparation: %v", err)
	}
}
