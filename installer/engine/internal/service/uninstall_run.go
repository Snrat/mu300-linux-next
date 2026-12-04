package service

import (
	"bytes"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"hash/crc32"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/boot"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/evidence"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gpt"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/mu300"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/plan"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/probe"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pystr"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/removal"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// uninstaller is uninstall.Uninstaller: the confirmed removal carried out. Android arms a one-shot
// maintenance boot in the Linux slot (backed up first, misc written last); the worker in that boot
// restores the partition layout offline and returns to Android, which is then verified.
type uninstaller struct {
	s            *Service
	ctx          *txn.Context
	r            txn.Record
	meta         map[string]any
	folder       string
	files        map[string][]byte
	resumeGrowth bool
}

var snapshotNames = []string{"before-first", "before-last", "after-first", "after-last"}

func (s *Service) newUninstaller(ctx *txn.Context) (*uninstaller, error) {
	r := ctx.Record
	u := &uninstaller{s: s, ctx: ctx, r: r, meta: mapOf(r["uninstall"]),
		folder: filepath.Join(ctx.Directory(), "uninstall"), files: map[string][]byte{}}
	u.resumeGrowth = plan.Truthy(r["uninstall_recheck"]) ||
		(r["status"] == "failed" || r["status"] == "cancelled") && plan.Truthy(mapOf(r["effects"])["uninstall-arm"])
	damaged := fault.New(fault.Recovery, "Uninstall snapshot is damaged / 卸载分区快照损坏")
	checksums := mapOf(u.meta["checksums"])
	for name, expected := range checksums {
		known := false
		for _, n := range snapshotNames {
			known = known || n == name
		}
		if !known {
			return nil, damaged
		}
		data, err := os.ReadFile(filepath.Join(u.folder, name))
		if err != nil {
			return nil, fault.New(fault.NotFound, "%s", "[Errno 2] No such file or directory: "+pystr.Repr(filepath.Join(u.folder, name)))
		}
		if len(data) == 0 || len(data) > 2<<20 || sha(data) != expected {
			return nil, damaged
		}
		u.files[name] = data
	}
	return u, u.validateSnapshots()
}

func intField(v any) int64 { return planInt(v) }

// validateSnapshots: an imported journal must prove the same limited edits, not just its hashes.
func (u *uninstaller) validateSnapshots() error {
	r, meta := u.r, u.meta
	decided := mapOf(r["plan"])
	version := intField(meta["version"])
	if len(u.files) != 4 || decided["method"] != "uninstall" || version < 1 || version > 4 || meta["version"] == nil {
		return fault.New(fault.Recovery, "Incomplete uninstall journal / 卸载记录不完整")
	}
	device := mapOf(r["device"])
	inventory := mapOf(device["storage"])
	node, _ := inventory["NODE"].(string)
	adapter := mapOf(r["package"])["adapter"]
	if adapter != "e5" && adapter != "mu300" || !regexp.MustCompile(`^(?:mmcblk[0-9]+p|sd[a-z]+)[1-9][0-9]*$`).MatchString(node) {
		return fault.New(fault.Recovery, "Invalid uninstall disk node / 卸载记录中的磁盘节点无效")
	}
	if adapter != "mu300" || version < 3 {
		return fault.New(fault.Recovery, "The Go engine continues MU300 removal records of version 3 or 4 only / Go 引擎只继续第 3、4 版 MU300 卸载记录")
	}
	total := intField(inventory["DISK_SIZE"])
	before := [2][]byte{u.files["before-first"], u.files["before-last"]}
	after := [2][]byte{u.files["after-first"], u.files["after-last"]}
	const name = "mu300root"
	var calculated [2][]byte
	var prior gpt.Part
	var root evidence.Root
	expands := true
	var err error
	if version == 4 {
		if meta["root_layout"] != evidence.Layout || inventory["ROOT_LAYOUT"] != evidence.Layout {
			return fault.New(fault.Recovery, "Raw region is not a MU300 installation")
		}
		if calculated, prior, root, err = evidence.RegionLayout(before[0], before[1], total, intField(meta["root_start"]), intField(meta["root_size"])); err != nil {
			return err
		}
	} else {
		var part gpt.Part
		if calculated, prior, part, expands, err = removal.DeviceLayout(before[0], before[1], total, name); err != nil {
			return err
		}
		root = evidence.Root{N: part.N, Name: part.Name, Start: part.Start, End: part.End}
	}
	proof := mapOf(meta["installation_evidence"])
	paths := map[string]bool{"openwrt/etc/mu300/desktop-mode": true, ".mu300/boot-os": true, "openwrt/etc/openwrt_release": true}
	if os, present := proof["upstream_os"]; present {
		text, _ := os.(string)
		names, err := evidence.MarkerPaths(text)
		if err != nil {
			return err
		}
		paths = map[string]bool{}
		for _, n := range names {
			paths[n] = true
		}
	}
	profileName, _ := mapOf(r["package"])["profile"].(string)
	if plan.Truthy(proof["maintenance"]) {
		_, upstream := proof["upstream_os"]
		if profileName != "u30pro" && profileName != "f50pro" || version != 3 || upstream {
			return fault.New(fault.Recovery, "Maintenance removal profile differs / 维护卸载的机型或布局不符")
		}
		paths["openwrt/etc/mu300/platform"] = true
	}
	hexDigest := regexp.MustCompile(`^[a-f0-9]{64}$`)
	if version == 4 {
		header, _ := proof["region_header_sha256"].(string)
		_, upstream := proof["upstream_os"]
		if !hexDigest.MatchString(header) || !upstream || intField(inventory["ROOT_START"]) != root.Start ||
			intField(inventory["ROOT_SIZE"]) != intField(meta["root_size"]) {
			return fault.New(fault.Recovery, "Upstream region evidence differs / 上游区域身份与记录不符")
		}
	}
	markers := mapOf(proof["markers"])
	valid := len(markers) == len(paths)
	for k := range markers {
		valid = valid && paths[k]
	}
	hashes := []any{proof["boot_header_sha256"], proof["ramdisk_sha256"], proof["superblock_sha256"]}
	for _, v := range markers {
		hashes = append(hashes, v)
	}
	for _, h := range hashes {
		text, ok := h.(string)
		valid = valid && ok && hexDigest.MatchString(text)
	}
	rootBytes := (root.End - root.Start + 1) * 512
	released := int64(0)
	if !expands {
		released = rootBytes
	}
	if decided["layout_source"] != "device" || decided["source_transaction"] != nil || intField(proof["version"]) != 1 ||
		!valid || intField(decided["released_unallocated_bytes"]) != released {
		return fault.New(fault.Recovery, "Device installation evidence is incomplete / 设备端安装证据不完整")
	}
	action, _ := meta["action"].(string)
	switch action {
	case "gap", "reset", "grow-ext4", "grow-f2fs", "grow-android-f2fs":
	default:
		return fault.New(fault.Recovery, "Uninstall data action differs / 卸载数据处理方式不一致")
	}
	if decided["data_action"] != action {
		return fault.New(fault.Recovery, "Uninstall data action differs / 卸载数据处理方式不一致")
	}
	wipe := action == "reset"
	if (action == "gap") != !expands || meta["reset_authorized"] != wipe {
		return fault.New(fault.Recovery, "Uninstall reset was not explicitly authorized / 卸载重置未获得明确授权")
	}
	if strings.HasPrefix(action, "grow-") {
		volume := toOrdered(meta["volume"])
		if err := removal.PreservationEligible(deviceOf(r), volume, action); err != nil {
			return err
		}
		filesystem, _ := mapOf(meta["volume"])["filesystem"].(string)
		tools := len(mapOf(meta["tool_hashes"])) > 0
		if action != "grow-android-f2fs" && (action != "grow-"+filesystem || !tools) || action == "grow-android-f2fs" && tools {
			return fault.New(fault.Recovery, "Uninstall preservation evidence is incomplete / 卸载保数据证据不完整")
		}
	}
	space, err := gpt.Read(before[0], before[1], total)
	if err != nil {
		return err
	}
	data, err := space.Partition("userdata")
	if err != nil {
		return err
	}
	disk, err := storage.DiskNode(node)
	if err != nil {
		return err
	}
	expected := map[string]string{}
	for _, label := range []string{"userdata", "misc", "boot_a", "boot_b"} {
		p, err := space.Partition(label)
		if err != nil {
			return err
		}
		if expected[label], err = storage.PartNode(disk, p.N); err != nil {
			return err
		}
	}
	if version == 4 {
		expected[name] = disk
	} else {
		p, err := space.Partition(name)
		if err != nil {
			return err
		}
		if expected[name], err = storage.PartNode(disk, p.N); err != nil {
			return err
		}
	}
	nodes := mapOf(meta["nodes"])
	sameNodes := len(nodes) == len(expected)
	for k, v := range expected {
		sameNodes = sameNodes && nodes[k] == v
	}
	size := intField(inventory["SIZE"])
	if !bytes.Equal(calculated[0], after[0]) || !bytes.Equal(calculated[1], after[1]) || intField(meta["total"]) != total ||
		intField(meta["front"]) != space.Front || intField(meta["tail"]) != space.Tail || !sameNodes ||
		intField(meta["root_start"]) != root.Start || intField(meta["root_size"]) != root.End-root.Start+1 ||
		node != expected["userdata"] || intField(inventory["START"]) != data.Start || size != data.End-data.Start+1 ||
		intField(device["userdata_bytes"]) != size*512 || intField(decided["previous_android_bytes"]) != size*512 ||
		decided["target"] != expected[name] || decided["wipe"] != wipe ||
		intField(decided["android_bytes"]) != (prior.End-prior.Start+1)*512 ||
		intField(decided["reclaimed_bytes"]) != intField(decided["android_bytes"])-size*512 ||
		intField(decided["openwrt_bytes"]) != rootBytes {
		return fault.New(fault.Recovery, "Uninstall plan/snapshot geometry differs / 卸载计划与分区快照范围不符")
	}
	if version == 4 && (decided["root_layout"] != evidence.Layout || intField(decided["root_offset_bytes"]) != root.Start*512) {
		return fault.New(fault.Recovery, "Raw-region display/plan differs / 裸区域显示信息与卸载计划不符")
	}
	return nil
}

// toOrdered is a record's JSON object as an ordered map (keys sorted; nested objects kept as maps).
func toOrdered(v any) *omap.Map {
	m := mapOf(v)
	keys := make([]string, 0, len(m))
	for k := range m {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	out := omap.New()
	for _, k := range keys {
		out.Set(k, m[k])
	}
	return out
}

func (u *uninstaller) client() *adb.Client { return u.s.run.client }

func (u *uninstaller) disk() string {
	node, _ := mapOf(mapOf(u.r["device"])["storage"])["NODE"].(string)
	disk, _ := storage.DiskNode(node)
	return "/dev/block/" + disk
}

// current reads both GPT copies as the snapshots hold them.
func (u *uninstaller) current() ([2][]byte, error) {
	front, tail, total := intField(u.meta["front"]), intField(u.meta["tail"]), intField(u.meta["total"])
	first, err := u.client().Read(fmt.Sprintf("dd if=%s bs=512 count=%d 2>/dev/null", u.disk(), front), -1)
	if err != nil {
		return [2][]byte{}, err
	}
	last, err := u.client().Read(fmt.Sprintf("dd if=%s bs=512 skip=%d count=%d 2>/dev/null", u.disk(), tail, total-tail), -1)
	if err != nil {
		return [2][]byte{}, err
	}
	return [2][]byte{first, last}, nil
}

func (u *uninstaller) layoutState() (string, error) {
	now, err := u.current()
	if err != nil {
		return "", err
	}
	switch {
	case bytes.Equal(now[0], u.files["after-first"]) && bytes.Equal(now[1], u.files["after-last"]):
		return "after", nil
	case bytes.Equal(now[0], u.files["before-first"]) && bytes.Equal(now[1], u.files["before-last"]):
		return "before", nil
	}
	return "", fault.New(fault.Recovery, "GPT is changed or partially written. Keep backups; offline recovery is required. / GPT 已变化或写入不完整，请保留备份并进行离线恢复；不会自动重跑卸载。")
}

func (u *uninstaller) ready() (probe.Device, error) {
	device, err := u.s.probeRun(u.ctx, "uninstall")
	if err != nil {
		return nil, err
	}
	if device.Value("readiness") == "ready" {
		saved := mapOf(u.r["device"])
		for _, k := range []string{"cid", "profile", "slot"} {
			if !same(device.Value(k), saved[k]) {
				return nil, fault.New(fault.Recovery, "Uninstall device or Android slot changed / 卸载设备身份或 Android 槽位发生变化")
			}
		}
	}
	return device, nil
}

func readinessOf(device probe.Device) string {
	readiness, _ := device.Value("readiness").(string)
	if readiness == "" {
		return "android_boot"
	}
	return readiness
}

func waitingStatus(readiness string) string {
	if readiness == "android_boot" {
		return "waiting_device"
	}
	return "waiting_user"
}

// waitReady waits, without a deadline, for the recorded rooted Android.
func (u *uninstaller) waitReady() (probe.Device, error) {
	for {
		if err := u.ctx.Boundary(); err != nil {
			return nil, err
		}
		device, err := u.ready()
		switch {
		case err != nil && !transportError(err):
			return nil, err
		case err != nil:
			if err := u.ctx.Stage("android_boot", "waiting_device", nil); err != nil {
				return nil, err
			}
		case readinessOf(device) == "ready":
			return device, nil
		default:
			if err := u.ctx.Stage(readinessOf(device), waitingStatus(readinessOf(device)), nil); err != nil {
				return nil, err
			}
		}
		if err := u.s.run.sleep(3 * time.Second); err != nil {
			return nil, err
		}
	}
}

func (u *uninstaller) shell(script string, timeout time.Duration) (string, error) {
	return u.client().Shell(script, true, timeout)
}

func sumOf(data []byte) string { s := sha256.Sum256(data); return hex.EncodeToString(s[:]) }

// arm checks the installation and the data volume again, backs up the device, builds the maintenance
// boot with this removal's request, stages it and the trial selection, and writes the Linux boot and
// then misc in one verified device script; then Android restarts into the maintenance boot.
func (u *uninstaller) arm(device probe.Device) error {
	c := u.client()
	r, meta := u.r, u.meta
	slotText, _ := device.Value("slot").(string)
	slot := strings.TrimPrefix(slotText, "_")
	other := map[string]string{"a": "b", "b": "a"}[slot]
	inventory, _ := device.Value("storage").(storage.Inventory)
	version := intField(meta["version"])
	profileName, _ := mapOf(r["package"])["profile"].(string)
	native := profileName == "u30pro" || profileName == "f50pro"
	retrySHA, _ := r["uninstall_retry_linux_sha256"].(string)
	if version == 3 || version == 4 {
		space, err := gpt.Read(u.files["before-first"], u.files["before-last"], intField(meta["total"]))
		if err != nil {
			return err
		}
		var root evidence.Root
		if version == 4 {
			if root, err = evidence.Geometry(space, intField(meta["root_start"]), intField(meta["root_size"])); err != nil {
				return err
			}
		} else {
			part, err := space.Partition("mu300root")
			if err != nil {
				return err
			}
			root = evidence.Root{N: part.N, Name: part.Name, Start: part.Start, End: part.End}
		}
		var original []byte
		if retrySHA != "" {
			path := filepath.Join(u.ctx.Directory(), "backup", "boot_"+other+".bin")
			sums := map[string]any{}
			raw, _ := os.ReadFile(filepath.Join(u.ctx.Directory(), "backup", "checksums.json"))
			json.Unmarshal(raw, &sums)
			data, err := os.ReadFile(path)
			if err != nil || len(data) != 64<<20 || sha(data) != sums[filepath.Base(path)] {
				return fault.New(fault.Recovery, "Original Linux boot backup is damaged / 原 Linux 启动备份已损坏")
			}
			original = data
		}
		proof, err := evidence.Installation{Client: c, Storage: inventory, Slot: slotText, Native: native, BootBackup: original,
			ReadGPT: func() (*gpt.Space, error) { return probe.ReadGPT(c, inventory) }}.Inspect(root)
		if err != nil {
			return err
		}
		if !same(jsonText(proof), jsonText(meta["installation_evidence"])) {
			return fault.New(fault.Recovery, "Installed OpenWrt changed; create a new removal plan / 设备上的 OpenWrt 已变化，请重新生成卸载计划")
		}
	}
	action, _ := meta["action"].(string)
	var tools []removal.File
	if strings.HasPrefix(action, "grow-") {
		volume, err := removal.Volume(c, device, false)
		if err != nil {
			return err
		}
		if action == "grow-android-f2fs" {
			if volume, err = removal.InspectAndroidGrowth(c, device, volume, "dm"); err != nil {
				return err
			}
		}
		if err := removal.PreservationEligible(device, volume, action); err != nil {
			return err
		}
		saved := mapOf(meta["volume"])
		for _, k := range []string{"uuid", "source", "filesystem", "filesystem_bytes"} {
			if !same(volume.Value(k), saved[k]) {
				return fault.New(fault.Recovery, "Android data changed; create a new removal plan / Android data 已变化，请重新生成卸载计划")
			}
		}
		if action == "grow-android-f2fs" {
			if jsonText(volume.Value("android_growth")) != jsonText(saved["android_growth"]) {
				return fault.New(fault.Recovery, "Stock Android resize tools changed; review removal plan / 原厂 Android 扩容程序已变化，请重新核对卸载计划")
			}
		} else if tools, err = removal.GrowthTools(stringValue(mapOf(r["package"])["path"]), stringValue(volume.Value("filesystem"))); err != nil {
			return err
		}
		hashes := map[string]any{}
		for _, t := range tools {
			hashes[t.Name] = sha(t.Data)
		}
		if jsonText(hashes) != jsonText(mapOf(meta["tool_hashes"])) {
			return fault.New(fault.Recovery, "Preservation tools changed; review removal plan / 保数据工具已变化，需重新核对卸载计划")
		}
	}
	if retrySHA == "" {
		out, err := u.shell("blockdev --getsize64 /dev/block/by-name/boot_"+other, adb.DefaultTimeout)
		if err != nil {
			return err
		}
		size, err := strconv.ParseInt(pystr.Strip(out), 10, 64)
		if err != nil {
			return fault.New(fault.Invalid, "invalid literal for int() with base 10: %s", pystr.Repr(out))
		}
		read := func(command string) ([]byte, error) { return c.Read(command, -1) }
		if _, err := boot.InspectLinux(read, size, "mu300", other, native && plan.Truthy(mapOf(meta["installation_evidence"])["maintenance"])); err != nil {
			return err
		}
	}
	if err := Backup(u.ctx, c, device); err != nil {
		return err
	}
	if err := u.ctx.Stage("uninstall_prepare", "running", nil); err != nil {
		return err
	}
	if state, err := u.layoutState(); err != nil {
		return err
	} else if state != "before" {
		return fault.New(fault.Recovery, "Layout changed during backup")
	}
	backup := filepath.Join(u.ctx.Directory(), "backup")
	miscBackup, err := os.ReadFile(filepath.Join(backup, "misc.bin"))
	if err != nil {
		return err
	}
	before := miscBackup[:min(4096, len(miscBackup))]
	if len(before) != 4096 {
		return fault.New(fault.Recovery, "Incomplete misc backup / misc 备份不完整")
	}
	beforeBCB, err := removal.UninstallBCB(before[:2048])
	if err != nil {
		return err
	}
	bcbGuard, bcbUpdate, err := removal.BCBHandoff(before[:2048], beforeBCB)
	if err != nil {
		return err
	}
	control := before[2048:2080]
	trial, err := boot.TrialControl(control, slot)
	if err != nil {
		return err
	}
	android := append([]byte(nil), control...)
	copy(android, "_"+slot+"\x00\x00")
	android[12], android[14] = 0x9f, 0x1e
	if slot == "b" {
		android[12], android[14] = 0x1e, 0x9f
	}
	binary.LittleEndian.PutUint32(android[28:], crc32.ChecksumIEEE(android[:28]))
	bcb := make([]byte, 2048)
	copy(bcb, "boot-recovery")
	copy(bcb[64:], "recovery\n--wipe_data\n--reason=openwrt-uninstall\n")
	androidBoot, err := os.ReadFile(filepath.Join(backup, "boot_"+slot+".bin"))
	if err != nil {
		return err
	}
	linuxInfo, err := os.Stat(filepath.Join(backup, "boot_"+other+".bin"))
	if err != nil {
		return err
	}
	bootBytes, androidSHA := int64(len(androidBoot)), sha(androidBoot)
	if bootBytes != 64<<20 || linuxInfo.Size() != bootBytes {
		return fault.New(fault.Recovery, "Unsupported boot partition sizes")
	}
	linuxBoot, err := os.ReadFile(filepath.Join(backup, "boot_"+other+".bin"))
	if err != nil {
		return err
	}
	if !bytes.HasPrefix(androidBoot, []byte("ANDROID!")) || bytes.Equal(androidBoot[:4096], linuxBoot[:4096]) {
		return fault.New(fault.Recovery, "Current Android boot cannot be distinguished from Linux / 无法区分当前 Android 与 Linux 启动镜像")
	}
	nodes := mapOf(meta["nodes"])
	disk, _ := storage.DiskNode(inventory.String("NODE"))
	request := []any{device.Value("cid"), disk, nodes["userdata"], nodes["mu300root"], nodes["misc"], nodes["boot_"+slot],
		nodes["boot_"+other]}
	for _, k := range []string{"total", "front", "tail", "root_start", "root_size"} {
		request = append(request, intField(meta[k]))
	}
	wipe := 0
	if mapOf(r["plan"])["wipe"] == true {
		wipe = 1
	}
	request = append(request, wipe, bootBytes, androidSHA)
	if version >= 2 {
		volume := mapOf(meta["volume"])
		uuid, present := volume["uuid"]
		if !present {
			uuid = strings.Repeat("0", 32)
		}
		request = append(request, action, inventory.Int("START"), intField(mapOf(r["plan"])["android_bytes"])/512,
			intField(volume["filesystem_bytes"]), uuid)
	}
	if version == 4 {
		request = append(request, "region", mapOf(meta["installation_evidence"])["region_header_sha256"])
	}
	parts := make([]string, len(request))
	for i, v := range request {
		parts[i] = fmt.Sprint(normalize(v))
	}
	var files []removal.File
	for _, name := range snapshotNames {
		files = append(files, removal.File{Name: "openwrt-uninstall/" + name, Data: u.files[name]})
	}
	files = append(files, tools...)
	source, err := os.ReadFile(filepath.Join(stringValue(mapOf(r["package"])["path"]), "desktop", "storage-lib.sh"))
	if err != nil {
		return err
	}
	// storage.library: the family library with its openwrt_storage_* entry points (contract D21)
	library, err := storage.Library(string(source))
	if err != nil {
		return err
	}
	recoveryBCB := make([]byte, 2048)
	if wipe == 1 {
		recoveryBCB = bcb
	}
	files = append(files, removal.File{Name: "openwrt-uninstall/storage.sh", Data: []byte(library)},
		removal.File{Name: "openwrt-uninstall/request", Data: []byte(strings.Join(parts, ":") + "\n")},
		removal.File{Name: "openwrt-uninstall/before-bcb", Data: beforeBCB},
		removal.File{Name: "openwrt-uninstall/recovery-bcb", Data: recoveryBCB},
		removal.File{Name: "openwrt-uninstall/android-bc", Data: android})
	var sums strings.Builder
	for _, f := range files {
		sums.WriteString(sumOf(f.Data) + "  " + strings.TrimPrefix(f.Name, "openwrt-uninstall/") + "\n")
	}
	files = append(files, removal.File{Name: "openwrt-uninstall/SHA256SUMS", Data: []byte(sums.String())})
	// the package's boot components bound to the Android boot just backed up; the write script requires
	// that exact image to still be the running slot's boot
	base, err := removal.BaseBoot(mapOf(r["package"]), androidBoot)
	if err != nil {
		return err
	}
	image, err := removal.Build(base, files, slot)
	if err != nil {
		return err
	}
	imagePath := filepath.Join(u.folder, "boot-uninstall.img")
	if err := os.WriteFile(imagePath, image, 0o600); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(u.folder, "trial.bin"), trial, 0o600); err != nil {
		return err
	}
	remote := "/data/local/tmp/openwrt-uninstall-" + stringValue(r["id"])
	r["uninstall_remote"] = remote
	r["uninstall_boot_sha256"] = sha(image)
	r["uninstall_android_sha256"] = androidSHA
	r["uninstall_trial_sha256"] = sha(trial)
	if err := u.ctx.Store.Save(r); err != nil {
		return err
	}
	if _, err := u.shell("umask 077; mkdir -p "+remote+"; chown 2000:2000 "+remote+"; chmod 700 "+remote, adb.DefaultTimeout); err != nil {
		return err
	}
	for _, f := range [][2]string{{imagePath, "boot.img"}, {filepath.Join(u.folder, "trial.bin"), "trial.bin"}} {
		if err := pushChunks(u.ctx, c, f[0], remote+"/"+f[1]); err != nil {
			return err
		}
	}
	bootdev := "/dev/block/by-name/boot_" + other
	diskPath := u.disk()
	layoutChecks := fmt.Sprintf(`[ "$(dd if=%s bs=512 count=%d | sha256sum | cut -d" " -f1)" = %s ]; `, diskPath, intField(meta["front"]), sumOf(u.files["before-first"])) +
		fmt.Sprintf(`[ "$(dd if=%s bs=512 skip=%d count=%d | sha256sum | cut -d" " -f1)" = %s ]; `, diskPath, intField(meta["tail"]),
			intField(meta["total"])-intField(meta["tail"]), sumOf(u.files["before-last"]))
	linuxSHA := retrySHA
	if linuxSHA == "" {
		linuxSHA = sha(linuxBoot)
	}
	script := "set -eu; set -o pipefail; " +
		`[ "$(getprop ro.boot.slot_suffix)" = "_` + slot + `" ]; ` +
		layoutChecks + bcbGuard +
		`[ "$(sha256sum /dev/block/by-name/boot_` + slot + ` | cut -d" " -f1)" = ` + androidSHA + ` ]; ` +
		`[ "$(sha256sum ` + bootdev + ` | cut -d" " -f1)" = ` + linuxSHA + ` ]; ` +
		"dd if=" + bootdev + " of=" + remote + "/before-boot.img bs=1048576; " +
		"dd if=/dev/block/by-name/misc of=" + remote + "/before-bc bs=1 skip=2048 count=32; " +
		`[ "$(sha256sum ` + remote + `/before-bc | cut -d" " -f1)" = ` + sumOf(control) + ` ]; ` +
		"dd if=" + remote + "/boot.img of=" + bootdev + " bs=1048576 conv=fsync; " +
		`[ "$(sha256sum ` + bootdev + ` | cut -d" " -f1)" = ` + sha(image) + ` ]; ` +
		bcbUpdate +
		"if dd if=" + remote + "/trial.bin of=/dev/block/by-name/misc bs=1 seek=2048 count=32 conv=notrunc,fsync && " +
		`[ "$(dd if=/dev/block/by-name/misc bs=1 skip=2048 count=32 | sha256sum | cut -d" " -f1)" = ` + sumOf(trial) + ` ]; then :; ` +
		"else dd if=" + remote + "/before-bc of=/dev/block/by-name/misc bs=1 seek=2048 count=32 conv=notrunc,fsync; exit 1; fi"
	if err := u.ctx.Stage("uninstall_prepare", "running", nil); err != nil {
		return err
	}
	if _, err := u.ctx.Effect("uninstall-arm", false, func() (any, error) {
		// cancellation waits for this write; a host-side deadline never stops it
		if native {
			// the maintenance boot as native containers, the same guards before the first write and the
			// BCB handover before misc; the whole bootloader message kept for a restore
			record, err := writeAndroid(u.ctx, c, device, imagePath, trial, "uninstall/native", mu300.NativeOptions{
				BeforeWrite: layoutChecks + bcbGuard +
					`[ "$(sha256sum /dev/block/by-name/boot_` + slot + ` | cut -d" " -f1)" = ` + androidSHA + ` ]; `,
				BeforeMisc: bcbUpdate, PreserveBCB: true})
			if err != nil {
				return nil, err
			}
			planned, _ := record.Value("planned").(*omap.Map)
			if planned == nil {
				return nil, fault.MissingKey("planned")
			}
			r["uninstall_boot_sha256"] = planned.Value("boot")
		} else if _, err := u.shell(script, noTimeout); err != nil {
			return nil, err
		}
		r["uninstall_armed"] = true
		return nil, u.ctx.Store.Save(r)
	}); err != nil {
		return err
	}
	if err := u.ctx.Stage("uninstall_offline", "waiting_device", map[string]any{"reboot_manually": false}); err != nil {
		return err
	}
	if _, err := c.Call(adb.DefaultTimeout, true, "reboot"); err != nil {
		switch fault.Of(err) {
		case fault.Connection, fault.Command, fault.IO, fault.CommandTimeout:
			u.ctx.Log("Expected ADB loss after the verified offline uninstall request", "info", "uninstall")
		default:
			return err
		}
	}
	return nil
}

func stringValue(v any) string { s, _ := v.(string); return s }

// retryNativeRemoval is Uninstaller.retry_native_removal: on an explicit retry, a proven native maintenance
// write whose boot never ran may be staged once more. The receipt must be committed, both GPT copies, the
// Android boot and all four Linux containers must still be the saved ones; the ordinary arm path then
// rechecks the installation and userdata evidence, keeps the original backups and commits misc last.
func (u *uninstaller) retryNativeRemoval(device probe.Device) (bool, error) {
	r := u.r
	if !nativeProfile(r) || mapOf(r["plan"])["wipe"] == true {
		return false, nil
	}
	if state, err := u.layoutState(); err != nil || state != "before" {
		return false, err
	}
	previous, err := nativeReceipt(u.ctx, stringValue(device.Value("serial")), stringValue(device.Value("slot")),
		"uninstall/native", filepath.Join(u.folder, "boot-uninstall.img"))
	if err != nil {
		return false, err
	}
	if previous == nil || previous.Value("committed") != true {
		return false, fault.New(fault.Recovery, "Native uninstall write is not verified / 原生卸载启动写入未校验，不能重新准备")
	}
	planned, _ := previous.Value("planned").(*omap.Map)
	if planned == nil {
		return false, fault.MissingKey("planned")
	}
	slot := strings.TrimPrefix(stringValue(device.Value("slot")), "_")
	other := map[string]string{"a": "b", "b": "a"}[slot]
	digestOf := func(path string) (string, error) {
		out, err := u.shell("sha256sum "+path, adb.DefaultTimeout)
		if err != nil {
			return "", err
		}
		if fields := pystr.Split(out); len(fields) > 0 {
			return fields[0], nil
		}
		return "", nil
	}
	actual, err := digestOf("/dev/block/by-name/boot_" + slot)
	if err != nil {
		return false, err
	}
	if actual == "" || actual != r["uninstall_android_sha256"] {
		return false, fault.New(fault.Recovery, "Android boot changed after uninstall preparation / 卸载准备后 Android 启动镜像已变化")
	}
	for _, name := range mu300.NativeParts {
		actual, err := digestOf("/dev/block/by-name/" + name + "_" + other)
		if err != nil {
			return false, err
		}
		if actual == "" || actual != planned.Value(name) {
			return false, fault.New(fault.Recovery, "%s", "Pending native uninstall container changed / 待执行原生卸载启动分区已变化: "+name)
		}
	}
	u.resumeGrowth = false
	delete(r, "uninstall_recheck")
	r["uninstall_retry_linux_sha256"] = planned.Value("boot")
	r["uninstall_wait_boot_id"] = device.Value("boot_id")
	delete(mapOf(r["effects"]), "uninstall-arm")
	if err := u.ctx.Store.Save(r); err != nil {
		return false, err
	}
	u.ctx.Log("Confirmed unchanged GPT, Android and native boot containers; rebuilding the offline uninstall request for this explicit retry / 已核实分区表、Android 和原生启动分区未变化，正在为本次重试重新准备离线卸载", "info", "uninstall")
	return true, u.arm(device)
}

// jsonText is V's JSON with sorted keys, for comparing a fresh proof with the record's.
func jsonText(v any) string {
	data, _ := json.Marshal(v)
	var decoded any
	json.Unmarshal(data, &decoded)
	out, _ := json.Marshal(decoded)
	return string(out)
}

// run is Uninstaller.run: arm once, wait for the maintenance boot to return to Android with the new
// layout, and finish.
func (u *uninstaller) run() error {
	armed := mapOf(mapOf(u.r["effects"])["uninstall-arm"])
	if len(armed) > 0 && armed["state"] != "done" {
		var err error
		if armed, err = u.recoverArm(); err != nil {
			return err
		}
	}
	if len(armed) == 0 {
		device, err := u.waitReady()
		if err != nil {
			return err
		}
		if state, err := u.layoutState(); err != nil {
			return err
		} else if state != "before" {
			return fault.New(fault.Recovery, "Unconfirmed layout changed; create a new plan")
		}
		if err := u.arm(device); err != nil {
			return err
		}
	} else {
		u.r["uninstall_armed"] = true
	}
	var device probe.Device
	retryBefore := false
	for {
		if err := u.ctx.Boundary(); err != nil {
			return err
		}
		found, err := u.ready()
		wait := mapOf(u.r["device"])["boot_id"]
		if id, present := u.r["uninstall_wait_boot_id"]; present {
			wait = id
		}
		switch {
		case err != nil && !transportError(err):
			return err
		case err != nil:
			if err := u.ctx.Stage("uninstall_offline", "waiting_device", map[string]any{"reboot_manually": false}); err != nil {
				return err
			}
		case readinessOf(found) != "ready":
			if err := u.ctx.Stage(readinessOf(found), waitingStatus(readinessOf(found)), nil); err != nil {
				return err
			}
		case same(found.Value("boot_id"), wait):
			if err := u.ctx.Stage("uninstall_offline", "waiting_user", map[string]any{"reboot_manually": true}); err != nil {
				return err
			}
		default:
			state, err := u.layoutState()
			if err != nil {
				return err
			}
			if state == "before" {
				// an explicit retry of a native removal whose maintenance boot did not run may stage it again
				if u.resumeGrowth && mapOf(u.r["plan"])["wipe"] != true && nativeProfile(u.r) {
					retryBefore = true
					device = found
					break
				}
				return fault.New(fault.Recovery, "Android returned before offline removal completed. Keep backups and export diagnostics. / Android 已返回但离线卸载未完成，请保留备份并导出诊断。")
			}
			device = found
		}
		if device != nil {
			break
		}
		if err := u.s.run.sleep(3 * time.Second); err != nil {
			return err
		}
	}
	// no restart is expected during the final checks and boot cleanup: a failure here is reported
	if retryBefore {
		retried, err := u.retryNativeRemoval(device)
		if err != nil {
			return err
		}
		if retried {
			return u.run()
		}
		return fault.New(fault.Recovery, "Uninstall layout changed before retry / 重试前卸载布局已变化，请重新核对")
	}
	growth := u.growth()
	if plan.Truthy(u.r["uninstall_android_growth_attempted"]) {
		booted, err := growth.restore(device)
		if err != nil {
			return err
		}
		if booted {
			// Android still runs the maintenance boot (its own boot already restored): restart once more
			u.r["uninstall_wait_boot_id"] = device.Value("boot_id")
			if err := u.ctx.Store.Save(u.r); err != nil {
				return err
			}
			if err := u.ctx.Stage("uninstall_offline", "waiting_device", map[string]any{"reboot_manually": false}); err != nil {
				return err
			}
			if _, err := u.client().Call(adb.DefaultTimeout, true, "reboot"); err != nil {
				switch fault.Of(err) {
				case fault.Connection, fault.Command, fault.IO, fault.Timeout, fault.CommandTimeout:
					u.ctx.Log("Expected ADB loss returning from Android growth maintenance", "info", "uninstall")
				default:
					return err
				}
			}
			return u.run()
		}
	}
	if u.resumeGrowth {
		u.resumeGrowth = false
		delete(u.r, "uninstall_recheck")
		if strings.HasPrefix(stringValue(u.meta["action"]), "grow-") {
			again, err := u.rearmGrowth(device)
			if err != nil {
				return err
			}
			if again {
				return u.run()
			}
		}
	}
	if u.meta["action"] == "grow-android-f2fs" && !plan.Truthy(u.r["uninstall_android_growth_attempted"]) {
		volume, err := removal.Volume(u.client(), device, true)
		if err != nil {
			return err
		}
		if intField(volume.Value("mapped_bytes"))-intField(volume.Value("filesystem_bytes")) > 4<<20 {
			if volume, err = removal.InspectAndroidGrowth(u.client(), device, volume, "dm"); err != nil {
				return err
			}
			if err := removal.PreservationEligible(device, volume, "grow-android-f2fs"); err != nil {
				return err
			}
			if !same(volume.Value("uuid"), mapOf(u.meta["volume"])["uuid"]) {
				return fault.New(fault.Recovery, "Android filesystem identity changed / Android 文件系统身份已变化")
			}
			if err := growth.stage(device, volume); err != nil {
				return err
			}
			return u.run()
		}
	}
	return u.finish(device)
}

func (u *uninstaller) growth() growthWorker {
	return growthWorker{ctx: u.ctx, client: u.client(), operation: "uninstall", meta: u.meta, layout: u.layoutState}
}

// recoverArm recovers an interrupted boot staging by exact readback; a completed GPT edit is never
// replayed.
func (u *uninstaller) recoverArm() (map[string]any, error) {
	r := u.r
	native := nativeProfile(r)
	if native {
		// a native write that started has its own receipt: the planned maintenance boot it wrote
		saved := mapOf(r["device"])
		receipt, err := nativeReceipt(u.ctx, stringValue(saved["serial"]), stringValue(saved["slot"]), "uninstall/native",
			filepath.Join(u.folder, "boot-uninstall.img"))
		if err != nil {
			return nil, err
		}
		if receipt != nil {
			planned, _ := receipt.Value("planned").(*omap.Map)
			if planned == nil {
				return nil, fault.MissingKey("planned")
			}
			r["uninstall_boot_sha256"] = planned.Value("boot")
		}
	}
	bootSHA, _ := r["uninstall_boot_sha256"].(string)
	if _, err := os.Stat(filepath.Join(u.folder, "trial.bin")); err != nil || !regexp.MustCompile(`^[a-f0-9]{64}$`).MatchString(bootSHA) {
		return nil, fault.New(fault.Recovery, "Uninstall staging was interrupted without sufficient readback evidence / 卸载准备中断且回读证据不足，请保留备份恢复")
	}
	if _, err := os.Stat(filepath.Join(u.ctx.Directory(), "backup", "misc.bin")); err != nil {
		return nil, fault.New(fault.Recovery, "Uninstall staging was interrupted without sufficient readback evidence / 卸载准备中断且回读证据不足，请保留备份恢复")
	}
	device, err := u.waitReady()
	if err != nil {
		return nil, err
	}
	state, err := u.layoutState()
	if err != nil {
		return nil, err
	}
	if state == "before" {
		c := u.client()
		slot := strings.TrimPrefix(stringValue(device.Value("slot")), "_")
		other := map[string]string{"a": "b", "b": "a"}[slot]
		misc, _ := os.ReadFile(filepath.Join(u.ctx.Directory(), "backup", "misc.bin"))
		trial, _ := os.ReadFile(filepath.Join(u.folder, "trial.bin"))
		sums := map[string]any{}
		raw, _ := os.ReadFile(filepath.Join(u.ctx.Directory(), "backup", "checksums.json"))
		json.Unmarshal(raw, &sums)
		if len(misc) < 2080 || sha(misc) != sums["misc.bin"] || sha(trial) != r["uninstall_trial_sha256"] {
			return nil, fault.New(fault.Recovery, "Interrupted uninstall backups are damaged / 中断卸载的备份损坏")
		}
		original := misc[2048:2080]
		bc, err := c.Read("dd if=/dev/block/by-name/misc bs=1 skip=2048 count=32 2>/dev/null", -1)
		if err != nil {
			return nil, err
		}
		first := func(path string) (string, error) {
			out, err := u.shell("sha256sum "+path, adb.DefaultTimeout)
			if err != nil {
				return "", err
			}
			fields := pystr.Split(out)
			if len(fields) == 0 {
				return "", fault.New(fault.OutOfRange, "list index out of range")
			}
			return fields[0], nil
		}
		active, err := first("/dev/block/by-name/boot_" + slot)
		if err != nil {
			return nil, err
		}
		target, err := first("/dev/block/by-name/boot_" + other)
		if err != nil {
			return nil, err
		}
		if active != r["uninstall_android_sha256"] || !regexp.MustCompile(`^[a-f0-9]{64}$`).MatchString(target) {
			return nil, fault.New(fault.Recovery, "Android boot identity changed during interrupted uninstall / 中断卸载期间 Android 启动身份已变化")
		}
		if bytes.Equal(bc, original) {
			// unchanged GPT, misc and Android: only the inactive boot write is retried
			r["uninstall_retry_linux_sha256"] = target
			delete(mapOf(r["effects"]), "uninstall-arm")
			r["unsafe"] = false
			if err := u.ctx.Store.Save(r); err != nil {
				return nil, err
			}
			u.ctx.Log("Verified original GPT, misc and Android boot; retrying inactive boot staging only", "info", "recovery")
			return nil, nil
		}
		if !bytes.Equal(bc, trial) || target != bootSHA {
			return nil, fault.New(fault.Recovery, "Interrupted boot/misc readback is not recognized / 中断的 boot/misc 回读不符合已保存记录，请保留备份恢复")
		}
		if native {
			read := func(command string) ([]byte, error) { return c.Read(command, -1) }
			shell := func(command string) (string, error) { return u.shell(command, adb.DefaultTimeout) }
			if _, err := boot.NativeInspectRoute(read, shell, other); err != nil {
				return nil, err
			}
		}
	}
	entry := map[string]any{"state": "done", "time": txn.Now(), "result": "verified by recovery readback"}
	mapOf(r["effects"])["uninstall-arm"] = entry
	completed, _ := r["completed"].([]any)
	listed := false
	for _, name := range completed {
		listed = listed || name == "uninstall-arm"
	}
	if !listed {
		r["completed"] = append(completed, "uninstall-arm")
	}
	r["unsafe"] = false
	r["uninstall_armed"] = true
	return entry, u.ctx.Store.Save(r)
}

// finish verifies Android after the removal: userdata restored to the planned size, its filesystem
// filling it, the reset request consumed, and the default boot selection back on Android.
func (u *uninstaller) finish(device probe.Device) error {
	r, meta := u.r, u.meta
	if err := u.ctx.Stage("verify_android", "running", nil); err != nil {
		return err
	}
	userdata := intField(device.Value("userdata_bytes"))
	if device.Value("existing") == true || userdata != intField(mapOf(r["plan"])["android_bytes"]) {
		return fault.New(fault.Recovery, "Android partition capacity was not restored / Android 分区容量未恢复")
	}
	preserving := strings.HasPrefix(stringValue(meta["action"]), "grow-")
	volume, err := removal.Volume(u.client(), device, preserving)
	if err != nil {
		return err
	}
	expected := userdata - intField(mapOf(meta["volume"])["mapping_overhead"])
	check := omap.New()
	for _, k := range volume.Keys() {
		if k != "uuid" {
			check.Set(k, volume.Value(k))
		}
	}
	check.Set("expected_mapped_bytes", expected)
	r["android_capacity_check"] = plain(check)
	text, _ := json.Marshal(check)
	u.ctx.Log(string(text), "info", "capacity")
	if preserving {
		action := stringValue(meta["action"])
		if action == "grow-android-f2fs" {
			if volume, err = removal.InspectAndroidGrowth(u.client(), device, volume, "dm"); err != nil {
				return err
			}
		}
		if err := removal.PreservationEligible(device, volume, action); err != nil {
			return err
		}
		baseline := mapOf(meta["volume"])
		if current, present := r["uninstall_current_volume"]; present {
			baseline = mapOf(current)
		}
		if !same(volume.Value("uuid"), baseline["uuid"]) {
			return fault.New(fault.Recovery, "Preserved Android filesystem identity differs / 保留的 Android 文件系统身份不符")
		}
		if intField(volume.Value("mapped_bytes"))-intField(volume.Value("filesystem_bytes")) > 4<<20 {
			r["uninstall_growth_pending"] = true
			if err := u.ctx.Store.Save(r); err != nil {
				return err
			}
			if action == "grow-android-f2fs" && plan.Truthy(r["uninstall_android_growth_attempted"]) {
				details, err := u.growth().report()
				if err != nil {
					return err
				}
				runes := []rune(details)
				return fault.New(fault.Recovery, "Android pre-mount F2FS growth did not complete; data was not formatted. / Android 挂载前 F2FS 扩容未完成，未格式化数据。请查看扩容日志: %s", string(runes[max(0, len(runes)-3000):]))
			}
			return fault.New(fault.Recovery, "Offline data growth is incomplete. Retry resumes checks/growth only; it never formats. / 离线 data 扩容尚未完成。重试仅继续检查与扩容，不会格式化。")
		}
	}
	mapped, size := intField(volume.Value("mapped_bytes")), intField(volume.Value("filesystem_bytes"))
	if mapped-expected > 4<<20 || expected-mapped > 4<<20 || !(expected-(4<<20) <= size && size <= expected) {
		return fault.New(fault.Recovery, "Android filesystem has not reached the restored allocation / Android 文件系统尚未达到恢复后的分配容量: %d != %d bytes", size, expected)
	}
	// the request must have been consumed by stock recovery, not just a GPT enlargement followed by a boot
	// of the previous smaller filesystem
	bcb, err := u.client().Read("dd if=/dev/block/by-name/misc bs=2048 count=1 2>/dev/null", -1)
	if err != nil {
		return err
	}
	if _, err := removal.UninstallBCB(bcb); err != nil {
		return err
	}
	if err := u.finishBoot(device, bcb); err != nil {
		return err
	}
	r["uninstall_growth_pending"] = false
	remote := "/data/local/tmp/openwrt-uninstall-" + stringValue(r["id"])
	// fixed file names in this removal's own staging folders; userdata is never removed recursively
	if err := u.growth().cleanup(); err != nil {
		switch fault.Of(err) {
		case fault.IO, fault.Connection, fault.Command, fault.Timeout:
			u.ctx.Log("Uninstall verified; temporary staging cleanup can be retried: "+err.Error(), "warning", "cleanup")
		default:
			return err
		}
	} else if _, err := u.shell("rm -f "+remote+"/boot.img "+remote+"/trial.bin "+remote+"/before-boot.img "+remote+"/before-bc "+
		remote+"-finish/android-bc "+remote+"-grow/before-bc "+remote+"-grow/trial-bc; rmdir "+
		remote+" "+remote+"-finish "+remote+"-grow 2>/dev/null || true", adb.DefaultTimeout); err != nil {
		switch fault.Of(err) {
		case fault.IO, fault.Connection, fault.Command, fault.Timeout:
			u.ctx.Log("Uninstall verified; temporary staging cleanup can be retried: "+err.Error(), "warning", "cleanup")
		default:
			return err
		}
	}
	decided := mapOf(r["plan"])
	r["result"] = map[string]any{"uninstalled": true, "filesystem_bytes": size, "android_bytes": userdata,
		"reclaimed_bytes": decided["reclaimed_bytes"], "released_bytes": decided["openwrt_bytes"],
		"backup_directory": filepath.Join(u.ctx.Directory(), "backup"), "url": "", "temporary": false,
		"prior_data_identity_changed": plan.Truthy(r["uninstall_identity_changed"])}
	return u.ctx.Stage("complete", "completed", nil)
}

// finishBoot verifies, or finishes, only the inactive boot and the default selection after Android is
// back: Android's boot copied to the other slot and misc selecting Android.
func (u *uninstaller) finishBoot(device probe.Device, bcb []byte) error {
	c := u.client()
	r := u.r
	slot := strings.TrimPrefix(stringValue(device.Value("slot")), "_")
	other := map[string]string{"a": "b", "b": "a"}[slot]
	bc, err := c.Read("dd if=/dev/block/by-name/misc bs=1 skip=2048 count=32 2>/dev/null", -1)
	if err != nil {
		return err
	}
	current, opposite := 12, 14
	if slot == "b" {
		current, opposite = 14, 12
	}
	if len(bc) != 32 || !bytes.Equal(bc[4:8], []byte("BCAB")) || bc[8] != 1 || bc[9]&7 != 2 ||
		crc32.ChecksumIEEE(bc[:28]) != binary.LittleEndian.Uint32(bc[28:]) || bc[current]&0x80 == 0 || bc[13]&1 != 0 || bc[15]&1 != 0 {
		return fault.New(fault.Recovery, "Android boot control is not healthy / Android 启动控制尚未就绪")
	}
	desired := append([]byte(nil), bc...)
	copy(desired, "_"+slot+"\x00\x00")
	if bc[opposite]&15 > bc[current]&15 && ((bc[opposite]>>4)&7 > 1 || bc[opposite]&0x80 != 0) {
		return fault.New(fault.Recovery, "Another Android slot update is pending / 另一 Android 槽位存在待执行更新，请先处理")
	}
	desired[12], desired[14] = 0x9f, 0x1e
	if slot == "b" {
		desired[12], desired[14] = 0x1e, 0x9f
	}
	binary.LittleEndian.PutUint32(desired[28:], crc32.ChecksumIEEE(desired[:28]))
	out, err := u.shell("sha256sum /dev/block/by-name/boot_"+slot+" /dev/block/by-name/boot_"+other, adb.DefaultTimeout)
	if err != nil {
		return err
	}
	rows := pystr.SplitLines(out)
	hexDigest := regexp.MustCompile(`^[a-f0-9]{64}$`)
	if len(rows) != 2 {
		return fault.New(fault.Recovery, "Cannot verify restored Android boot")
	}
	var hashes []string
	for _, row := range rows {
		fields := pystr.Split(row)
		if len(fields) == 0 || !hexDigest.MatchString(fields[0]) {
			return fault.New(fault.Recovery, "Cannot verify restored Android boot")
		}
		hashes = append(hashes, fields[0])
	}
	source, target := hashes[0], hashes[1]
	if source != r["uninstall_android_sha256"] {
		// Magisk restored after a reset legitimately changes Android's boot: back that working image up
		// before copying it to the other slot
		backupDir := filepath.Join(u.ctx.Directory(), "backup")
		postReset := filepath.Join(backupDir, "boot-android-after-reset.bin")
		b := newBackup(u.ctx, c)
		err := b.Partition("boot_"+slot, postReset)
		b.Cleanup()
		if err != nil {
			return err
		}
		checksums := map[string]any{}
		raw, _ := os.ReadFile(filepath.Join(backupDir, "checksums.json"))
		json.Unmarshal(raw, &checksums)
		data, err := os.ReadFile(postReset)
		if err != nil {
			return err
		}
		checksums[filepath.Base(postReset)] = sha(data)
		if err := txn.AtomicJSON(filepath.Join(backupDir, "checksums.json"), checksums); err != nil {
			return err
		}
	}
	normalized := bcb
	if bcb != nil {
		if normalized, err = removal.UninstallBCB(bcb); err != nil {
			return err
		}
	}
	if nativeProfile(r) {
		// the inactive slot's vendor_boot, init_boot and dtbo become the working Android's again
		if err := restoreAndroidCompanions(u.ctx, c, device); err != nil {
			return err
		}
	}
	if source == target && bytes.Equal(bc, desired) && bytes.Equal(bcb, normalized) {
		if entry := mapOf(mapOf(r["effects"])["uninstall-final-boot"]); len(entry) > 0 {
			entry["state"], entry["result"] = "done", "verified by readback"
			r["unsafe"] = false
			return u.ctx.Store.Save(r)
		}
		return nil
	}
	if err := u.ctx.Stage("uninstall_restore_boot", "running", nil); err != nil {
		return err
	}
	remote := "/data/local/tmp/openwrt-uninstall-" + stringValue(r["id"]) + "-finish"
	if _, err := u.shell("umask 077; mkdir -p "+remote+"; chown 2000:2000 "+remote+"; chmod 700 "+remote, adb.DefaultTimeout); err != nil {
		return err
	}
	local := filepath.Join(u.folder, "android-final-bc")
	if err := os.WriteFile(local, desired, 0o600); err != nil {
		return err
	}
	if err := pushChunks(u.ctx, c, local, remote+"/android-bc"); err != nil {
		return err
	}
	if len(mapOf(mapOf(r["effects"])["uninstall-final-boot"])) > 0 {
		delete(mapOf(r["effects"]), "uninstall-final-boot")
		u.ctx.Log("Retrying verified inactive Android boot restoration; no partition/reset replay", "info", "recovery")
	}
	guard, update := "", ""
	if bcb != nil {
		if guard, update, err = removal.BCBHandoff(bcb, normalized); err != nil {
			return err
		}
	}
	script := "set -eu; set -o pipefail; [ \"$(getprop ro.boot.slot_suffix)\" = \"_" + slot + "\" ]; " + guard +
		`[ "$(sha256sum /dev/block/by-name/boot_` + slot + ` | cut -d" " -f1)" = ` + source + ` ]; ` +
		"dd if=/dev/block/by-name/boot_" + slot + " of=/dev/block/by-name/boot_" + other + " bs=1048576 conv=fsync; " +
		`[ "$(sha256sum /dev/block/by-name/boot_` + other + ` | cut -d" " -f1)" = ` + source + ` ]; ` + update +
		"dd if=" + remote + "/android-bc of=/dev/block/by-name/misc bs=1 seek=2048 count=32 conv=notrunc,fsync; " +
		`[ "$(dd if=/dev/block/by-name/misc bs=1 skip=2048 count=32 | sha256sum | cut -d" " -f1)" = ` + sumOf(desired) + ` ]`
	_, err = u.ctx.Effect("uninstall-final-boot", false, func() (any, error) { return u.shell(script, noTimeout) })
	return err
}

// rearmGrowth is Uninstaller.rearm_growth: an explicit retry re-arms only the same pending growth (the
// layout already restored). A complete current filesystem needs only the final checks.
func (u *uninstaller) rearmGrowth(device probe.Device) (bool, error) {
	c, r, meta := u.client(), u.r, u.meta
	action := stringValue(meta["action"])
	state, err := u.layoutState()
	if err != nil {
		return false, err
	}
	if !strings.HasPrefix(action, "grow-") || state != "after" {
		return false, fault.New(fault.Recovery, "No verified pending growth / 没有可复核的待完成扩容")
	}
	volume, err := removal.Volume(c, device, true)
	if err != nil {
		return false, err
	}
	if action == "grow-android-f2fs" {
		if volume, err = removal.InspectAndroidGrowth(c, device, volume, "dm"); err != nil {
			return false, err
		}
	}
	if err := removal.PreservationEligible(device, volume, action); err != nil {
		return false, err
	}
	baseline := mapOf(meta["volume"])
	if current, present := r["uninstall_current_volume"]; present {
		baseline = mapOf(current)
	}
	android := intField(mapOf(r["plan"])["android_bytes"])
	if !same(volume.Value("uuid"), baseline["uuid"]) {
		// the GPT removal is complete: a new Android filesystem is checked as it is, never against an old
		// checkpoint forever; a short F2FS gets stock Android's worker for its live identity
		if intField(volume.Value("filesystem_bytes")) < android-(4<<20) && action != "grow-android-f2fs" {
			return false, fault.New(fault.Recovery, "Current Android filesystem needs a new offline growth plan / 当前 Android 文件系统需要重新生成离线扩容计划")
		}
		r["uninstall_identity_changed"] = true
		u.ctx.Log("Android filesystem identity differs from the old checkpoint; verifying the current filesystem. Earlier data preservation cannot be confirmed. / Android 文件系统与旧检查点不同，按当前文件系统继续核验，无法确认此前的数据保留情况。", "warning", "uninstall")
	}
	r["uninstall_current_volume"] = plain(volume)
	if err := u.ctx.Store.Save(r); err != nil {
		return false, err
	}
	if intField(volume.Value("filesystem_bytes")) >= android-(4<<20) {
		r["uninstall_growth_pending"] = false
		return false, u.ctx.Store.Save(r)
	}
	if action == "grow-android-f2fs" {
		return true, u.growth().stage(device, volume)
	}
	if action != "grow-"+stringValue(volume.Value("filesystem")) {
		return false, fault.New(fault.Recovery, "Current filesystem requires different growth tools / 当前文件系统需要不同的扩容工具")
	}
	slot := strings.TrimPrefix(stringValue(device.Value("slot")), "_")
	other := map[string]string{"a": "b", "b": "a"}[slot]
	out, err := u.shell("sha256sum /dev/block/by-name/boot_"+slot+" /dev/block/by-name/boot_"+other, adb.DefaultTimeout)
	if err != nil {
		return false, err
	}
	rows := pystr.SplitLines(out)
	expected := [2]any{r["uninstall_android_sha256"], r["uninstall_boot_sha256"]}
	identity := len(rows) == 2
	for i := 0; identity && i < 2; i++ {
		fields := pystr.Split(rows[i])
		identity = len(fields) > 0 && fields[0] == expected[i]
	}
	if !identity {
		return false, fault.New(fault.Recovery, "Pending growth boot identity differs / 待完成扩容的启动镜像身份不符")
	}
	current, err := c.Read("dd if=/dev/block/by-name/misc bs=1 skip=2048 count=32 2>/dev/null", -1)
	if err != nil {
		return false, err
	}
	effects := mapOf(r["effects"])
	effect := mapOf(effects["uninstall-grow-rearm"])
	savedTrial, _ := hex.DecodeString(stringValue(r["uninstall_growth_trial"]))
	var before, trial []byte
	if len(effect) > 0 && (effect["state"] != "done" || bytes.Equal(current, savedTrial)) {
		before, _ = hex.DecodeString(stringValue(r["uninstall_growth_before_bc"]))
		trial = savedTrial
		if bytes.Equal(current, trial) {
			effect["state"], effect["result"] = "done", "verified by readback"
			r["unsafe"] = false
		} else if !bytes.Equal(current, before) {
			return false, fault.New(fault.Recovery, "Unconfirmed growth boot control; keep backups / 扩容启动控制写入尚未确认，请保留备份恢复")
		} else {
			delete(effects, "uninstall-grow-rearm")
			r["unsafe"] = false
			if err := u.ctx.Store.Save(r); err != nil {
				return false, err
			}
		}
	} else {
		before = current
		if trial, err = boot.TrialControl(before, slot); err != nil {
			return false, err
		}
		r["uninstall_growth_before_bc"], r["uninstall_growth_trial"] = hex.EncodeToString(before), hex.EncodeToString(trial)
		delete(effects, "uninstall-grow-rearm")
		if err := u.ctx.Store.Save(r); err != nil {
			return false, err
		}
	}
	if !bytes.Equal(current, trial) {
		remote := "/data/local/tmp/openwrt-uninstall-" + stringValue(r["id"]) + "-grow"
		if _, err := u.shell("umask 077; mkdir -p "+remote+"; chown 2000:2000 "+remote+"; chmod 700 "+remote, adb.DefaultTimeout); err != nil {
			return false, err
		}
		for _, f := range []struct {
			name string
			data []byte
		}{{"before-bc", before}, {"trial-bc", trial}} {
			local := filepath.Join(u.folder, "grow-"+f.name)
			if err := os.WriteFile(local, f.data, 0o600); err != nil {
				return false, err
			}
			if err := pushChunks(u.ctx, c, local, remote+"/"+f.name); err != nil {
				return false, err
			}
		}
		script := "set -eu; set -o pipefail; [ \"$(getprop ro.boot.slot_suffix)\" = _" + slot + " ]; " +
			`[ "$(sha256sum /dev/block/by-name/boot_` + slot + ` | cut -d" " -f1)" = ` + stringValue(expected[0]) + ` ]; ` +
			`[ "$(sha256sum /dev/block/by-name/boot_` + other + ` | cut -d" " -f1)" = ` + stringValue(expected[1]) + ` ]; ` +
			`[ "$(dd if=/dev/block/by-name/misc bs=1 skip=2048 count=32 | sha256sum | cut -d" " -f1)" = ` + sumOf(before) + ` ]; ` +
			"if dd if=" + remote + "/trial-bc of=/dev/block/by-name/misc bs=1 seek=2048 count=32 conv=notrunc,fsync && " +
			`[ "$(dd if=/dev/block/by-name/misc bs=1 skip=2048 count=32 | sha256sum | cut -d" " -f1)" = ` + sumOf(trial) + ` ]; then :; ` +
			"else dd if=" + remote + "/before-bc of=/dev/block/by-name/misc bs=1 seek=2048 count=32 conv=notrunc,fsync; exit 1; fi"
		if _, err := u.ctx.Effect("uninstall-grow-rearm", false, func() (any, error) { return u.shell(script, noTimeout) }); err != nil {
			return false, err
		}
	}
	r["uninstall_wait_boot_id"] = device.Value("boot_id")
	if err := u.ctx.Stage("uninstall_offline", "waiting_device", map[string]any{"reboot_manually": false}); err != nil {
		return false, err
	}
	if _, err := c.Call(adb.DefaultTimeout, true, "reboot"); err != nil {
		switch fault.Of(err) {
		case fault.Connection, fault.Command, fault.IO, fault.CommandTimeout:
			u.ctx.Log("Expected reconnect after resuming verified offline growth", "info", "uninstall")
		default:
			return false, err
		}
	}
	return true, nil
}
