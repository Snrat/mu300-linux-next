package service

import (
	"bytes"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"path"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gpt"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/plan"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/probe"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pystr"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/removal"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// planExpand is the expand branch of the plan command (expand_space.prepare and persist). When Android
// data cannot follow, the answer asks for an explicit erase-data confirmation (reset_confirmation yes
// with the reset_token).
func (s *Service) planExpand(params, choices map[string]any, device probe.Device, client *adb.Client,
	approval *omap.Map) (any, error) {
	serial, _ := device.Value("serial").(string)
	expected := s.expandReset
	prepared, err := removal.PrepareExpand(removal.Request{Client: client, Device: device, Package: s.Package,
		Authorize: func(fingerprint string) bool {
			return expected != nil && params["reset_confirmation"] == "yes" && params["reset_token"] == expected.token &&
				fingerprint == expected.fingerprint
		}})
	if unavailable, ok := removal.IsPreservationUnavailable(err); ok {
		token := urlsafeToken(24)
		s.expandReset = &resetPrompt{token, unavailable.Fingerprint}
		runes := []rune(serial)
		return omap.Of("confirmation_required", "format_android", "operation", "expand", "reason", unavailable.Reason,
			"reset_token", token, "model", device.Value("model"), "serial_hint", string(runes[max(0, len(runes)-4):])), nil
	}
	if err != nil {
		return nil, err
	}
	s.expandReset = nil
	record, err := s.Store.Create(s.Package, device, choices, prepared.Plan)
	if err != nil {
		return nil, err
	}
	if approval != nil {
		record.Data["model_override"] = approval
	}
	directory, _ := s.Store.Directory(record.ID)
	record.Data["data_directory"] = directory
	record.Data["secrets"] = map[string]any{"wifi_key": HotspotKey()}
	if err := s.Store.Save(record); err != nil {
		return nil, err
	}
	folder := filepath.Join(directory, "expand")
	if err := os.MkdirAll(folder, 0o700); err != nil {
		return nil, err
	}
	checksums := omap.New()
	for _, f := range prepared.Files {
		if err := os.WriteFile(filepath.Join(folder, f.Name), f.Data, 0o600); err != nil {
			return nil, err
		}
		checksums.Set(f.Name, sha(f.Data))
	}
	prepared.Metadata.Set("checksums", checksums)
	record.Data["expand"] = plain(prepared.Metadata)
	if err := s.Store.Save(record); err != nil {
		return nil, err
	}
	return txn.Public(record), nil
}

// formatRequired is FormatRequired: the expansion paused for a separately reviewed reset decision.
func formatRequired() error { return fault.New(fault.FormatRequired, "") }

// expander is expand_space.Expander.
type expander struct {
	s      *Service
	ctx    *txn.Context
	r      *txn.Record
	meta   map[string]any
	folder string
	files  map[string][]byte
}

func (s *Service) newExpander(ctx *txn.Context) (*expander, error) {
	r := ctx.Record
	x := &expander{s: s, ctx: ctx, r: r, meta: mapOf(r.Data["expand"]), folder: filepath.Join(ctx.Directory(), "expand"),
		files: map[string][]byte{}}
	m, decided := x.meta, mapOf(r.Data["plan"])
	action := stringValue(m["action"])
	_, wipeBool := decided["wipe"].(bool)
	_, resetBool := m["reset_authorized"].(bool)
	if intField(m["version"]) != 1 || m["version"] == nil || mapOf(r.Data["choices"])["method"] != "expand" || decided["method"] != "expand" ||
		action != "reset" && action != "grow-android-f2fs" && action != "grow-online-ext4" || !wipeBool || !resetBool {
		return nil, fault.New(fault.Recovery, "Invalid expansion record / 扩容记录无效")
	}
	checksums := mapOf(m["checksums"])
	for _, name := range snapshotNames {
		data, err := os.ReadFile(filepath.Join(x.folder, name))
		if err != nil || len(data) == 0 || len(data) > 2<<20 || sha(data) != checksums[name] {
			return nil, fault.New(fault.Recovery, "Expansion GPT backup is missing or damaged / 扩容 GPT 备份缺失或损坏")
		}
		x.files[name] = data
	}
	total := intField(m["total"])
	calculated, data, err := removal.GrowLayout(x.files["before-first"], x.files["before-last"], total, intField(decided["android_bytes"]))
	if err != nil {
		return nil, err
	}
	if !bytes.Equal(calculated[0], x.files["after-first"]) || !bytes.Equal(calculated[1], x.files["after-last"]) ||
		data.Start != intField(m["userdata_start"]) {
		return nil, fault.New(fault.Recovery, "Expansion record changes more than userdata / 扩容记录包含 userdata 以外的分区更改")
	}
	geometry, err := gpt.Read(x.files["before-first"], x.files["before-last"], total)
	if err != nil {
		return nil, err
	}
	original, err := geometry.Partition("userdata")
	if err != nil {
		return nil, err
	}
	oldBytes := (original.End - original.Start + 1) * 512
	overhead, isInt := m["mapping_overhead"].(json.Number)
	overheadValue, intErr := overhead.Int64()
	if intField(m["front"]) != geometry.Front || intField(m["tail"]) != geometry.Tail ||
		intField(decided["previous_android_bytes"]) != oldBytes ||
		decided["target"] != mapOf(mapOf(r.Data["device"])["storage"])["NODE"] ||
		intField(decided["reclaimed_bytes"]) != intField(decided["android_bytes"])-oldBytes ||
		!isInt || intErr != nil || !(0 <= overheadValue && overheadValue < oldBytes) ||
		!shaText.MatchString(stringValue(m["bcb_sha256"])) {
		return nil, fault.New(fault.Recovery, "Expansion record geometry differs from its GPT / 扩容记录容量或备份范围与 GPT 不符")
	}
	if m["reset_authorized"] != decided["wipe"] || m["reset_authorized"] != (action == "reset") || action != decided["data_action"] {
		return nil, fault.New(fault.Recovery, "Expansion data choice differs from its reviewed plan / 扩容数据处理方式与确认计划不一致")
	}
	return x, nil
}

func (x *expander) client() *adb.Client { return x.s.run.client }

func (x *expander) shell(script string, timeout time.Duration) (string, error) {
	return x.client().Shell(script, true, timeout)
}

func (x *expander) ready() (probe.Device, error) {
	e := &x.s.run
	r := x.r
	serial := stringValue(mapOf(r.Data["device"])["serial"])
	root := stringValue(mapOf(r.Data["package"])["path"])
	if e.client == nil || e.client.Serial != serial {
		client, err := x.s.Client(root)
		if err != nil {
			return nil, err
		}
		e.client = client.For(serial)
		e.client.Log = func(line string) { x.ctx.Log(line, "debug", "transport") }
	}
	device, err := probe.Probe(e.client, probe.Package{Path: root, Profile: stringValue(mapOf(r.Data["package"])["profile"])},
		serial, "expand", false)
	if err != nil {
		return nil, err
	}
	if device.Value("readiness") != "ready" {
		return device, nil
	}
	if err := requireApproval(r, device); err != nil {
		return nil, err
	}
	if err := x.s.prepareTransport(x.ctx, device); err != nil {
		return nil, err
	}
	inventory, _ := device.Value("storage").(storage.Inventory)
	saved := mapOf(r.Data["device"])
	if !same(device.Value("cid"), saved["cid"]) || !same(device.Value("slot"), saved["slot"]) ||
		inventory.String("NODE") != stringValue(mapOf(saved["storage"])["NODE"]) ||
		inventory.Int("DISK_SIZE") != intField(x.meta["total"]) || inventory.Int("START") != intField(x.meta["userdata_start"]) {
		return nil, fault.New(fault.Recovery, "Expansion device or userdata identity changed / 扩容设备、Android 槽位或 userdata 身份发生变化")
	}
	return device, nil
}

func (x *expander) disk() string {
	disk, _ := storage.DiskNode(stringValue(mapOf(mapOf(x.r.Data["device"])["storage"])["NODE"]))
	return disk
}

func (x *expander) layoutState() (string, error) {
	m := x.meta
	front, tail, total := intField(m["front"]), intField(m["tail"]), intField(m["total"])
	first, err := x.client().Read(fmt.Sprintf("dd if=/dev/block/%s bs=512 count=%d 2>/dev/null", x.disk(), front), -1)
	if err != nil {
		return "", err
	}
	last, err := x.client().Read(fmt.Sprintf("dd if=/dev/block/%s bs=512 skip=%d count=%d 2>/dev/null", x.disk(), tail, total-tail), -1)
	if err != nil {
		return "", err
	}
	bf, bl, af, al := x.files["before-first"], x.files["before-last"], x.files["after-first"], x.files["after-last"]
	switch {
	case bytes.Equal(first, bf) && bytes.Equal(last, bl):
		return "before", nil
	case bytes.Equal(first, af) && bytes.Equal(last, al):
		return "after", nil
	case (bytes.Equal(first, bf) || bytes.Equal(first, af)) && (bytes.Equal(last, bl) || bytes.Equal(last, al)):
		return "partial", nil
	}
	return "", fault.New(fault.Recovery, "GPT changed outside this expansion; no further writes / GPT 出现本次扩容以外的变化，已停止写入")
}

func (x *expander) remote() (string, error) {
	id := stringValue(x.r.ID)
	if !regexp.MustCompile(`^[a-f0-9-]{1,80}$`).MatchString(id) {
		return "", fault.New(fault.Invalid, "Invalid expansion ID")
	}
	return "/data/local/tmp/openwrt-expand-" + id, nil
}

// backup keeps misc (whose boot message must be the reviewed one) and both GPT copies before any write.
func (x *expander) backup(device probe.Device) error {
	folder := filepath.Join(x.ctx.Directory(), "backup")
	if err := os.MkdirAll(folder, 0o700); err != nil {
		return err
	}
	if _, err := x.ctx.Effect("backup-expand", true, func() (any, error) {
		b := newBackup(x.ctx, x.client())
		err := b.Partition("misc", filepath.Join(folder, "misc.bin"))
		b.Cleanup()
		if err != nil {
			return nil, err
		}
		misc, err := os.ReadFile(filepath.Join(folder, "misc.bin"))
		if err != nil {
			return nil, err
		}
		if sha(misc[:min(2048, len(misc))]) != x.meta["bcb_sha256"] {
			return nil, fault.New(fault.Recovery, "Recovery request changed since review / 确认后恢复或升级请求发生变化，请重新检查")
		}
		if err := os.WriteFile(filepath.Join(folder, "gpt-first.bin"), x.files["before-first"], 0o600); err != nil {
			return nil, err
		}
		if err := os.WriteFile(filepath.Join(folder, "gpt-last.bin"), x.files["before-last"], 0o600); err != nil {
			return nil, err
		}
		// the record's device, its keys in the order Python keeps them
		identity, err := recordDevice(x.r, x.identityTemplate(device))
		if err != nil {
			return nil, err
		}
		if err := txn.AtomicJSON(filepath.Join(folder, "identity.json"), identity); err != nil {
			return nil, err
		}
		sums := map[string]any{}
		entries, _ := os.ReadDir(folder)
		for _, entry := range entries {
			if entry.Type().IsRegular() && entry.Name() != "checksums.json" {
				data, err := os.ReadFile(filepath.Join(folder, entry.Name()))
				if err != nil {
					return nil, err
				}
				sums[entry.Name()] = sha(data)
			}
		}
		return nil, txn.AtomicJSON(filepath.Join(folder, "checksums.json"), sums)
	}); err != nil {
		return err
	}
	sums := map[string]any{}
	raw, _ := os.ReadFile(filepath.Join(folder, "checksums.json"))
	json.Unmarshal(raw, &sums)
	for _, name := range []string{"misc.bin", "gpt-first.bin", "gpt-last.bin", "identity.json"} {
		data, err := os.ReadFile(filepath.Join(folder, name))
		if err != nil || sha(data) != sums[name] {
			return fault.New(fault.Recovery, "Expansion backup failed verification / 扩容备份校验失败")
		}
	}
	return nil
}

// ensureIdle stops while this expansion's device worker NAME may still run (a disconnected controller
// does not prove it exited).
func (x *expander) ensureIdle(name string) error {
	if name != "commit.sh" && name != "ext4.sh" {
		return fault.New(fault.Invalid, "Unknown expansion worker")
	}
	remote, err := x.remote()
	if err != nil {
		return err
	}
	orphan := ""
	if name == "ext4.sh" {
		orphan = `tr "\000" "\n" < "$p" 2>/dev/null | grep -Fxq ` + pystr.ShlexQuote(remote+"/tools/usr/sbin/resize2fs") + " && echo BUSY; "
	}
	out, err := x.shell(`for p in /proc/[0-9]*/cmdline; do [ -r "$p" ] || continue; s=$(tr "\000" "\n" < "$p" 2>/dev/null | sed -n "2p"); `+
		`[ "$s" != `+pystr.ShlexQuote(remote+"/"+name)+` ] || echo BUSY; `+orphan+"done; true", adb.DefaultTimeout)
	if err != nil {
		return err
	}
	for _, line := range pystr.SplitLines(pystr.Strip(out)) {
		if line == "BUSY" {
			return fault.New(fault.Recovery, "Expansion worker is still active; reconnect to check again / 扩容写入仍在执行，请稍后重新检查")
		}
	}
	return nil
}

func (x *expander) push(local, remote string, timeout time.Duration) error {
	_, err := x.client().Call(timeout, true, "push", local, remote)
	return err
}

// commitGPT writes the grown table through a device worker that accepts only the two exact copies; an
// interrupted write is completed forward, never reconstructed.
func (x *expander) commitGPT(device probe.Device) error {
	c, m, r := x.client(), x.meta, x.r
	remote, err := x.remote()
	if err != nil {
		return err
	}
	if err := x.ensureIdle("commit.sh"); err != nil {
		return err
	}
	state, err := x.layoutState()
	if err != nil {
		return err
	}
	if state == "after" {
		r.Effects["expand-gpt"] = &txn.Effect{State: "done", Time: txn.Now(), Result: "GPT verified by readback"}
		r.Data["expand_committed"], r.Unsafe = true, false
		return x.ctx.Store.Save(r)
	}
	if err := x.ctx.Stage("expand_prepare", "running", nil); err != nil {
		return err
	}
	if err := x.backup(device); err != nil {
		return err
	}
	if _, err := c.Shell("umask 077; mkdir -p "+remote, false, adb.DefaultTimeout); err != nil {
		return err
	}
	for _, name := range snapshotNames {
		if err := x.push(filepath.Join(x.folder, name), remote+"/"+name, 30*time.Second); err != nil {
			return err
		}
	}
	checksums := mapOf(m["checksums"])
	var sums strings.Builder
	for _, name := range snapshotNames {
		sums.WriteString(stringValue(checksums[name]) + "  " + name + "\n")
	}
	if err := os.WriteFile(filepath.Join(x.folder, "SHA256SUMS"), []byte(sums.String()), 0o600); err != nil {
		return err
	}
	if err := x.push(filepath.Join(x.folder, "SHA256SUMS"), remote+"/SHA256SUMS", 30*time.Second); err != nil {
		return err
	}
	source, err := os.ReadFile(filepath.Join(stringValue(mapOf(r.Data["package"])["path"]), "desktop", "storage-lib.sh"))
	if err != nil {
		return err
	}
	library, err := storage.Library(string(source))
	if err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(x.folder, "storage.sh"), []byte(library), 0o600); err != nil {
		return err
	}
	if err := x.push(filepath.Join(x.folder, "storage.sh"), remote+"/storage.sh", 30*time.Second); err != nil {
		return err
	}
	disk := "/dev/block/" + x.disk()
	front, tail, total := intField(m["front"]), intField(m["tail"]), intField(m["total"])
	saved := mapOf(r.Data["device"])
	script := fmt.Sprintf(`#!/system/bin/sh
set -eu
set -o pipefail
cd %[1]s
sha256sum -c SHA256SUMS
. ./storage.sh
[ "$(getprop ro.boot.slot_suffix)" = "%[2]s" ]
[ "$(openwrt_storage_identity %[3]s)" = "%[4]s" ]
[ "$(cat /sys/class/block/%[3]s/size)" = %[5]d ]
snapshot() {
 dd if=%[6]s of=check-first bs=512 count=%[7]d 2>/dev/null
 dd if=%[6]s of=check-last bs=512 skip=%[8]d count=%[9]d 2>/dev/null
}
snapshot
{ cmp -s check-first before-first || cmp -s check-first after-first; }
{ cmp -s check-last before-last || cmp -s check-last after-last; }
# userdata only grows. The mounted Android kernel keeps its old partition
# boundary until reboot; never request BLKRRPART or resize a mounted F2FS here.
dd if=after-last of=%[6]s bs=512 seek=%[8]d conv=notrunc,fsync
dd if=%[6]s of=check-last bs=512 skip=%[8]d count=%[9]d 2>/dev/null
cmp -s check-last after-last
dd if=after-first of=%[6]s bs=512 conv=notrunc,fsync
snapshot
cmp -s check-first after-first
cmp -s check-last after-last
echo EXPAND-GPT-VERIFIED
`, remote, stringValue(saved["slot"]), x.disk(), stringValue(saved["cid"]), total, disk, front, tail, total-tail)
	worker := filepath.Join(x.folder, "commit.sh")
	if err := os.WriteFile(worker, []byte(script), 0o600); err != nil {
		return err
	}
	if err := x.push(worker, remote+"/commit.sh", 30*time.Second); err != nil {
		return err
	}
	_, err = x.ctx.Effect("expand-gpt", true, func() (any, error) {
		out, err := x.shell("sh "+remote+"/commit.sh", 120*time.Second)
		if err != nil {
			return nil, err
		}
		verified := false
		for _, line := range pystr.SplitLines(out) {
			verified = verified || line == "EXPAND-GPT-VERIFIED"
		}
		if state, err := x.layoutState(); err != nil {
			return nil, err
		} else if !verified || state != "after" {
			return nil, fault.New(fault.Recovery, "Expansion GPT write is not verified / 扩容 GPT 写入尚未校验完成")
		}
		r.Data["expand_committed"] = true
		return nil, x.ctx.Store.Save(r)
	})
	return err
}

