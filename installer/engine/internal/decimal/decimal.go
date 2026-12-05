// Package decimal reads the whole numbers that device commands print (a size, a sector count, a clock).
package decimal

import (
	"strconv"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
)

// Int is the decimal integer TEXT holds: an optional sign and digits, with surrounding whitespace (such as
// a command's trailing newline) allowed. Anything else, also a number beyond int64, is an Invalid error
// that quotes the text.
func Int(text string) (int64, error) {
	s := strings.TrimSpace(text)
	n, err := strconv.ParseInt(s, 10, 64)
	if err != nil {
		return 0, fault.New(fault.Invalid, "Not a whole number / 不是整数: %q", s)
	}
	return n, nil
}
