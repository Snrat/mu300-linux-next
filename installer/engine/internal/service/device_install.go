package service

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/boot"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/decimal"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pkg"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/profile"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/sh"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

const (
	vendorScript = "mu300-vendor-from-device.sh"
	switchDir    = "/data/adb/mu300"
)

var sha256Hex = regexp.MustCompile(`^[a-f0-9]{64}$`)

// Package is a verified generic MU300 package: its root and desktop/manifest.json.
type Package struct {
	Root     string
	Manifest map[string]any
}

// OpenPackage reads the package's manifest. The Go engine installs generic (format 3) packages only; a
// U30 Pro / F50 Pro package (platform u30pro) writes native boot containers (native.go).
func OpenPackage(root string) (*Package, error) {
	manifest, err := pkg.Manifest(root)
	if err != nil {
		return nil, err
	}
	if fmt.Sprint(manifest["format"]) != "3" {
		return nil, fault.New(fault.Invalid, "The Go engine installs generic MU300 packages (manifest format 3) only / Go 引擎只安装通用 MU300 安装包")
	}
	return &Package{Root: root, Manifest: manifest}, nil
}

// PayloadFile is payload_file: NAME of the payload through the manifest's magisk_layout.
func (p *Package) PayloadFile(name string) string { return p.file(name) }

// Desktop is the package's desktop/NAME.
func (p *Package) Desktop(name string) string { return p.desktop(name) }

// bindPackage selects the package's boot writer for this device.
func (a *Android) bindPackage(p *Package) { a.Native = p.IsNative() }

// preflightNative is preflight_native: the native writer's dry run with the device-bound canonical boot,
// which backs up all eight boot containers into the operation's backup and checks that the planned ones fit.
func (a *Android) preflightNative() error {
	return a.NativeFlash(filepath.Join(a.Directory(), "backup"), a.GenericBase, nil, NativeOptions{DryRun: true})
}

// file is payload_file: NAME through the manifest's magisk_layout.
func (p *Package) file(name string) string {
	if layout, ok := p.Manifest["magisk_layout"].(map[string]any); ok {
		if mapped, ok := layout[name].(string); ok {
			name = mapped
		}
	}
	return filepath.Join(p.Root, filepath.FromSlash(name))
}

func (p *Package) desktop(name string) string {
	return filepath.Join(p.Root, "desktop", filepath.FromSlash(name))
}

func (p *Package) kernel() string {
	if k, ok := p.Manifest["kernel"].(string); ok {
		return k
	}
	return fmt.Sprint(p.Manifest["kernel"])
}

func isFile(path string) bool {
	info, err := os.Stat(path)
	return err == nil && info.Mode().IsRegular()
}

func (a *Android) log(format string, args ...any) { a.Log(fmt.Sprintf(format, args...)) }

// storage is the device's storage inventory (the package's library, root shell).
func (a *Android) storage(p *Package) (storage.Inventory, error) {
	source, err := os.ReadFile(p.desktop("storage-lib.sh"))
	if err != nil {
		return storage.Inventory{}, err
	}
	library, err := storage.Library(string(source))
	if err != nil {
		return storage.Inventory{}, err
	}
	text, err := a.Shell(storage.InventoryScript(library), true)
	if err != nil {
		return storage.Inventory{}, err
	}
	return storage.ParseInventory(text)
}