func (x *expander) readBCB() ([]byte, error) {
	return x.client().Read("dd if=/dev/block/by-name/misc bs=2048 count=1 2>/dev/null", -1)
}

// reboot restarts Android into the grown table (a superseded one-shot bootloader command cleared first).
func (x *expander) reboot(device probe.Device) error {
	c, r := x.client(), x.r
	if !plan.Truthy(r.Data["expand_reset_armed"]) {
		bcb, err := x.readBCB()
		if err != nil {
			return err
		}
		normal, err := removal.UninstallBCB(bcb)
		if err != nil {
			return err
		}
		if !bytes.Equal(normal, bcb) {
			remote, err := x.remote()
			if err != nil {
				return err
			}
			if _, err := c.Shell("umask 077; mkdir -p "+remote, false, adb.DefaultTimeout); err != nil {
				return err
			}
			local := filepath.Join(x.folder, "normal-bcb")
			if err := os.WriteFile(local, normal, 0o600); err != nil {
				return err
			}
			if err := x.push(local, remote+"/normal-bcb", 30*time.Second); err != nil {
				return err
			}
			script := "set -eu; set -o pipefail; " +
				`[ "$(dd if=/dev/block/by-name/misc bs=2048 count=1 2>/dev/null | sha256sum | cut -d" " -f1)" = ` + sha(bcb) + ` ]; ` +
				`[ "$(sha256sum ` + remote + `/normal-bcb | cut -d" " -f1)" = ` + sha(normal) + ` ]; ` +
				"dd if=" + remote + "/normal-bcb of=/dev/block/by-name/misc bs=2048 count=1 conv=notrunc,fsync"
			if _, err := x.ctx.Effect("expand-clear-bootonce", true, func() (any, error) { return x.shell(script, 30*time.Second) }); err != nil {
				return err
			}
		}
	}
	r.Data["expand_wait_boot_id"] = device.Value("boot_id")
	if err := x.ctx.Store.Save(r); err != nil {
		return err
	}
	if err := x.ctx.Stage("expand_offline", "waiting_device", map[string]any{"reboot_manually": false}); err != nil {
		return err
	}
	if _, err := c.Call(30*time.Second, true, "reboot"); err != nil {
		switch fault.Of(err) {
		case fault.Connection, fault.Command, fault.IO, fault.Timeout, fault.CommandTimeout:
			x.ctx.Log("Expected ADB loss during expansion restart", "info", "expand")
		default:
			return err
		}
	}
	return nil
}

