//go:build windows

package questions

import (
	"errors"
	"os"
)

// checkOwner refuses reparse points (links are refused before); Windows ACLs are not checked (contract
// 2.3: the guide asks for the file in the user's own folder).
func checkOwner(info os.FileInfo) error {
	if info.Mode()&os.ModeIrregular != 0 {
		return errors.New("reparse point")
	}
	return nil
}