// prepareDevicePayload is device_payload.prepare: the generic boot bound to this device. The stock boot
// of the Android slot is the template; the device's own vendor script stages its modem and WCN runtime,
// whose Android part becomes a ramdisk segment of the generic boot. Returns the live boot control.
func (a *Android) prepareDevicePayload(p *Package) ([]byte, error) {
	names := []string{"ro.product.model", "ro.product.device", "ro.board.platform"}
	out, err := a.Shell("getprop ro.product.model; getprop ro.product.device; getprop ro.board.platform", false)
	if err != nil {
		return nil, err
	}
	props := map[string]string{}
	for i, line := range sh.Lines(out) {
		if i < len(names) {
			props[names[i]] = line
		}
	}
	product, err := profile.Product(props[names[0]], props[names[1]], props[names[2]])
	if err != nil {
		return nil, fault.New(fault.Invalid, "%s", err.Error())
	}
	expected := "mu300"
	if v, ok := p.Manifest["product"]; ok {
		expected = fmt.Sprint(v)
	}
	if product != expected {
		return nil, fault.New(fault.Invalid, "Selected Android changed or does not match the generic package")
	}
	if a.Slot != "a" && a.Slot != "b" {
		return nil, fault.New(fault.Invalid, "Invalid Android slot")
	}
	part := "/dev/block/by-name/boot_" + a.Slot
	size, err := a.Shell("blockdev --getsize64 "+part, true)
	if err != nil {
		return nil, err
	}
	if strings.TrimSpace(size) != strconv.Itoa(64<<20) {
		return nil, fault.New(fault.Invalid, "Unsupported size of target stock boot")
	}
	template, err := a.Read("cat "+part, 64<<20)
	if err != nil {
		return nil, err
	}
	if len(template) != 64<<20 || string(template[44:55]) == "loglevel=5\x00" {
		return nil, fault.New(fault.Invalid, "Active Android slot has no verified stock boot template")
	}
	build, err := a.Shell("getprop ro.build.fingerprint", false)
	if err != nil {
		return nil, err
	}
	sum := sha256.Sum256(template)
	identity := &txn.VendorIdentity{StockSHA256: hex.EncodeToString(sum[:]), Build: strings.TrimSpace(build), Profile: product}
	if identity.Build == "" {
		return nil, fault.New(fault.Invalid, "Missing Android build fingerprint")
	}
	member, err := pkg.BootMember(p.Manifest)
	if err != nil {
		return nil, err
	}
	payload, err := os.ReadFile(filepath.Join(p.Root, filepath.FromSlash(member)))
	if err != nil {
		return nil, err
	}
	bound, err := boot.GenericImage(template, payload, nil)
	if err != nil {
		return nil, err
	}
	// verify the slot control and both endpoints before staging any file system
	live, err := a.Live()
	if err != nil {
		return nil, err
	}
	if _, err := boot.BootloaderControl(append(make([]byte, 2048), live...)); err != nil {
		return nil, err
	}
	// U30 Pro / F50 Pro stage only their hardware inputs (modem XMLs and partition map, WCN firmware): their
	// native CP loader needs no Android runtime in the boot
	platform := "mu300"
	if product == "u30pro" || product == "f50pro" {
		platform = "u30pro"
		if _, err := a.Push(p.file("u30pro-map.tsv"), "u30pro-map.tsv"); err != nil {
			return nil, err
		}
	}
	if _, err := a.Push(p.file(vendorScript), vendorScript); err != nil {
		return nil, err
	}
	stage := sh.Quote(a.P)
	// The 0700 stage directories are the private boundary. The tree inside is merged into the rootfs as
	// it is, so it is built with the umask of a direct installation.
	prepared := "set -eu; umask 077; stage=" + stage + "; " +
		`mkdir "$stage/vendor" "$stage/vendor-tmp"; chmod 700 "$stage/vendor" "$stage/vendor-tmp"; ` +
		`(umask 022; MU300_PLATFORM=` + platform + ` MU300_VENDOR_PRECHECK=1 TMPDIR="$stage/vendor-tmp" ` +
		`MU300_PAYLOAD_DIR="$stage" sh "$stage/` + vendorScript + `" "$stage/vendor" openwrt); ` +
		`rmdir "$stage/vendor-tmp"; ` +
		`(cd "$stage/vendor" && find . -type f -exec sha256sum {} +) > "$stage/vendor.sha256"; ` +
		`test -s "$stage/vendor.sha256"; `
	if platform == "mu300" {
		prepared += `tar -cf "$stage/vendor.tar" -C "$stage/vendor" .; `
	}
	prepared += `sha256sum "$stage/vendor.sha256"`
	out, err = a.Shell(prepared, true)
	if err != nil {
		return nil, err
	}
	checksum := ""
	if lines := sh.Lines(out); len(lines) > 0 {
		if checksum, err = firstField(lines[len(lines)-1]); err != nil {
			return nil, err
		}
	}
	if !sha256Hex.MatchString(checksum) {
		return nil, fault.New(fault.Invalid, "Target vendor preflight did not produce a checksum")
	}
	if platform == "u30pro" {
		for _, name := range []string{"modem_cp_info.xml", "modem_sp_info.xml", "modem_ch_info.xml"} {
			source := stage + "/vendor/opt/mu300/vendor/u30pro/modem/" + name
			out, err := a.Shell("stat -c %s "+source, true)
			if err != nil {
				return nil, err
			}
			size, err := decimal.Int(out)
			if err != nil {
				return nil, err
			}
			if size <= 0 || size > 1<<20 {
				return nil, fault.New(fault.Invalid, "%s", "Target modem XML is missing or oversized: "+name)
			}
			content, err := a.Read("cat "+source, size)
			if err != nil {
				return nil, err
			}
			if int64(len(content)) != size {
				return nil, fault.New(fault.Invalid, "%s", "Incomplete target modem XML: "+name)
			}
			if !wellFormedXML(content) {
				return nil, fault.New(fault.Invalid, "%s", "Invalid target modem XML: "+name)
			}
		}
		a.VendorChecksum, a.GenericBase, a.VendorIdentity = checksum, bound, identity
		return live, nil
	}
	source := a.P + "/vendor.tar"
	out, err = a.Shell("stat -c %s "+source, true)
	if err != nil {
		return nil, err
	}
	tarSize, err := decimal.Int(out)
	if err != nil {
		return nil, err
	}
	if tarSize <= 0 || tarSize >= 192<<20 {
		return nil, fault.New(fault.Invalid, "Target vendor archive is missing or oversized")
	}
	data, err := a.Read("cat "+source, tarSize)
	if err != nil {
		return nil, err
	}
	directories, entries, err := CheckedArchive(data)
	if err != nil {
		return nil, err
	}
	extra, err := boot.LZ4Legacy(boot.CPIOArchive(directories, entries))
	if err != nil {
		return nil, err
	}
	if bound, err = boot.GenericImage(template, payload, extra); err != nil {
		return nil, err
	}
	if _, err := a.Shell("rm -f "+source, true); err != nil {
		return nil, err
	}
	a.VendorChecksum, a.GenericBase, a.VendorIdentity = checksum, bound, identity
	return live, nil
}

