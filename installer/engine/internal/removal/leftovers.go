package removal

import (
	"regexp"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/sh"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// What earlier installers leave on Android, which a removal clears once Android is verified
// (INSTALLER-MIGRATION 2.4, 3.2, 4.1 and 7.4; G9c-1). Only these exact items, never by pattern beyond
// upstream's own uninstall (its files /data/local/tmp/mu300-*), and never a backup:
//   - Magisk modules: this project's install.sh switch and TF deploy, upstream's switch, OpenF50's switch.
//     Each gets Magisk's remove marker; Magisk deletes it at its next boot (user decision 2026-12-05).
//   - Installer files: upstream's and OpenF50's install configurations (one with a password), the files
//     upstream's installers leave in /data/local/tmp (as upstream's own uninstall removes them), and an
//     offline shrink's leftovers in /data/mu300linux.
//   - The empty mount point /data/local/tmp/mu300root, unless something is mounted on it.
//
// Kept: boot-chain backups (/data/adb/mu300-bootchain, /data/adb/openf50-bootchain,
// /data/local/tmp/mu300-bootchain-backup and the desktop installer's /data/local/tmp/mu300-desktop-*
// folders), the user's own files in /sdcard, upstream's web installer folder, and a userdata image.
var (
	leftoverModules = []string{"mu300_linux_switch", "mu300_linux_tf_deploy", "openf50_linux_switch"}
	leftoverFiles   = []string{"/data/adb/mu300-install.conf", "/data/adb/mu300-linux-password.txt",
		"/data/adb/openf50-install.conf", "/data/local/tmp/android-install.sh",
		"/data/local/tmp/android-mount-mu300root.sh", "/data/mu300linux/part-install.conf",
		"/data/mu300linux/part-install.img.gz", "/data/mu300linux/device-files.tar"}
	leftoverMountPoint = "/data/local/tmp/mu300root"
	upstreamTemporary  = regexp.MustCompile(`^/data/local/tmp/mu300-[A-Za-z0-9._-]+$`)
)

// LeftoverScript lists, one per line as "KIND PATH", the leftovers that are there: a module directory
// without Magisk's remove marker yet, a regular file (never a symlink), the empty unmounted mount point.
func LeftoverScript() string {
	var b strings.Builder
	b.WriteString("for m in " + strings.Join(leftoverModules, " ") + "; do d=/data/adb/modules/$m; " +
		"[ -d \"$d\" ] && [ ! -L \"$d\" ] && [ ! -e \"$d/remove\" ] && echo \"module $m\"; done; ")
	b.WriteString("for f in " + strings.Join(leftoverFiles, " ") + " /data/local/tmp/mu300-*; do " +
		"[ -f \"$f\" ] && [ ! -L \"$f\" ] && echo \"file $f\"; done; ")
	b.WriteString("d=" + leftoverMountPoint + "; [ -d \"$d\" ] && [ ! -L \"$d\" ] && [ -z \"$(ls -A \"$d\")\" ] && " +
		"! grep -q \" $d \" /proc/mounts && echo \"dir $d\"; true")
	return b.String()
}

// ParseLeftovers reads LeftoverScript's output: only the exact items it may print.
func ParseLeftovers(out string) ([]txn.Leftover, error) {
	var found []txn.Leftover
	for _, line := range sh.Lines(out) {
		kind, path, ok := strings.Cut(line, " ")
		valid := false
		switch kind {
		case "module":
			for _, m := range leftoverModules {
				valid = valid || path == m
			}
		case "file":
			for _, f := range leftoverFiles {
				valid = valid || path == f
			}
			valid = valid || upstreamTemporary.MatchString(path)
		case "dir":
			valid = path == leftoverMountPoint
		}
		if !ok || !valid {
			return nil, fault.New(fault.Invalid, "Unexpected leftover listing / 无法识别的残留清单: %q", line)
		}
		found = append(found, txn.Leftover{Kind: kind, Path: path})
	}
	return found, nil
}

// FindLeftovers is what earlier installers left on the device (read only).
func FindLeftovers(c *adb.Client) ([]txn.Leftover, error) {
	out, err := c.Shell(LeftoverScript(), true, adb.DefaultTimeout)
	if err != nil {
		return nil, err
	}
	return ParseLeftovers(out)
}

// CleanupScript clears LEFTOVERS again checked one by one (a missing item is already cleared): a module
// gets Magisk's remove marker, a regular file is removed, the mount point only while empty and unmounted.
func CleanupScript(leftovers []txn.Leftover) string {
	var parts []string
	installerFolder := false
	for _, l := range leftovers {
		switch l.Kind {
		case "module":
			d := sh.Quote("/data/adb/modules/" + l.Path)
			parts = append(parts, "{ [ ! -d "+d+" ] || [ -L "+d+" ] || touch "+d+"/remove; }")
		case "file":
			f := sh.Quote(l.Path)
			parts = append(parts, "{ [ ! -f "+f+" ] || [ -L "+f+" ] || rm -f "+f+"; }")
			installerFolder = installerFolder || strings.HasPrefix(l.Path, "/data/mu300linux/")
		case "dir":
			d := sh.Quote(l.Path)
			parts = append(parts, "{ grep -q \" "+l.Path+" \" /proc/mounts || rmdir "+d+" 2>/dev/null || true; }")
		}
	}
	if installerFolder {
		// this project's installer folder, once nothing is left in it (a userdata image goes with its own route)
		parts = append(parts, "{ rmdir /data/mu300linux 2>/dev/null || true; }")
	}
	return "set -e; " + strings.Join(parts, "; ")
}

// CheckLeftovers refuses a saved list that holds anything LeftoverScript could not have printed.
func CheckLeftovers(leftovers []txn.Leftover) error {
	var lines []string
	for _, l := range leftovers {
		lines = append(lines, l.Kind+" "+l.Path)
	}
	_, err := ParseLeftovers(strings.Join(lines, "\n"))
	return err
}