// reset arms stock recovery's data wipe, explicitly authorized, and restarts.
func (x *expander) reset(device probe.Device) error {
	r := x.r
	if x.meta["reset_authorized"] != true || mapOf(r.Data["plan"])["wipe"] != true {
		return fault.New(fault.Recovery, "Android reset has not been explicitly confirmed / 尚未明确确认清空 Android 数据")
	}
	misc, err := os.ReadFile(filepath.Join(x.ctx.Directory(), "backup", "misc.bin"))
	if err != nil {
		return err
	}
	original := misc[:min(2048, len(misc))]
	normalized, err := removal.UninstallBCB(original)
	if err != nil {
		return err
	}
	request := make([]byte, 2048)
	copy(request, "boot-recovery")
	copy(request[64:], "recovery\n--wipe_data\n--reason=openwrt-userdata-expand\n")
	current, err := x.readBCB()
	if err != nil {
		return err
	}
	if !bytes.Equal(current, original) && !bytes.Equal(current, normalized) && !bytes.Equal(current, request) {
		return fault.New(fault.Recovery, "Another recovery/update request is pending / 设备已有其他恢复或升级请求，不会覆盖")
	}
	remote, err := x.remote()
	if err != nil {
		return err
	}
	if _, err := x.client().Shell("umask 077; mkdir -p "+remote, false, adb.DefaultTimeout); err != nil {
		return err
	}
	local := filepath.Join(x.folder, "reset-bcb")
	if err := os.WriteFile(local, request, 0o600); err != nil {
		return err
	}
	if err := x.push(local, remote+"/reset-bcb", 30*time.Second); err != nil {
		return err
	}
	read := `"$(dd if=/dev/block/by-name/misc bs=2048 count=1 2>/dev/null | sha256sum | cut -d" " -f1)"`
	script := "set -eu; set -o pipefail; [ \"$(getprop ro.boot.slot_suffix)\" = " + stringValue(mapOf(r.Data["device"])["slot"]) + " ]; " +
		`[ "$(sha256sum ` + remote + `/reset-bcb | cut -d" " -f1)" = ` + sha(request) + ` ]; ` +
		"[ " + read + " = " + sha(current) + " ]; " +
		"dd if=" + remote + "/reset-bcb of=/dev/block/by-name/misc bs=2048 count=1 conv=notrunc,fsync; " +
		"[ " + read + " = " + sha(request) + " ]"
	if _, err := x.ctx.Effect("expand-reset", true, func() (any, error) { return x.shell(script, 30*time.Second) }); err != nil {
		return err
	}
	r.Data["expand_reset_armed"] = true
	if err := x.ctx.Store.Save(r); err != nil {
		return err
	}
	return x.reboot(device)
}

