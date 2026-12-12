package removal

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"strings"
	"unicode/utf8"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
)

// cString is a BCB text field: empty when erased (all 0xff), else the bytes before its NUL.
func cString(field []byte) []byte {
	if bytes.Equal(field, bytes.Repeat([]byte{0xff}, len(field))) {
		return nil
	}
	if at := bytes.IndexByte(field, 0); at >= 0 {
		return field[:at]
	}
	return field
}

// backslashReplace is bytes.decode('ascii', 'backslashreplace').
func backslashReplace(b []byte) string {
	var s strings.Builder
	for _, c := range b {
		if c < 0x80 {
			s.WriteByte(c)
		} else {
			s.WriteString(`\x` + hex.EncodeToString([]byte{c}))
		}
	}
	_ = utf8.RuneError
	return s.String()
}

// fastbootArguments is the recovery field Android's `reboot fastboot` writes, with the command boot-recovery, to
// start fastbootd (fastboot in recovery). Recovery reads the field whenever it starts without arguments, and
// fastbootd clears the whole message once it starts: next to bootonce-bootloader it is a fastbootd request that
// was never used, whose command was later replaced (how is not known). A U30 Air with the upstream mu300-linux
// installed had exactly this, booted Android normally with it, and its uninstall stopped at "another Android boot
// operation is pending". It asks for an interactive mode, not an update or a wipe.
const fastbootArguments = "recovery\n--fastboot\n"

// UninstallBCB is uninstall.uninstall_bcb: the 2048-byte Android boot message RAW kept as it is, except
// a superseded one-shot bootloader command (the user confirmed an uninstall boot, not the bootloader), alone
// or next to an unused fastbootd request in the recovery field. That field stays as found: recovery started
// without arguments opens fastbootd, as it did before. Any other pending command (recovery, an OTA), a
// recovery field asking for anything else, or a stage refuses the removal.
func UninstallBCB(raw []byte) ([]byte, error) {
	if len(raw) != 2048 {
		return nil, fault.New(fault.Recovery, "Incomplete Android boot message / Android 启动消息读取不完整")
	}
	command := cString(raw[:32])
	if len(command) == 0 {
		return raw, nil
	}
	recovery := cString(raw[64:832])
	if string(command) == "bootonce-bootloader" && (len(recovery) == 0 || string(recovery) == fastbootArguments) &&
		len(cString(raw[832:864])) == 0 {
		return append(make([]byte, 32), raw[32:]...), nil
	}
	return nil, fault.New(fault.Recovery, "Another Android boot operation is pending / Android 另有待执行的启动操作: %s", backslashReplace(command))
}

// BCBCommand is the boot message's command, "" when its field is empty or erased (all 0xff), as UninstallBCB
// reads it.
func BCBCommand(raw []byte) string {
	if len(raw) < 32 {
		return ""
	}
	return string(cString(raw[:32]))
}

func hexSum(data []byte) string { s := sha256.Sum256(data); return hex.EncodeToString(s[:]) }

// BCBHandoff is uninstall.bcb_handoff: the shell guard that accepts misc's boot message only as BEFORE
// or AFTER, and the update that at most clears its 32-byte command field and reads the result back.
func BCBHandoff(before, after []byte) (guard, update string, err error) {
	normalized, err := UninstallBCB(before)
	if len(before) != 2048 || err != nil || !bytes.Equal(after, normalized) {
		return "", "", fault.New(fault.Recovery, "Invalid boot message handoff / 启动消息交接内容无效")
	}
	old, next := hexSum(before), hexSum(after)
	read := `dd if=/dev/block/by-name/misc bs=2048 count=1 2>/dev/null | sha256sum | cut -d" " -f1`
	guard = "bcb_hash=$(" + read + "); [ \"$bcb_hash\" = " + old + " ] || [ \"$bcb_hash\" = " + next + " ]; "
	update = guard
	if !bytes.Equal(before, after) {
		update += "if [ \"$bcb_hash\" != " + next + " ]; then " +
			"dd if=/dev/zero of=/dev/block/by-name/misc bs=1 count=32 conv=notrunc,fsync; fi; "
	}
	update += "[ \"$(" + read + ")\" = " + next + " ]; "
	return guard, update, nil
}
