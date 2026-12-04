package service

import (
	"bytes"
	"regexp"
	"strconv"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/boot"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/mu300"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/plan"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/probe"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pystr"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

var hexDigest = regexp.MustCompile(`^[a-f0-9]{64}$`)

// digestDevice is boot_recovery.digest_device: the SHA-256 of PATH on the device, as root.
func digestDevice(client *adb.Client, path string) (string, error) {
	out, err := client.Shell("sha256sum "+pystr.ShlexQuote(path), true, adb.DefaultTimeout)
	if err != nil {
		return "", err
	}
	fields := pystr.Split(out)
	if len(fields) == 0 || !hexDigest.MatchString(fields[0]) {
		return "", fault.New(fault.Invalid, "Invalid device checksum / 设备校验值无效")
	}
	return fields[0], nil
}

// asciiFields is Python's bytes.split() without arguments.
func asciiFields(b []byte) [][]byte {
	return bytes.FieldsFunc(b, func(r rune) bool {
		return r == ' ' || r == '\t' || r == '\n' || r == '\r' || r == '\v' || r == '\f'
	})
}

// bootCheck is boot_recovery.prepare for the MU300 family: the installed Linux boot in the other slot must
// be intact and fit the system disk the device has now (its desktop root mode against the internal root
// partition or the TF card). Nothing is written. A boot that needs rebuilding, or FORCE, is refused: a
// generic (Fusion) package rebuilds boot from the device's own stock files only through Reinstall, as in
// Python. The result is the plan's boot_check.
func bootCheck(client *adb.Client, pkg map[string]any, device probe.Device, force bool) (*omap.Map, error) {
	value, present := device.Get("slot")
	if !present {
		return nil, fault.MissingKey("slot")
	}
	text, _ := value.(string)
	slot := strings.TrimPrefix(text, "_")
	if slot != "a" && slot != "b" {
		return nil, fault.New(fault.Invalid, "Android slot is unknown / Android 槽位未知")
	}
	profileName, _ := pkg["profile"].(string)
	native := profileName == "u30pro" || profileName == "f50pro"
	other := "b"
	if slot == "b" {
		other = "a"
	}
	target := "/dev/block/by-name/boot_" + other
	out, err := client.Shell("blockdev --getsize64 "+target, true, adb.DefaultTimeout)
	if err != nil {
		return nil, err
	}
	size, err := strconv.ParseInt(pystr.Strip(out), 10, 64)
	if err != nil {
		return nil, fault.New(fault.Invalid, "invalid literal for int() with base 10: %s", pystr.Repr(pystr.Strip(out)))
	}
	if size != 64<<20 {
		return nil, fault.New(fault.Invalid, "Unsupported boot partition size / 启动分区大小不受支持")
	}
	before, err := digestDevice(client, target)
	if err != nil {
		return nil, err
	}
	header, err := client.Read("dd if="+target+" bs=512 count=8 2>/dev/null", -1)
	if err != nil {
		return nil, err
	}
	if bytes.HasPrefix(header, []byte("ANDROID!")) {
		raw := header[min(44, len(header)):min(1580, len(header))]
		for _, item := range asciiFields(bytes.SplitN(raw, []byte{0}, 2)[0]) {
			if string(item) == "openwrt.uninstall=1" || bytes.HasPrefix(item, []byte("e5.part_prepare=")) {
				return nil, fault.New(fault.Recovery, "Offline partition work is pending; resume its record / 已有未完成的离线分区操作，请继续原记录")
			}
		}
	}
	// a staged read that fails its checksum is a transport fault, never evidence that the boot needs replacing
	readBoot := func(command string) ([]byte, error) {
		data, err := client.Read(command, -1)
		if err != nil && fault.Of(err) == fault.Invalid {
			return nil, fault.New(fault.Connection, "Boot read could not be verified / 启动镜像读取校验失败: %s", err.Error())
		}
		return data, err
	}
	reason := ""
	files, err := boot.InstalledFiles(readBoot, size, "mu300", other)
	if err != nil {
		if fault.Of(err) != fault.Invalid {
			return nil, err
		}
		reason, files = err.Error(), map[string][]byte{}
	}
	// U30 Pro / F50 Pro: the native route (boot, vendor_boot, init_boot) of the Linux slot must be intact too;
	// vendor_boot, init_boot and dtbo are bound by their digests
	var nativeBefore *omap.Map
	if native {
		nativeBefore = omap.New()
		for _, name := range []string{"vendor_boot", "init_boot", "dtbo"} {
			digest, err := digestDevice(client, "/dev/block/by-name/"+name+"_"+other)
			if err != nil {
				return nil, err
			}
			nativeBefore.Set(name, digest)
		}
		shell := func(command string) (string, error) { return client.Shell(command, true, adb.DefaultTimeout) }
		if _, err := boot.NativeInspectRoute(boot.Reader(readBoot), shell, other); err != nil {
			if fault.Of(err) != fault.Invalid {
				return nil, err
			}
			reason = err.Error()
		}
	}
	init := files["init"]
	if _, prepared := files["etc/mu300-desktop-prepare"]; prepared && bytes.Contains(init, []byte("part_prepare")) {
		return nil, fault.New(fault.Recovery, "Partition preparation is pending; resume the installation / 分区准备尚未完成，请继续原安装流程")
	}
	if reason == "" {
		strip := func(b []byte) string { return string(bytes.Trim(b, " \t\n\r\v\f")) }
		mode, root := strip(files["etc/mu300-desktop-root-mode"]), strip(files["etc/mu300-root-target"])
		healthy := (mode == "part" || mode == "install-part") && plan.Truthy(device.Value("existing")) &&
			bytes.Contains(init, []byte("/etc/mu300-desktop-storage.sh")) ||
			(mode == "legacy" || mode == "data-image") && len(init) > 0 ||
			root == "auto" && bytes.Contains(init, []byte("ROOT_OFFSET=")) ||
			(mode == "sd" || root == "sd") && plan.Truthy(device.Value("tf"))
		if !healthy {
			reason = "Installed boot does not match the available system disk / 当前启动镜像与现有系统盘布局不匹配"
		}
	}
	if force {
		reason = "Rebuild requested for a failed boot / 已选择重建启动镜像以处理启动失败"
	}
	if reason != "" {
		if plan.Truthy(pkg["boot_payload"]) {
			return nil, fault.New(fault.Recovery, "Use Reinstall to rebuild boot from the target device / 请使用重装按本机原厂文件重建启动镜像")
		}
		return nil, fault.New(fault.Invalid, "The Go engine does not rebuild the boot of non-generic packages / Go 引擎不重建非通用安装包的启动镜像")
	}
	again, err := digestDevice(client, target)
	if err != nil {
		return nil, err
	}
	if again != before {
		return nil, fault.New(fault.Recovery, "Boot changed during inspection; check again / 检查期间启动分区发生变化，请重新检查")
	}
	info := omap.Of("version", 1, "required", false, "target", target, "slot", other, "android_slot", slot,
		"before_sha256", before)
	if nativeBefore != nil {
		for _, name := range nativeBefore.Keys() {
			digest, err := digestDevice(client, "/dev/block/by-name/"+name+"_"+other)
			if err != nil {
				return nil, err
			}
			if digest != nativeBefore.Value(name) {
				return nil, fault.New(fault.Recovery, "Native boot changed during inspection / 检查期间原生启动分区发生变化")
			}
		}
		info.Set("native_before", nativeBefore)
		info.Set("targets", []any{"boot_" + other, "vendor_boot_" + other, "init_boot_" + other, "dtbo_" + other})
	}
	return info, nil
}

// trialBoot is the boot branch of adapter.execute: the device and Android slot probed again, the reviewed
// boot unchanged since the plan, then mu300.BootInstalled.
func (s *Service) trialBoot(ctx *txn.Context) (bool, error) {
	e := &s.run
	r := ctx.Record
	actual, err := s.probeRun(ctx, "boot")
	if err != nil {
		return false, err
	}
	device := mapOf(r.Data["device"])
	if actual.Value("cid") != device["cid"] || actual.Value("slot") != device["slot"] {
		return false, fault.New(fault.Recovery, "Device or Android slot changed / 设备身份或 Android 槽位发生变化")
	}
	info := mapOf(mapOf(r.Data["plan"])["boot_check"])
	if mapOf(r.Data["plan"])["boot_check"] == nil {
		// a record planned without a boot check
		checked, err := bootCheck(e.client, mapOf(r.Data["package"]), actual, false)
		if err != nil {
			return false, err
		}
		info = map[string]any{"required": checked.Value("required"), "target": checked.Value("target"),
			"before_sha256": checked.Value("before_sha256")}
	}
	if info["required"] == true {
		// only a package that is not generic plans a repair, and the Go engine installs none of those
		return false, fault.New(fault.Invalid, "The Go engine does not rebuild the boot of non-generic packages / Go 引擎不重建非通用安装包的启动镜像")
	}
	target, _ := info["target"].(string)
	digest, err := digestDevice(e.client, target)
	if err != nil {
		return false, err
	}
	if digest != info["before_sha256"] {
		return false, fault.New(fault.Recovery, "Boot changed since review; inspect again / 确认后启动镜像发生变化，请重新检查")
	}
	if err := ctx.Stage("prepare", "running", nil); err != nil {
		return false, err
	}
	root, _ := mapOf(r.Data["package"])["path"].(string)
	p, err := mu300.OpenPackage(root)
	if err != nil {
		return false, err
	}
	a, err := mu300.NewAndroid(e.client, installHost{ctx, e.client, nil}, root, installArgs(r))
	if err != nil {
		return false, err
	}
	return false, mu300.BootInstalled(a, p)
}