// offerReset pauses for a separately reviewed erase-data decision.
func (x *expander) offerReset(reason string) error {
	r := x.r
	// an uncertain Android boot write needs restoration, never a reset
	if plan.Truthy(r.Unsafe) {
		return fault.New(fault.Recovery, "Restore the interrupted Android maintenance boot before changing data handling / 请先恢复中断的 Android 维护启动，再选择数据处理方式")
	}
	r.Data["expand_reset_offer"] = map[string]any{"state": "awaiting", "nonce": tokenHex16(), "reason": reason}
	if err := x.ctx.Stage("expand_format", "waiting_user", nil); err != nil {
		return err
	}
	return formatRequired()
}

// tokenHex16 is secrets.token_hex(16).
func tokenHex16() string {
	b := make([]byte, 16)
	if _, err := rand.Read(b); err != nil {
		panic(err)
	}
	return hex.EncodeToString(b)
}

var ext4Status = regexp.MustCompile(`(?m)^__EXPAND_EXT4_STATUS=(\d+)\s*$`)

// growExt4 grows a mounted ext4 online (resize2fs uses ext4's own ioctl) with the package's tools; it
// returns the tool's output when it failed.
func (x *expander) growExt4(device probe.Device, volume *omap.Map) (string, error) {
	c := x.client()
	if volume.Value("filesystem") != "ext4" || !same(volume.Value("uuid"), mapOf(x.meta["volume"])["uuid"]) {
		return "", fault.New(fault.Recovery, "Android ext4 identity changed / Android ext4 文件系统身份发生变化")
	}
	source := stringValue(volume.Value("source"))
	if err := removal.VerifyDataSource(c, device, source); err != nil {
		return "", err
	}
	if err := x.ensureIdle("ext4.sh"); err != nil {
		return "", err
	}
	tools, err := removal.GrowthTools(stringValue(mapOf(x.r.Data["package"])["path"]), "ext4")
	if err != nil {
		return "", err
	}
	hashes := map[string]any{}
	for _, t := range tools {
		hashes[t.Name] = sha(t.Data)
	}
	if jsonText(hashes) != jsonText(mapOf(x.meta["tool_hashes"])) {
		return "", fault.New(fault.Recovery, "Ext4 tools differ from the reviewed package / ext4 工具与确认的安装包不一致")
	}
	base, err := x.remote()
	if err != nil {
		return "", err
	}
	remote := base + "/tools"
	for _, t := range tools {
		target := remote + "/" + strings.TrimPrefix(t.Name, "openwrt-uninstall/tools/")
		if _, err := c.Shell("umask 077; mkdir -p "+pystr.ShlexQuote(path.Dir(target)), false, adb.DefaultTimeout); err != nil {
			return "", err
		}
		local := filepath.Join(x.folder, "tool-"+sha([]byte(t.Name))[:16])
		if err := os.WriteFile(local, t.Data, 0o600); err != nil {
			return "", err
		}
		if err := x.push(local, target, 60*time.Second); err != nil {
			return "", err
		}
		out, err := x.shell("sha256sum "+target, adb.DefaultTimeout)
		if err != nil {
			return "", err
		}
		if fields := pystr.Split(out); len(fields) == 0 || fields[0] != sha(t.Data) {
			return "", fault.New(fault.Recovery, "Ext4 tool upload failed verification / ext4 工具上传校验失败")
		}
	}
	if !blockDevice.MatchString(source) {
		return "", fault.New(fault.Recovery, "Android ext4 source is invalid")
	}
	command := "set -eu; [ \"$(blockdev --getsize64 " + source + ")\" = " + fmt.Sprint(intField(volume.Value("mapped_bytes"))) + " ]; " +
		"chmod 755 " + remote + "/lib/ld-musl-aarch64.so.1 " + remote + "/usr/sbin/resize2fs; " +
		remote + "/lib/ld-musl-aarch64.so.1 --library-path " + remote + "/lib:" + remote + "/usr/lib " + remote + "/usr/sbin/resize2fs " + source
	worker := filepath.Join(x.folder, "ext4.sh")
	if err := os.WriteFile(worker, []byte("#!/system/bin/sh\nset +e; ("+command+"); rc=$?; echo __EXPAND_EXT4_STATUS=$rc; exit 0\n"), 0o600); err != nil {
		return "", err
	}
	if err := x.push(worker, base+"/ext4.sh", 30*time.Second); err != nil {
		return "", err
	}
	result, err := x.ctx.Effect("expand-ext4", true, func() (any, error) { return x.shell("sh "+base+"/ext4.sh", 180*time.Second) })
	if err != nil {
		return "", err
	}
	output := stringValue(result)
	status := ext4Status.FindAllStringSubmatch(output, -1)
	if len(status) != 1 {
		return "", fault.New(fault.Recovery, "Ext4 resize receipt is missing / ext4 扩容缺少执行回执")
	}
	x.ctx.Log(output, "info", "expand-ext4")
	if status[0][1] == "0" {
		return "", nil
	}
	runes := []rune(output)
	return string(runes[max(0, len(runes)-2500):]), nil
}

