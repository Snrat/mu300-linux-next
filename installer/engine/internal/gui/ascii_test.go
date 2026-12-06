package gui

import "testing"

// An input method's full-width forms become ASCII; other characters are dropped and reported (G5 issue 4).
func TestASCIIOnly(t *testing.T) {
	for _, c := range []struct {
		in, out string
		dropped bool
	}{
		{"root", "root", false},
		{"ｙｅｓ", "yes", false},
		{"ＥＲＡＳＥ", "ERASE", false},
		{"１９２．１６８．７７．１：５５５５", "192.168.77.1:5555", false},
		{"pass　word！", "pass word!", false},
		{"密码abc", "abc", true},
		{"tab\there", "tabhere", true},
		{"", "", false},
	} {
		got, dropped := ASCIIOnly(c.in)
		if got != c.out || dropped != c.dropped {
			t.Errorf("%q: %q %v, want %q %v", c.in, got, dropped, c.out, c.dropped)
		}
	}
}