func sameIdentity(a, b *txn.VendorIdentity) bool {
	return a == nil && b == nil || a != nil && b != nil && *a == *b
}

// prepareGeneric is the installer's prepare_generic: the device payload, the identity checked against
// the one approved before, the Linux boot partition's size and a trial build of the desktop boot.
func (a *Android) prepareGeneric(p *Package, saved *txn.VendorIdentity) error {
	live, err := a.prepareDevicePayload(p)
	if err != nil {
		return err
	}
	if saved != nil || a.resuming {
		// a resumed installation: the device the preparation saw
		if !sameIdentity(saved, a.VendorIdentity) {
			return fault.New(fault.Invalid, "Android build or stock boot changed since the preparation step")
		}
	}
	r := a.ctx.Record
	approved := r.GenericDevice
	if approved != nil && !sameIdentity(approved, a.VendorIdentity) {
		return fault.New(fault.Invalid, "Android build or stock boot changed since the preparation step")
	}
	size, err := a.Shell("blockdev --getsize64 /dev/block/by-name/boot_"+a.Linux, true)
	if err != nil {
		return err
	}
	if strings.TrimSpace(size) != strconv.Itoa(len(a.GenericBase)) {
		return fault.New(fault.Invalid, "Linux boot partition size differs from the verified stock template")
	}
	if _, err := a.desktopBoot(p, "part", live); err != nil {
		return err
	}
	if approved == nil {
		r.GenericDevice = a.VendorIdentity
		return a.ctx.Store.Save(r)
	}
	return nil
}

func (a *Android) desktopBoot(p *Package, mode string, live []byte) ([]byte, error) {
	return boot.DesktopBuild(a.GenericBase, p.desktop("files/boot"), mode, live, a.Slot, "", "")
}

// preparePayload uploads what the device scripts need (Android.prepare_payload; TF adds the Magisk
// installer and its worker, an internal target the image and write scripts and the repair tools) and
// runs the boot-chain check.
func (a *Android) preparePayload(p *Package, tf, withRootfs bool) error {
	names := []string{"storage-lib.sh", "busybox", "android-bootchain.sh", "bootchain.sh", "switch.sh", vendorScript,
		"rootfs-critical.sha256", "rootfs.requirements"}
	if isFile(p.file("u30pro-map.tsv")) {
		names = append(names, "u30pro-map.tsv")
	}
	if tf {
		names = append(names, "android-install.sh", "tf-install-worker.sh", "tf-storage.sh", "tf-stage.sh", "payload.sha256")
	}
	for _, n := range names {
		source := p.file(n)
		if n == "storage-lib.sh" || n == "android-bootchain.sh" || n == "bootchain.sh" {
			source = p.desktop(n)
		}
		if _, err := a.Push(source, n); err != nil {
			return err
		}
	}
	if withRootfs {
		// a generic package ships its shared rootfs as it is
		if _, err := a.Push(p.file("mu300-openwrt.tar.gz"), "mu300-openwrt.tar.gz"); err != nil {
			return err
		}
		if err := a.pushExtensions(); err != nil {
			return err
		}
	}
	if _, err := a.Shell("chmod 755 "+a.BB+" "+a.P+"/*.sh", true); err != nil {
		return err
	}
	if !tf {
		for _, n := range []string{"android-image.sh", "android-write-part.sh", "android-write-free.sh", "android-loop.sh"} {
			if _, err := a.Push(p.desktop(n), n); err != nil {
				return err
			}
		}
		if _, err := a.Push(p.desktop("files/boot/ext4-geometry.sh"), "ext4-geometry.sh"); err != nil {
			return err
		}
		repair := p.desktop("files/boot/repair")
		files, err := rglobFiles(repair)
		if err != nil {
			return err
		}
		for _, name := range files {
			if _, err := a.Push(filepath.Join(repair, filepath.FromSlash(name)), "desktop/files/boot/repair/"+name); err != nil {
				return err
			}
		}
		if _, err := a.Shell("chmod -R u+rx "+a.P+"/desktop/files/boot/repair", true); err != nil {
			return err
		}
	}
	_, err := a.Run(`"$BB" sh "$P/android-bootchain.sh" check`, "")
	return err
}