var blockDevice = regexp.MustCompile(`^/dev/(?:block/)?(?:dm-\d+|mmcblk\d+p\d+|sd[a-z]+\d+)$`)

// finish verifies the grown filesystem, the consumed recovery request and the table, then cleans up only
// this expansion's own staging files.
func (x *expander) finish(device probe.Device, volume *omap.Map) error {
	r, m := x.r, x.meta
	decided := mapOf(r.Data["plan"])
	expected := intField(decided["android_bytes"])
	mapped, size := intField(volume.Value("mapped_bytes")), intField(volume.Value("filesystem_bytes"))
	if intField(device.Value("userdata_bytes")) != expected || mapped != expected-intField(m["mapping_overhead"]) ||
		size > mapped || mapped-size > 4<<20 {
		return fault.New(fault.Recovery, "Android filesystem did not reach its new allocation / Android 文件系统尚未达到新的分配容量")
	}
	wipe := decided["wipe"] == true
	if !wipe && !same(volume.Value("uuid"), mapOf(m["volume"])["uuid"]) {
		return fault.New(fault.Recovery, "Preserved Android data identity changed / 保留的 Android 数据身份发生变化")
	}
	if err := removal.VerifyDataSource(x.client(), device, stringValue(volume.Value("source"))); err != nil {
		return err
	}
	oldUUID := stringValue(mapOf(m["volume"])["uuid"])
	resetVerified := wipe && oldUUID != "" && oldUUID != stringValue(volume.Value("uuid"))
	if wipe && !resetVerified {
		x.ctx.Log("Capacity verified; recovery was requested but data reset cannot be established from the old filesystem identity / 容量校验通过，已请求原厂清空，但无法依据原文件系统身份确认清空结果", "warning", "expand")
	}
	bcb, err := x.readBCB()
	if err != nil {
		return err
	}
	if _, err := removal.UninstallBCB(bcb); err != nil {
		return err
	}
	if command := string(bytes.SplitN(bcb[:32], []byte{0}, 2)[0]); command != "" && command != "bootonce-bootloader" {
		return fault.New(fault.Recovery, "Stock recovery still has a pending request / 原厂 Recovery 请求仍未完成")
	}
	if state, err := x.layoutState(); err != nil {
		return err
	} else if state != "after" {
		return fault.New(fault.Recovery, "Expansion layout changed during final checks")
	}
	if err := x.cleanup(); err != nil {
		switch fault.Of(err) {
		case fault.Connection, fault.Command, fault.IO, fault.Timeout:
			x.ctx.Log("Expansion verified; owned temporary-file cleanup can be retried / 扩容已校验，临时文件清理可重试: "+err.Error(), "warning", "cleanup")
		default:
			return err
		}
	}
	r.Result = map[string]any{"expanded": true, "filesystem_bytes": size, "android_bytes": expected,
		"reclaimed_bytes": decided["reclaimed_bytes"], "backup_directory": filepath.Join(x.ctx.Directory(), "backup"),
		"url": "", "temporary": false, "data_preserved": !wipe, "reset_verified": resetVerified}
	return x.ctx.Stage("complete", "completed", nil)
}

