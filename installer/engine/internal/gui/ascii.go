package gui

import "strings"

// ASCIIOnly is S as a field that takes only printable ASCII keeps it (passwords, addresses, sizes, typed
// confirmations, the hotspot key, the APN): full-width forms an input method types (ａ, １, －, the ideographic space)
// become their ASCII characters, anything else that is not printable ASCII is dropped. DROPPED reports that.
func ASCIIOnly(s string) (clean string, dropped bool) {
	var b strings.Builder
	for _, r := range s {
		switch {
		case r >= 0x20 && r <= 0x7e:
			b.WriteRune(r)
		case r >= 0xff01 && r <= 0xff5e: // full-width ASCII variants
			b.WriteRune(r - 0xfee0)
		case r == 0x3000: // ideographic space
			b.WriteByte(' ')
		default:
			dropped = true
		}
	}
	return b.String(), dropped
}
