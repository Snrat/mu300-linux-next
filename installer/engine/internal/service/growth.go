package service

import (
	"bytes"
	"encoding/binary"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/plan"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/probe"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pystr"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/removal"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// growthWorker is what the Android pre-mount growth (android_growth_boot) needs of the operation that
// runs it: its record and folder, the bound transport and the GPT state check.
type growthWorker struct {
	ctx       *txn.Context
	client    *adb.Client
	operation string // uninstall or expand
	meta      map[string]any
	layout    func() (string, error)
}

var shaText = regexp.MustCompile(`^[a-f0-9]{64}$`)

func (g growthWorker) remote() string {
	return "/data/local/tmp/openwrt-" + g.operation + "-" + stringValue(g.ctx.Record["id"]) + "-android-growth"
}

func (g growthWorker) shell(script string, timeout time.Duration) (string, error) {
	return g.client.Shell(script, true, timeout)
}

// files is android_growth_boot.scripts: the overlay files rendered for this device and volume, the hook in
// Android's CONTAINER (boot, or init_boot on U30 Pro / F50 Pro).
func (g growthWorker) files(volume *omap.Map, androidSHA, container string) ([]removal.File, error) {
	r := g.ctx.Record
	device := mapOf(r["device"])
	slot := strings.TrimPrefix(stringValue(device["slot"]), "_")
	if slot != "a" && slot != "b" || container != "boot" && container != "init_boot" {
		return nil, fault.New(fault.Invalid, "Invalid Android maintenance target")
	}
	id := stringValue(r["id"])
	if !regexp.MustCompile(`^[a-zA-Z0-9-]{1,80}$`).MatchString(id) {
		return nil, fault.New(fault.Invalid, "Invalid maintenance transaction ID")
	}
	node := stringValue(mapOf(device["storage"])["NODE"])
	disk, err := storage.DiskNode(node)
	if err != nil {
		return nil, err
	}
	target, before := intField(mapOf(r["plan"])["android_bytes"]), intField(volume.Value("filesystem_bytes"))
	uuid := stringValue(volume.Value("uuid"))
	if !regexp.MustCompile(`^[a-f0-9]{32}$`).MatchString(uuid) || target%512 != 0 || before <= 0 || target <= before {
		return nil, fault.New(fault.Invalid, "Invalid Android growth geometry")
	}
	proof := toOrdered(volume.Value("android_growth"))
	if m, ok := volume.Value("android_growth").(*omap.Map); ok {
		proof = m
	}
	mapping := "dm"
	if kind, present := proof.Get("mapping_kind"); present {
		mapping = stringValue(kind)
	}
	if mapping != "raw" && mapping != "dm" {
		return nil, fault.New(fault.Invalid, "Unknown Android growth mapping")
	}
	// both copied from the live stock firmware, never package binaries with other vendor features
	out, err := g.shell("sha256sum /system/bin/fsck.f2fs", adb.DefaultTimeout)
	if err != nil {
		return nil, err
	}
	fields := pystr.Split(out)
	if len(fields) == 0 {
		return nil, fault.New(fault.OutOfRange, "list index out of range")
	}
	if !shaText.MatchString(fields[0]) {
		return nil, fault.New(fault.Invalid, "Cannot verify stock F2FS checker")
	}
	checksums := mapOf(g.meta["checksums"])
	front, tail, total := intField(g.meta["front"]), intField(g.meta["tail"]), intField(g.meta["total"])
	var checks []string
	for _, c := range []struct {
		name          string
		offset, count int64
	}{{"after-first", 0, front}, {"after-last", tail, total - tail}} {
		checks = append(checks, `[ "$(dd if=/dev/block/`+disk+` bs=512 skip=`+strconv.FormatInt(c.offset, 10)+` count=`+strconv.FormatInt(c.count, 10)+
			` 2>/dev/null | sha256sum | cut -d' ' -f1)" = `+stringValue(checksums[c.name])+` ]`)
	}
	source, err := os.ReadFile(filepath.Join(stringValue(mapOf(r["package"])["path"]), "desktop", "storage-lib.sh"))
	if err != nil {
		return nil, err
	}
	library, err := storage.Library(string(source))
	if err != nil {
		return nil, err
	}
	other := map[string]string{"a": "b", "b": "a"}[slot]
	return removal.GrowthFiles(removal.GrowthValues{Base: "/dev/openwrt-grow-" + id, Node: node, Disk: disk, ID: id,
		Operation: g.operation, Mapping: mapping, Slot: slot, BootPart: container + "_" + slot, Other: other, Target: target,
		Before: before, UUID: uuid, CID: stringValue(device["cid"]), AndroidSHA: androidSHA, FsckSHA: fields[0],
		ResizeSHA: stringValue(proof.Value("resizer_sha256")), GPTChecks: strings.Join(checks, "\n"), Storage: library})
}

// prepareImage is android_growth_boot.prepare_image: Magisk's boot tools add the overlay files to a
// copy of Android's boot on the device; the result is pulled and checked. Nothing is armed or booted.
func (g growthWorker) prepareImage(local, source string, files []removal.File, toolSHA, container string) ([]byte, error) {
	c, remote := g.client, g.remote()
	if _, err := g.shell("umask 077; mkdir -p "+remote+"; chmod 700 "+remote+"; chown 2000:2000 "+remote, adb.DefaultTimeout); err != nil {
		return nil, err
	}
	for _, f := range files {
		path := filepath.Join(local, f.Name)
		if err := os.WriteFile(path, f.Data, 0o600); err != nil {
			return nil, err
		}
		if err := pushChunks(g.ctx, c, path, remote+"/"+f.Name); err != nil {
			return nil, err
		}
	}
	original, err := os.ReadFile(source)
	if err != nil {
		return nil, err
	}
	out, err := g.shell("if [ -f "+remote+"/android.img ]; then sha256sum "+remote+"/android.img; fi", adb.DefaultTimeout)
	if err != nil {
		return nil, err
	}
	if current := pystr.Split(out); len(current) == 0 || current[0] != sha(original) {
		if err := pushChunks(g.ctx, c, source, remote+"/android.img"); err != nil {
			return nil, err
		}
	}
	mb := removal.Magiskboot
	build := "set -eu; cd " + remote + "; [ \"$(sha256sum " + mb + " | cut -d' ' -f1)\" = " + toolSHA + " ]; " + mb + " unpack android.img; "
	build += "if " + mb + " cpio ramdisk.cpio test; then rc=0; else rc=$?; fi; [ \"$rc\" = 1 ]; "
	build += mb + " cpio ramdisk.cpio \"mkdir 0750 overlay.d\" \"mkdir 0750 overlay.d/sbin\"; "
	for _, f := range files {
		dest, mode := "overlay.d/sbin/"+f.Name, "0755"
		if strings.HasSuffix(f.Name, ".rc") {
			dest, mode = "overlay.d/"+f.Name, "0644"
		}
		build += mb + " cpio ramdisk.cpio " + pystr.ShlexQuote("add "+mode+" "+dest+" "+f.Name) + "; "
	}
	build += mb + " repack android.img maintenance.img; chmod 644 maintenance.img"
	if _, err := g.shell(build, noTimeout); err != nil {
		return nil, err
	}
	output := filepath.Join(local, "maintenance.img")
	if _, err := c.PullBinary("cat "+remote+"/maintenance.img", output, int64(len(original)), 16<<20); err != nil {
		return nil, err
	}
	updated, err := os.ReadFile(output)
	if err != nil {
		return nil, err
	}
	return updated, removal.VerifyImage(original, updated, container)
}

// stage is android_growth_boot.stage: the maintenance boot built and checked, then armed in Android's own
// slot within a journal effect (restored from the verified copy if the write does not read back), and
// Android restarted.
func (g growthWorker) stage(device probe.Device, volume *omap.Map) error {
	c, ctx, r := g.client, g.ctx, g.ctx.Record
	op := g.operation
	ctx.Log("正在准备 Android 挂载前扩容，完成后恢复原启动镜像 / Preparing stock Android pre-mount growth with boot restoration", "info", "android-growth")
	state, err := g.layout()
	if err != nil {
		return err
	}
	if state != "after" || intField(device.Value("userdata_bytes")) != intField(mapOf(r["plan"])["android_bytes"]) {
		return fault.New(fault.Recovery, "Android growth requires the verified restored partition layout")
	}
	toolSHA, err := removal.Capability(c)
	if err != nil {
		return err
	}
	slot := strings.TrimPrefix(stringValue(device.Value("slot")), "_")
	remote := g.remote()
	local := filepath.Join(ctx.Directory(), op, "android-growth")
	if err := os.MkdirAll(local, 0o700); err != nil {
		return err
	}
	// U30 Pro / F50 Pro keep Android's generic ramdisk in init_boot: the hook goes there
	container, bootBytes := "boot", int64(64<<20)
	if nativeProfile(r) {
		container, bootBytes = "init_boot", 8<<20
	}
	bootPath := "/dev/block/by-name/" + container + "_" + slot
	if container == "init_boot" {
		header, err := c.Read("dd if=/dev/block/by-name/boot_"+slot+" bs=4096 count=1 2>/dev/null", -1)
		if err != nil {
			return err
		}
		if len(header) != 4096 || !bytes.HasPrefix(header, []byte("ANDROID!")) || binary.LittleEndian.Uint32(header[40:]) != 4 ||
			binary.LittleEndian.Uint32(header[12:]) != 0 {
			return fault.New(fault.Recovery, "Android boot does not use the expected split ramdisk / Android 启动布局不是预期的独立 ramdisk")
		}
		out, err := g.shell("blockdev --getsize64 "+bootPath, adb.DefaultTimeout)
		if err != nil {
			return err
		}
		if pystr.Strip(out) != strconv.FormatInt(bootBytes, 10) {
			return fault.New(fault.Recovery, "Android init_boot capacity differs / Android init_boot 容量不符")
		}
	}
	source := filepath.Join(local, "android.img")
	if _, err := c.PullBinary("dd if="+bootPath+" bs=1048576 count="+strconv.FormatInt(bootBytes>>20, 10)+" 2>/dev/null",
		source, bootBytes, 16<<20); err != nil {
		return err
	}
	boot, err := os.ReadFile(source)
	if err != nil {
		return err
	}
	androidSHA := sha(boot)
	// the working Android image is kept; only its ramdisk changes, for one boot
	files, err := g.files(volume, androidSHA, container)
	if err != nil {
		return err
	}
	updated, err := g.prepareImage(local, source, files, toolSHA, container)
	if err != nil {
		return err
	}
	patched := filepath.Join(local, "maintenance.img")
	if err := os.WriteFile(patched, updated, 0o600); err != nil {
		return err
	}
	patchedSHA := sha(updated)
	r[op+"_android_growth_sha256"] = patchedSHA
	r[op+"_android_growth_container"] = container
	r[op+"_android_growth_source_sha256"] = androidSHA
	r[op+"_android_growth_attempted"] = true
	r[op+"_growth_pending"] = true
	r[op+"_wait_boot_id"] = device.Value("boot_id")
	if err := ctx.Store.Save(r); err != nil {
		return err
	}
	if state, err := g.layout(); err != nil {
		return err
	} else if state != "after" {
		return fault.New(fault.Recovery, "Layout changed during Android growth preparation")
	}
	sum := func(path string) string { return "\"$(sha256sum " + path + " | cut -d' ' -f1)\"" }
	script := "set -eu; set -o pipefail; [ \"$(getprop ro.boot.slot_suffix)\" = _" + slot + " ]; " +
		"[ " + sum(bootPath) + " = " + androidSHA + " ]; " +
		"[ " + sum(remote+"/android.img") + " = " + androidSHA + " ]; " +
		"[ " + sum(remote+"/maintenance.img") + " = " + patchedSHA + " ]; " +
		"chown -R 0:0 " + remote + "; chmod 700 " + remote + "; " +
		"if dd if=" + remote + "/maintenance.img of=" + bootPath + " bs=1048576 conv=fsync && " +
		"[ " + sum(bootPath) + " = " + patchedSHA + " ]; then :; else " +
		"dd if=" + remote + "/android.img of=" + bootPath + " bs=1048576 conv=fsync; " +
		"[ " + sum(bootPath) + " = " + androidSHA + " ]; " +
		"echo ANDROID_GROWTH_BOOT_RESTORED; exit 1; fi"
	stage := "uninstall_prepare"
	if op == "expand" {
		stage = "expand_android_prepare"
	}
	if err := ctx.Stage(stage, "running", nil); err != nil {
		return err
	}
	key := op + "-android-growth-arm"
	if effects := mapOf(r["effects"]); effects[key] != nil {
		delete(effects, key)
		if err := ctx.Store.Save(r); err != nil {
			return err
		}
	}
	if _, err := ctx.Effect(key, false, func() (any, error) { return g.shell(script, noTimeout) }); err != nil {
		return err
	}
	if err := ctx.Stage(op+"_offline", "waiting_device", map[string]any{"reboot_manually": false}); err != nil {
		return err
	}
	if _, err := c.Call(adb.DefaultTimeout, true, "reboot"); err != nil {
		switch fault.Of(err) {
		case fault.Connection, fault.Command, fault.IO, fault.Timeout, fault.CommandTimeout:
			ctx.Log("Expected ADB loss during one-shot Android pre-mount growth", "info", "uninstall")
		default:
			return err
		}
	}
	return nil
}

// report is the maintenance boot's result and logs, as Android kept them.
func (g growthWorker) report() (string, error) {
	remote := g.remote()
	text, err := g.shell("for f in result setup.log worker.log; do [ ! -f "+remote+"/$f ] || tail -c 12000 "+remote+"/$f; done", adb.DefaultTimeout)
	if err != nil {
		return "", err
	}
	g.ctx.Log(text, "info", "android-growth")
	return text, nil
}

// restore recovers an interrupted hook or restoration by exact boot readback (never the GPT). It reports
// whether Android booted the maintenance image without restoring its own boot yet.
func (g growthWorker) restore(device probe.Device) (bool, error) {
	c, ctx, r := g.client, g.ctx, g.ctx.Record
	op := g.operation
	if !plan.Truthy(r[op+"_android_growth_attempted"]) {
		return false, nil
	}
	expected, patched := stringValue(r[op+"_android_growth_source_sha256"]), stringValue(r[op+"_android_growth_sha256"])
	source := filepath.Join(ctx.Directory(), op, "android-growth", "android.img")
	container := "boot"
	if v, present := r[op+"_android_growth_container"]; present {
		container = stringValue(v)
	}
	if container != "boot" && container != "init_boot" {
		return false, fault.New(fault.Recovery, "Unknown Android growth recovery container")
	}
	size := int64(64 << 20)
	if container == "init_boot" {
		size = 8 << 20
	}
	data, err := os.ReadFile(source)
	if !shaText.MatchString(expected) || !shaText.MatchString(patched) || err != nil || int64(len(data)) != size || sha(data) != expected {
		return false, fault.New(fault.Recovery, "Android growth boot backup is damaged / Android 扩容启动备份损坏，请保留备份")
	}
	state, err := g.layout()
	if err != nil {
		return false, err
	}
	if !same(device.Value("slot"), mapOf(r["device"])["slot"]) || state != "after" {
		return false, fault.New(fault.Recovery, "Android growth recovery identity/layout changed")
	}
	slot := strings.TrimPrefix(stringValue(device.Value("slot")), "_")
	target := "/dev/block/by-name/" + container + "_" + slot
	out, err := g.shell("sha256sum "+target, adb.DefaultTimeout)
	if err != nil {
		return false, err
	}
	fields := pystr.Split(out)
	if len(fields) == 0 {
		return false, fault.New(fault.OutOfRange, "list index out of range")
	}
	if fields[0] == expected {
		// ADB may have disconnected after the device-side commit: the readback proves the step
		if entry := mapOf(mapOf(r["effects"])[op+"-android-growth-arm"]); len(entry) > 0 {
			entry["state"], entry["result"] = "done", "original Android restored by readback"
			r["unsafe"] = false
			if err := ctx.Store.Save(r); err != nil {
				return false, err
			}
		}
		prop, err := g.shell("getprop sys.openwrt.growth", adb.DefaultTimeout)
		if err != nil {
			return false, err
		}
		return pystr.Strip(prop) == stringValue(r["id"]), nil
	}
	if fields[0] != patched {
		return false, fault.New(fault.Recovery, "Android growth boot is neither the backup nor our maintenance image / Android 启动镜像与扩容备份不符，不会覆盖")
	}
	remote := "/data/local/tmp/openwrt-" + op + "-" + stringValue(r["id"]) + "-growth-restore"
	if _, err := g.shell("umask 077; mkdir -p "+remote+"; chown 2000:2000 "+remote+"; chmod 700 "+remote, adb.DefaultTimeout); err != nil {
		return false, err
	}
	if err := pushChunks(ctx, c, source, remote+"/android.img"); err != nil {
		return false, err
	}
	sum := func(path string) string { return "\"$(sha256sum " + path + " | cut -d' ' -f1)\"" }
	script := "set -eu; set -o pipefail; [ \"$(getprop ro.boot.slot_suffix)\" = _" + slot + " ]; " +
		"[ " + sum(target) + " = " + patched + " ]; " +
		"[ " + sum(remote+"/android.img") + " = " + expected + " ]; " +
		"dd if=" + remote + "/android.img of=" + target + " bs=1048576 conv=fsync; " +
		"[ " + sum(target) + " = " + expected + " ]"
	key := op + "-android-growth-restore"
	if effects := mapOf(r["effects"]); effects[key] != nil {
		delete(effects, key)
		if err := ctx.Store.Save(r); err != nil {
			return false, err
		}
	}
	if _, err := ctx.Effect(key, false, func() (any, error) { return g.shell(script, noTimeout) }); err != nil {
		return false, err
	}
	return true, nil
}

// cleanup removes only this successful transaction's ordinary staging files.
func (g growthWorker) cleanup() error {
	r := g.ctx.Record
	op := g.operation
	if !plan.Truthy(r[op+"_android_growth_attempted"]) {
		return nil
	}
	if _, err := g.report(); err != nil {
		return err
	}
	prefix := "openwrt-grow-" + stringValue(r["id"])
	remote := g.remote()
	names := []string{"android.img", "maintenance.img", "kernel", "ramdisk.cpio", "header", "dtb", "kernel_dtb", "extra",
		"second", "recovery_dtbo", "result", "setup.log", "worker.log", prefix + ".rc", prefix + "-setup.sh",
		prefix + "-wrapper.sh", prefix + "-finish.sh", prefix + "-ufs-id"}
	paths := make([]string, len(names))
	for i, n := range names {
		paths[i] = remote + "/" + n
	}
	restoreDir := "/data/local/tmp/openwrt-" + op + "-" + stringValue(r["id"]) + "-growth-restore"
	_, err := g.shell("rm -f "+strings.Join(paths, " ")+" "+restoreDir+"/android.img; rmdir "+remote+" "+restoreDir+" 2>/dev/null || true", adb.DefaultTimeout)
	return err
}