// cleanup removes only the fixed names this expansion owns; its backups stay in the record.
func (x *expander) cleanup() error {
	if err := x.growth().cleanup(); err != nil {
		return err
	}
	remote, err := x.remote()
	if err != nil {
		return err
	}
	names := []string{"before-first", "before-last", "after-first", "after-last", "SHA256SUMS", "storage.sh", "commit.sh",
		"ext4.sh", "check-first", "check-last", "reset-bcb", "normal-bcb"}
	// the tools in the order the plan listed them (growth_tools' order; a record's JSON object has none)
	var ordered []string
	hashes := mapOf(x.meta["tool_hashes"])
	if len(hashes) > 0 {
		tools, err := removal.GrowthTools(stringValue(mapOf(x.r.Data["package"])["path"]), "ext4")
		if err != nil {
			return err
		}
		for _, t := range tools {
			if _, listed := hashes[t.Name]; listed {
				ordered = append(ordered, t.Name)
			}
		}
	}
	var toolNames []string
	for _, name := range ordered {
		relative := strings.TrimPrefix(name, "openwrt-uninstall/tools/")
		if name == relative || !regexp.MustCompile(`^[A-Za-z0-9_./+-]+$`).MatchString(relative) || containsDotDot(relative) {
			return fault.New(fault.Recovery, "Unsafe temporary-tool path / 临时工具路径无效")
		}
		toolNames = append(toolNames, "tools/"+relative)
	}
	directories := map[string]bool{remote: true}
	for _, name := range toolNames {
		parts := strings.Split(name, "/")
		for i := 1; i < len(parts); i++ {
			directories[remote+"/"+strings.Join(parts[:i], "/")] = true
		}
	}
	var files []string
	for _, n := range append(names, toolNames...) {
		files = append(files, pystr.ShlexQuote(remote+"/"+n))
	}
	dirs := make([]string, 0, len(directories))
	for d := range directories {
		dirs = append(dirs, d)
	}
	sort.SliceStable(dirs, func(i, j int) bool {
		if len(dirs[i]) != len(dirs[j]) {
			return len(dirs[i]) > len(dirs[j])
		}
		return dirs[i] < dirs[j]
	})
	for i := range dirs {
		dirs[i] = pystr.ShlexQuote(dirs[i])
	}
	if _, err := x.shell("rm -f "+strings.Join(files, " ")+"; rmdir "+strings.Join(dirs, " ")+" 2>/dev/null || true", adb.DefaultTimeout); err != nil {
		return err
	}
	entries, _ := os.ReadDir(x.folder)
	for _, entry := range entries {
		if regexp.MustCompile(`^tool-[a-f0-9]{16}$`).MatchString(entry.Name()) && entry.Type().IsRegular() {
			os.Remove(filepath.Join(x.folder, entry.Name()))
		}
	}
	return nil
}