// directWrite builds the image on the device, writes it to the existing partition and selects it
// (direct_write): the root write and the boot selection are ledger effects.
func (a *Android) directWrite(p *Package, inventory storage.Inventory, sectors int64, prep *txn.Preparation) error {
	node := inventory.String("ROOT")
	if !a.EffectDone("root-part-write") {
		settings, err := a.settings(2048, "part", p.kernel())
		if err != nil {
			return err
		}
		if _, err := a.Put([]byte(settings), "desktop-settings.env"); err != nil {
			return err
		}
		if _, err := a.Run(`"$BB" sh "$P/android-image.sh"`, ""); err != nil {
			return err
		}
		out, err := a.Shell("sha256sum "+a.T+"/openwrt.ext4.new", true)
		if err != nil {
			return err
		}
		checksum, err := firstField(out)
		if err != nil {
			return err
		}
		if _, err := a.Run(`"$BB" sh "$P/android-write-part.sh" /dev/block/`+node+" "+inventory.String("CID")+" "+
			strconv.FormatInt(sectors, 10)+" "+checksum, "root-part-write"); err != nil {
			return err
		}
	}
	live, err := a.Live()
	if err != nil {
		return err
	}
	image, err := a.desktopBoot(p, "part", live)
	if err != nil {
		return err
	}
	bc, err := boot.DesktopBootControl(live, a.Slot)
	if err != nil {
		return err
	}
	if err := a.Flash(image, bc); err != nil {
		return err
	}
	if prep != nil {
		prep.State = "installed"
		if err := a.savePreparation(prep); err != nil {
			return err
		}
	}
	a.log("Independent partition installed and verified: %.2f GiB / 独立分区已安装、扩容并校验。", float64(sectors)/2097152)
	return nil
}

// InstallLinuxSwitch leaves the root command /data/adb/mu300/mu300-linux (with bootchain.sh and busybox)
// on Android, so the user can switch back with `su -c /data/adb/mu300/mu300-linux`. Optional: a failure
// is logged, never returned (the installation is already verified); only a cancellation stops.
func (a *Android) InstallLinuxSwitch(p *Package) error {
	err := func() error {
		sources := [][2]string{{"mu300-linux", p.file("switch.sh")}, {"bootchain.sh", p.desktop("bootchain.sh")},
			{"busybox", p.file("busybox")}}
		for _, s := range sources {
			if _, err := a.Push(s[1], "switch-command/"+s[0]); err != nil {
				return err
			}
		}
		out, err := a.Shell(fmt.Sprintf(`set -e
d=%s; s=%s/switch-command
mkdir -p "$d"; chown 0:0 "$d"; chmod 700 "$d"
for n in busybox bootchain.sh mu300-linux; do
    cp "$s/$n" "$d/$n.new"; chown 0:0 "$d/$n.new"; chmod 700 "$d/$n.new"
done
for n in busybox bootchain.sh mu300-linux; do mv "$d/$n.new" "$d/$n"; done
sync
cd "$d"; sha256sum busybox bootchain.sh mu300-linux
rm -rf "$s"
`, switchDir, a.P), true)
		if err != nil {
			return err
		}
		found := map[string]string{}
		for _, line := range sh.Lines(out) {
			if fields := strings.Fields(line); len(fields) == 2 {
				found[fields[1]] = fields[0]
			}
		}
		for _, s := range sources {
			want, _, err := fileDigest(s[1])
			if err != nil {
				return err
			}
			if found[s[0]] != want {
				return fault.New(fault.Invalid, "%s", "checksum of "+switchDir+"/"+s[0]+" differs from the package")
			}
		}
		a.log("On-device switch installed / 设备端切换命令已安装: su -c %s/mu300-linux  (status, --dry-run)", switchDir)
		return nil
	}()
	if err == nil {
		return nil
	}
	if fault.Of(err) == fault.Cancelled {
		return err
	}
	message := strings.TrimSpace(err.Error())
	if message == "" {
		message = fault.Of(err).String()
	}
	a.log("WARNING / 警告: the on-device switch command was NOT installed / 设备端切换命令未安装: %s\nThe OpenWrt installation above is complete and verified; only %s/mu300-linux is missing. Copy tools/android-linux-switch.sh there by hand if you want it. / 上方 OpenWrt 安装已完成并校验，仅缺少该命令。", message, switchDir)
	return nil
}

