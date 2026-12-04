package service

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"strconv"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/boot"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pystr"
)

// BootInstalled is backend/boot_image.py's boot_installed_mu300 without a repair: the installed Linux boot
// in the other slot is recognized, the boot chain checked, and only misc's A/B record changed so that the
// next start tries that slot once. Android's own boot and the default selection stay as they are; the
// device is then restarted. (The repair a broken boot would need is refused while planning: a generic
// package rebuilds boot only through Reinstall.)
func BootInstalled(a *Android, p *Package) error {
	if a.Slot != "a" && a.Slot != "b" || a.Linux != map[string]string{"a": "b", "b": "a"}[a.Slot] {
		return fault.New(fault.Invalid, "Invalid Android/Linux slot selection")
	}
	target := "/dev/block/by-name/boot_" + a.Linux
	out, err := a.Shell("blockdev --getsize64 "+target, true)
	if err != nil {
		return err
	}
	size, err := strconv.ParseInt(pystr.Strip(out), 10, 64)
	if err != nil {
		return fault.New(fault.Invalid, "invalid literal for int() with base 10: %s", pystr.Repr(pystr.Strip(out)))
	}
	read := func(command string) ([]byte, error) { return a.Read(command, -1) }
	installed, err := boot.InspectLinux(read, size, "mu300", a.Linux, false)
	if err != nil {
		return err
	}
	if p.IsNative() {
		// inspect_native_package: the Linux slot's native route must be intact
		shell := func(command string) (string, error) { return a.Shell(command, true) }
		if _, err := boot.NativeInspectRoute(read, shell, a.Linux); err != nil {
			return err
		}
	}
	current, err := a.Read("dd if=/dev/block/by-name/boot_"+a.Slot+" bs=512 count=8 2>/dev/null", -1)
	if err != nil {
		return err
	}
	if len(current) != 4096 || !bytes.HasPrefix(current, []byte("ANDROID!")) {
		return fault.New(fault.Invalid, "Current Android boot header is incomplete / 当前 Android 启动镜像头不完整")
	}
	sum := sha256.Sum256(current)
	if hex.EncodeToString(sum[:]) == installed.HeaderSHA256 {
		return fault.New(fault.Invalid, "Opposite slot has the same Android boot header; no distinct Linux boot identified / 另一槽与当前 Android 启动镜像头相同，未识别到独立 Linux 镜像")
	}
	before, err := a.Live()
	if err != nil {
		return err
	}
	wanted, err := boot.TrialControl(before, a.Slot)
	if err != nil {
		return err
	}
	if _, err := a.Push(p.file("busybox"), "busybox"); err != nil {
		return err
	}
	if _, err := a.Push(p.desktop("android-bootchain.sh"), "android-bootchain.sh"); err != nil {
		return err
	}
	if _, err := a.Shell("chmod 755 "+a.BB, true); err != nil {
		return err
	}
	if _, err := a.Run(`"$BB" sh "$P/android-bootchain.sh" check`, ""); err != nil {
		return err
	}
	if _, err := a.Put(wanted, "misc-trial.bin"); err != nil {
		return err
	}
	expected, checksum := sha256.Sum256(before), sha256.Sum256(wanted)
	beforeSum, wantedSum := hex.EncodeToString(expected[:]), hex.EncodeToString(checksum[:])
	// misc is backed up first; a write that does not read back is undone before anything restarts
	body := `set -o pipefail
[ "$(getprop ro.boot.slot_suffix)" = "_` + a.Slot + `" ]
umask 077
mkdir -p /data/adb/openwrt-boot-control
backup=$(mktemp /data/adb/openwrt-boot-control/before.XXXXXX)
dd if=/dev/block/by-name/misc of="$backup" bs=1 skip=2048 count=32
[ "$(sha256sum "$backup" | cut -d ' ' -f1)" = ` + beforeSum + ` ]
[ "$(stat -c %s "$P/misc-trial.bin")" = 32 ]
[ "$(sha256sum "$P/misc-trial.bin" | cut -d ' ' -f1)" = ` + wantedSum + ` ]
sync
if dd if="$P/misc-trial.bin" of=/dev/block/by-name/misc bs=1 seek=2048 count=32 conv=notrunc,fsync &&
   [ "$(dd if=/dev/block/by-name/misc bs=1 skip=2048 count=32 | sha256sum | cut -d ' ' -f1)" = ` + wantedSum + ` ]; then
    echo 'MISC-TRIAL-VERIFIED'
else
    dd if="$backup" of=/dev/block/by-name/misc bs=1 seek=2048 count=32 conv=notrunc,fsync
    [ "$(dd if=/dev/block/by-name/misc bs=1 skip=2048 count=32 | sha256sum | cut -d ' ' -f1)" = ` + beforeSum + ` ] || echo 'MISC RESTORE FAILED; do not reboot'
    exit 1
fi
`
	if _, err := a.Host.Action("misc-trial", func() (any, error) { return a.Run(body, "") }); err != nil {
		return err
	}
	// the device restarts into OpenWrt once; the default boot settings are unchanged
	return a.reboot()
}