func containsDotDot(name string) bool {
	for _, part := range strings.Split(name, "/") {
		if part == ".." {
			return true
		}
	}
	return false
}

func (x *expander) growth() growthWorker {
	return growthWorker{ctx: x.ctx, client: x.client(), operation: "expand", meta: x.meta, layout: x.layoutState}
}

// run is Expander.run: commit the table, then restart into it (or arm the reset); back in Android, grow
// the data through its route, or offer the reset when that fails; then finish.
func (x *expander) run() error {
	r, m := x.r, x.meta
	device, err := x.ready()
	if err != nil {
		return err
	}
	if device.Value("readiness") != "ready" {
		return x.wait()
	}
	state, err := x.layoutState()
	if err != nil {
		return err
	}
	action := stringValue(m["action"])
	if state != "after" {
		if action != "reset" {
			volume, err := removal.Volume(x.client(), device, true)
			if err != nil {
				return err
			}
			saved := mapOf(m["volume"])
			for _, k := range []string{"uuid", "source", "filesystem", "mapped_bytes"} {
				if !same(volume.Value(k), saved[k]) {
					return fault.New(fault.Recovery, "Android data identity changed since the plan / 确认后 Android 数据身份或映射发生变化")
				}
			}
		}
		if err := x.commitGPT(device); err != nil {
			return err
		}
		if action == "reset" {
			err = x.reset(device)
		} else {
			err = x.reboot(device)
		}
		if err != nil {
			return err
		}
		return x.wait()
	}
	if !r.Done("expand-gpt") {
		if err := x.commitGPT(device); err != nil {
			return err
		}
	}
	if action == "reset" && !plan.Truthy(r.Data["expand_reset_armed"]) {
		if err := x.backup(device); err != nil {
			return err
		}
		if err := x.reset(device); err != nil {
			return err
		}
		return x.wait()
	}
	if same(device.Value("boot_id"), x.waitBootID()) {
		if err := x.reboot(device); err != nil {
			return err
		}
		return x.wait()
	}
	if intField(device.Value("userdata_bytes")) != intField(mapOf(r.Data["plan"])["android_bytes"]) {
		return fault.New(fault.Recovery, "Android returned with a different userdata boundary / Android 重启后 userdata 边界仍与扩容计划不符")
	}
	growth := x.growth()
	if plan.Truthy(r.Data["expand_android_growth_attempted"]) && !plan.Truthy(r.Data["expand_android_growth_restored"]) {
		booted, err := growth.restore(device)
		if err != nil {
			return err
		}
		if booted {
			if err := x.reboot(device); err != nil {
				return err
			}
			return x.wait()
		}
		// restoration verified in an ordinary Android boot: a later approved reset may reinstall Magisk, and
		// that new Android image is never taken for the still-pending hook
		r.Data["expand_android_growth_restored"] = true
		if err := x.ctx.Store.Save(r); err != nil {
			return err
		}
	}
	if err := x.ctx.Stage("verify_android", "running", nil); err != nil {
		return err
	}
	if action == "grow-online-ext4" {
		if err := x.ensureIdle("ext4.sh"); err != nil {
			return err
		}
	}
	volume, err := removal.Volume(x.client(), device, true)
	if err != nil {
		return err
	}
	if mapOf(r.Data["plan"])["wipe"] != true && !same(volume.Value("uuid"), mapOf(m["volume"])["uuid"]) {
		return fault.New(fault.Recovery, "Android filesystem identity changed / Android 文件系统身份发生变化")
	}
	if intField(volume.Value("mapped_bytes"))-intField(volume.Value("filesystem_bytes")) > 4<<20 {
		switch action {
		case "grow-android-f2fs":
			if plan.Truthy(r.Data["expand_android_growth_attempted"]) {
				report, err := growth.report()
				if err != nil {
					return err
				}
				runes := []rune(report)
				return x.offerReset("Android pre-mount F2FS growth failed / Android 挂载前 F2FS 扩容未完成。" + string(runes[max(0, len(runes)-2000):]))
			}
			err := func() error {
				proven, err := removal.AndroidF2FSProof(x.client(), device, volume)
				if err != nil {
					return err
				}
				return growth.stage(device, proven)
			}()
			if err != nil {
				kind := fault.Of(err)
				if kind != fault.Invalid && kind != fault.Recovery || plan.Truthy(r.Data["expand_android_growth_attempted"]) {
					return err
				}
				return x.offerReset(err.Error())
			}
			return x.wait()
		case "grow-online-ext4":
			failure, err := x.growExt4(device, volume)
			if err != nil {
				return err
			}
			if volume, err = removal.Volume(x.client(), device, true); err != nil {
				return err
			}
			if intField(volume.Value("mapped_bytes"))-intField(volume.Value("filesystem_bytes")) > 4<<20 {
				if failure == "" {
					failure = "Online ext4 growth did not reach the target / 在线 ext4 扩容未达到目标容量"
				}
				return x.offerReset(failure)
			}
		}
	}
	return x.finish(device, volume)
}

