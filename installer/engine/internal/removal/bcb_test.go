package removal

import (
	"bytes"
	"strings"
	"testing"
)

// message is a 2048-byte Android boot message with COMMAND, RECOVERY and STAGE, the rest of it FILL.
func message(command, recovery, stage string, fill byte) []byte {
	raw := bytes.Repeat([]byte{fill}, 2048)
	put := func(at, size int, text string) {
		field := raw[at : at+size]
		for i := range field {
			field[i] = 0
		}
		copy(field, text)
	}
	if command != "" || fill != 0xff {
		put(0, 32, command)
	}
	if recovery != "" || fill != 0xff {
		put(64, 768, recovery)
	}
	if stage != "" || fill != 0xff {
		put(832, 32, stage)
	}
	return raw
}

func TestUninstallBCBKeepsAnEmptyMessage(t *testing.T) {
	for _, raw := range [][]byte{message("", "", "", 0), message("", "", "", 0xff),
		// a recovery field without a command is no request: recovery reads it only when it is started
		message("", "recovery\n--fastboot\n", "", 0)} {
		got, err := UninstallBCB(raw)
		if err != nil || !bytes.Equal(got, raw) {
			t.Fatalf("an empty command was changed or refused: %v", err)
		}
	}
}

func TestUninstallBCBClearsOnlyASupersededBootloaderCommand(t *testing.T) {
	for _, recovery := range []string{"", "recovery\n--fastboot\n"} {
		// the U30 Air with the upstream mu300-linux: fastbootd's argument stayed next to the one-shot command
		raw := message("bootonce-bootloader", recovery, "", 0)
		raw[100+len(recovery)] = 0x5a // bytes after the recovery text's NUL are kept too
		raw[1500] = 0x7e
		got, err := UninstallBCB(raw)
		if err != nil {
			t.Fatalf("recovery %q: %v", recovery, err)
		}
		if !bytes.Equal(got[:32], make([]byte, 32)) || !bytes.Equal(got[32:], raw[32:]) {
			t.Fatalf("recovery %q: more than the command field changed", recovery)
		}
		guard, update, err := BCBHandoff(raw, got)
		if err != nil {
			t.Fatal(err)
		}
		if !strings.Contains(update, "dd if=/dev/zero of=/dev/block/by-name/misc bs=1 count=32 conv=notrunc,fsync") ||
			!strings.HasPrefix(update, guard) {
			t.Fatalf("the handoff does not clear just the command: %s", update)
		}
	}
}

func TestUninstallBCBRefusesPendingWork(t *testing.T) {
	cases := map[string][]byte{
		"recovery":                 message("boot-recovery", "recovery\n--wipe_data\n", "", 0),
		"recovery for fastbootd":   message("boot-recovery", "recovery\n--fastboot\n", "", 0),
		"an update":                message("bootonce-bootloader", "recovery\n--update_package=/data/ota.zip\n", "", 0),
		"fastbootd and a wipe":     message("bootonce-bootloader", "recovery\n--fastboot\n--wipe_data\n", "", 0),
		"fastbootd, not the field": message("bootonce-bootloader", "recovery\n--fastboot", "", 0),
		"a stage":                  message("bootonce-bootloader", "", "2/3", 0),
		"fastbootd and a stage":    message("bootonce-bootloader", "recovery\n--fastboot\n", "1/2", 0),
		"an unknown command":       message("boot-fastboot", "", "", 0),
	}
	for name, raw := range cases {
		if _, err := UninstallBCB(raw); err == nil || !strings.Contains(err.Error(), "Another Android boot operation is pending") {
			t.Errorf("%s: not refused (%v)", name, err)
		}
		if _, _, err := BCBHandoff(raw, raw); err == nil {
			t.Errorf("%s: handed off", name)
		}
	}
	if _, err := UninstallBCB(make([]byte, 2047)); err == nil {
		t.Error("a short message was accepted")
	}
}

// expand's last check reads the command as UninstallBCB does: an erased field is no request
func TestBCBCommandReadsLikeUninstallBCB(t *testing.T) {
	for _, c := range []struct {
		raw  []byte
		want string
	}{
		{message("", "", "", 0xff), ""},
		{message("", "", "", 0), ""},
		{message("bootonce-bootloader", "recovery\n--fastboot\n", "", 0), "bootonce-bootloader"},
		{message("boot-recovery", "recovery\n--wipe_data\n", "", 0), "boot-recovery"},
	} {
		if got := BCBCommand(c.raw); got != c.want {
			t.Errorf("%q, want %q", got, c.want)
		}
		_, err := UninstallBCB(c.raw)
		if accepted := err == nil; accepted != (c.want == "" || c.want == "bootonce-bootloader") {
			t.Errorf("%q: UninstallBCB accepted %v", c.want, accepted)
		}
	}
	if BCBCommand(make([]byte, 31)) != "" {
		t.Error("a short message has a command")
	}
}
