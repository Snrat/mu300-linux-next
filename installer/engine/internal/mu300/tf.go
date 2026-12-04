package mu300

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"os"
	"regexp"
	"strconv"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/boot"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pystr"
)

// readText is Path.read_text: the file as text with universal newlines.
func readText(path string) (string, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return "", err
	}
	text := strings.ReplaceAll(string(data), "\r\n", "\n")
	return strings.ReplaceAll(text, "\r", "\n"), nil
}

func hexDigest(data []byte) string {
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:])
}

const (
	tfConfigureHook   = "    . \"$P/desktop-configure.sh\"\n    desktop_configure \"$R\"\n"
	tfConfigureNeedle = "    rm -rf \"$M/$os\" && mv \"$M/$os.new\" \"$M/$os\""
)

var componentsLine = regexp.MustCompile(`(?m)^(.*?)  boot-components\.bin$`)

// tfPayload is the payload checksum list the TF worker checks, for the private uploads: the generic
// boot payload's line names the card's boot image, and each replaced file gets its new checksum.
func tfPayload(payload string, replacements [][2]string) string {
	payload = componentsLine.ReplaceAllString(payload, "${1}  boot-linux.img")
	for _, r := range replacements {
		line := regexp.MustCompile(`(?m)^[a-f0-9]{64}(\s+\*?` + regexp.QuoteMeta(r[0]) + `)$`)
		payload = line.ReplaceAllString(payload, r[1]+"${1}")
	}
	return payload
}

// tfCard installs onto the TF card (install_system with --tf): the package's own TF worker formats the
// card, installs the rootfs and writes the boot; the uploads it checks are private copies (the desktop
// settings hooked into its installer, the desktop boot for the card and the checksums they change), the
// package's files stay as they are.
func (a *Android) tfCard(p *Package) error {
	out, err := a.Shell("if [ -b /dev/block/mmcblk1p1 ]; then echo /dev/block/mmcblk1p1; elif [ -b /dev/block/mmcblk1 ]; then echo /dev/block/mmcblk1; fi", true)
	if err != nil {
		return err
	}
	sd := pystr.Strip(out)
	if sd == "" {
		return fault.New(fault.Invalid, "No TF card found; choose an internal-storage method instead")
	}
	out, err = a.Shell("cat /sys/class/block/"+sd[strings.LastIndex(sd, "/")+1:]+"/size", true)
	if err != nil {
		return err
	}
	sectors, err := strconv.ParseInt(pystr.Strip(out), 10, 64)
	if err != nil {
		return fault.New(fault.Invalid, "invalid literal for int() with base 10: %s", pystr.Repr(pystr.Strip(out)))
	}
	if err := a.Host.ValidatePlan(sd, false, sectors*512, nil); err != nil {
		return err
	}
	// "This formats the selected TF partition; its existing data will be erased"
	if err := a.Host.Boundary(); err != nil {
		return err
	}
	if err := a.preparePayload(p, true, true); err != nil {
		return err
	}
	settings, err := a.settings(2048, "sd", p.kernel())
	if err != nil {
		return err
	}
	if _, err := a.Put([]byte(settings), "desktop-settings.env"); err != nil {
		return err
	}
	if _, err := a.Push(p.desktop("configure.sh"), "desktop-configure.sh"); err != nil {
		return err
	}
	original, err := readText(p.file("android-install.sh"))
	if err != nil {
		return err
	}
	if strings.Count(original, tfConfigureNeedle) != 1 {
		return fault.New(fault.Invalid, "Unsupported Android installer version")
	}
	private := strings.Replace(original, tfConfigureNeedle, tfConfigureHook+tfConfigureNeedle, 1)
	if _, err := a.Put([]byte(private), "android-install.sh"); err != nil {
		return err
	}
	live, err := a.Live()
	if err != nil {
		return err
	}
	image, err := a.desktopBoot(p, "sd", live)
	if err != nil {
		return err
	}
	if _, err := a.Put(image, "boot-linux.img"); err != nil {
		return err
	}
	if _, err := a.Put([]byte(hexDigest(image)+"\n"), "boot-linux.sha256"); err != nil {
		return err
	}
	bootchain, _, err := fileDigest(p.desktop("android-bootchain.sh"))
	if err != nil {
		return err
	}
	chain, _, err := fileDigest(p.desktop("bootchain.sh"))
	if err != nil {
		return err
	}
	payload, err := readText(p.file("payload.sha256"))
	if err != nil {
		return err
	}
	payload = tfPayload(payload, [][2]string{{"android-install.sh", hexDigest([]byte(private))},
		{"boot-linux.img", hexDigest(image)}, {"android-bootchain.sh", bootchain}, {"bootchain.sh", chain}})
	if _, err := a.Put([]byte(payload), "payload.sha256"); err != nil {
		return err
	}
	install := env([][2]string{{"SD_MODE", "1"}, {"SD_DEV", sd}, {"FORMAT", "1"}, {"SYNC_BOOTCHAIN", "1"}, {"OSES", "openwrt"},
		{"WIPE_LEGACY", "0"}, {"UPDATE", "0"}, {"BOOT_OS", "openwrt"}, {"DEFAULT_LINUX", "1"}, {"BOOT_ATTEMPTS", "5"},
		{"IMPORT_HOTSPOT", "1"}, {"KERNEL", p.kernel()}, {"PWHASH", ""}})
	if _, err := a.Put([]byte(install), "mu300-install.env"); err != nil {
		return err
	}
	// the original worker handles the release, formatting and readback; only its uploads are private.
	// A native package's worker leaves the boot to the computer, which writes the native containers.
	native := ""
	if a.Native {
		native = "export MU300_PLATFORM=u30pro MU300_TF_DEFER_BOOT=1\n"
	}
	if _, err := a.Run(fmt.Sprintf("%sexport MU300_TF_BOOTDEV=/dev/block/by-name/boot_%s\n\"$BB\" sh \"$P/tf-install-worker.sh\"", native, a.Linux),
		"root-tf-write"); err != nil {
		return err
	}
	if a.Native {
		bc, err := boot.DesktopBootControl(live, a.Slot)
		if err != nil {
			return err
		}
		if err := a.Flash(image, bc); err != nil {
			return err
		}
	}
	a.log("TF installation verified / TF 安装和写入校验已完成。")
	return nil
}