// reinstallPart erases and rewrites the existing OpenWrt partition (--reinstall-part).
func (a *Android) reinstallPart(p *Package, inventory storage.Inventory) error {
	node := inventory.String("ROOT")
	if node == "" {
		return fault.New(fault.Invalid, "No existing mu300root to reinstall")
	}
	out, err := a.Shell("cat /sys/class/block/"+node+"/size", true)
	if err != nil {
		return err
	}
	capacity, err := decimal.Int(out)
	if err != nil {
		return err
	}
	if err := a.ValidatePlan(node, false, capacity*512, nil); err != nil {
		return err
	}
	// "Reinstall erases only the existing OpenWrt partition, including its settings"
	if err := a.Boundary(); err != nil {
		return err
	}
	if err := a.preparePayload(p, false, true); err != nil {
		return err
	}
	return a.directWrite(p, inventory, capacity, nil)
}

// CheckGenericStorage is the adapter's check_generic_storage: before the online resize worker may start,
// the generic boot is bound to this device (prepare_generic) on the storage and slot of the plan (CID and
// SLOT, e.g. "_a"). Returns the approved vendor identity.
func CheckGenericStorage(a *Android, p *Package, cid, slot string) (*txn.VendorIdentity, error) {
	a.bindPackage(p)
	inventory, err := a.storage(p)
	if err != nil {
		return nil, err
	}
	if inventory.String("CID") != cid || "_"+a.Slot != slot {
		return nil, fault.New(fault.Recovery, "Android storage changed before generic payload preparation")
	}
	if err := a.prepareGeneric(p, nil); err != nil {
		return nil, err
	}
	if a.Native {
		if err := a.preflightNative(); err != nil {
			return nil, err
		}
	}
	return a.VendorIdentity, nil
}

// Install is install() for the internal methods the Go engine carries out: METHOD reinstall rewrites the
// existing partition, part puts a new SIZEGIB root in unallocated space or shrinks userdata for it, tf
// installs onto the card. The generic boot is bound to this device first; the on-device switch command
// follows a verified installation. PENDING reports one the device continues offline after a reboot.
func Install(a *Android, p *Package, method string, sizeGiB float64) (pending bool, err error) {
	a.bindPackage(p)
	a.log("Device / 设备: %s Android %s Linux %s", a.Model, a.Slot, a.Linux)
	inventory, err := a.storage(p)
	if err != nil {
		return false, err
	}
	if err := a.prepareGeneric(p, nil); err != nil {
		return false, err
	}
	if a.Native {
		if err := a.preflightNative(); err != nil {
			return false, err
		}
		// the Linux slot's init_boot is on the computer now; a root write recorded done came after this check
		if (method == "part" || method == "tf") && !a.EffectDone("root-free-write") {
			if err := foreignBoot(a.ctx, a.Slot); err != nil {
				return false, err
			}
		}
	}
	switch method {
	case "reinstall":
		err = a.reinstallPart(p, inventory)
	case "part":
		var complete bool
		if complete, err = a.partInstall(p, inventory, sizeGiB); err == nil && !complete {
			return true, nil // the device continues offline after the reboot; no switch command yet
		}
	case "tf":
		err = a.tfCard(p)
	default:
		err = fault.New(fault.Invalid, "The Go engine does not carry out %s installations yet / Go 引擎尚未支持执行此安装", method)
	}
	if err != nil {
		return false, err
	}
	return false, a.InstallLinuxSwitch(p)
}