func (x *expander) waitBootID() any {
	if id, present := x.r.Data["expand_wait_boot_id"]; present {
		return id
	}
	return mapOf(x.r.Data["device"])["boot_id"]
}

// wait waits for Android's next boot; only a disconnected probe is a waiting condition.
func (x *expander) wait() error {
	for {
		if err := x.ctx.Boundary(); err != nil {
			return err
		}
		device, err := x.ready()
		if err != nil && !transportError(err) {
			return err
		}
		readiness := "android_boot"
		if err == nil {
			readiness = readinessOf(device)
		}
		if err == nil && readiness == "ready" && !same(device.Value("boot_id"), x.waitBootID()) {
			return x.run()
		}
		stage, status := readiness, "waiting_user"
		if readiness == "ready" {
			stage = "expand_offline"
		}
		if readiness == "android_boot" || readiness == "ready" {
			status = "waiting_device"
		}
		if err := x.ctx.Stage(stage, status, map[string]any{"reboot_manually": false}); err != nil {
			return err
		}
		if err := x.s.run.sleep(3 * time.Second); err != nil {
			return err
		}
	}
}

// expandResetCommand is the protocol's expand_reset (expand_space.confirm_reset): after the user typed
// yes, the paused expansion's plan becomes the reviewed reset; this command never writes the device.
func (s *Service) expandResetCommand(params map[string]any) (any, error) {
	id, err := transactionID(params)
	if err != nil {
		return nil, err
	}
	r, err := s.Store.Load(id)
	if err != nil {
		return nil, err
	}
	device := mapOf(r.Data["device"])
	release, err := s.lockDevices(stringValue(device["serial"]), stringValue(device["cid"]))
	if err != nil {
		return nil, err
	}
	defer release()
	offer := mapOf(r.Data["expand_reset_offer"])
	nonce, _ := params["nonce"].(string)
	if mapOf(r.Data["choices"])["method"] != "expand" || offer["state"] != "awaiting" || params["confirmation"] != "yes" ||
		!constantEqual(nonce, stringValue(offer["nonce"])) {
		return nil, fault.New(fault.Invalid, "Type yes to prepare the reset expansion plan / 输入 yes 后才能准备清空数据扩容计划")
	}
	ctx := &txn.Context{Store: s.Store, Record: r, Emit: func(kind string, data any) { s.Emit(kind, data, nil) }}
	e := &s.run
	if e.ctx == nil || e.ctx.Record.ID != id {
		e.usbPrepared = map[string]bool{}
	}
	x, err := s.newExpander(ctx)
	if err != nil {
		return nil, err
	}
	if plan.Truthy(r.Data["expand_android_growth_attempted"]) && !plan.Truthy(r.Data["expand_android_growth_restored"]) {
		return nil, fault.New(fault.Recovery, "Restore Android maintenance boot before preparing a reset / 请先完成 Android 维护启动恢复，再准备清空数据方案")
	}
	actual, err := x.ready()
	if err != nil {
		return nil, err
	}
	state := ""
	if actual.Value("readiness") == "ready" {
		if state, err = x.layoutState(); err != nil {
			return nil, err
		}
	}
	if actual.Value("readiness") != "ready" || state != "after" {
		return nil, fault.New(fault.Recovery, "Reconnect the same Android and verify the committed GPT first / 请先连接同一 Android 设备并确认已提交的 GPT")
	}
	decided := mapOf(r.Data["plan"])
	decided["wipe"], decided["data_action"], decided["preservation_error"], decided["two_stage"] = true, "reset", offer["reason"], true
	meta := mapOf(r.Data["expand"])
	meta["action"], meta["reset_authorized"] = "reset", true
	offer["state"], offer["confirmed_at"] = "confirmed", txn.Now()
	if err := ctx.Stage("plan", "ready", nil); err != nil {
		return nil, err
	}
	return txn.Public(r), nil
}

// spaceSummary and spaceRow are DescribeSpace's fields in their order, for ordering a record's copy.
type spaceSummary struct {
	DiskBytes        int64      `json:"disk_bytes"`
	UserdataBytes    int64      `json:"userdata_bytes"`
	UnallocatedBytes int64      `json:"unallocated_bytes"`
	RecoverableBytes int64      `json:"recoverable_bytes"`
	Gaps             []spaceRow `json:"gaps"`
	UserdataNode     string     `json:"userdata_node"`
	StorageKind      any        `json:"storage_kind"`
}

type spaceRow struct {
	Start            int64  `json:"start"`
	Sectors          int64  `json:"sectors"`
	StartBytes       int64  `json:"start_bytes"`
	Bytes            int64  `json:"bytes"`
	RecoverableBytes int64  `json:"recoverable_bytes"`
	Reason           string `json:"reason"`
}

// identityTemplate orders identity.json as Python writes the record's device: the probe of this run (which
// scans no GPT) with the plan's GPT summary and free-space description in their own field order.
func (x *expander) identityTemplate(fresh probe.Device) probe.Device {
	template := omap.New()
	for _, k := range fresh.Keys() {
		template.Set(k, fresh.Value(k))
	}
	saved := mapOf(x.r.Data["device"])
	if value, present := saved["gpt"]; present {
		var space gpt.Space
		if data, err := json.Marshal(value); err == nil && json.Unmarshal(data, &space) == nil {
			template.Set("gpt", space)
		}
	}
	if value, present := saved["space"]; present {
		var summary spaceSummary
		if data, err := json.Marshal(value); err == nil && json.Unmarshal(data, &summary) == nil {
			template.Set("space", summary)
		}
	}
	return template
}
