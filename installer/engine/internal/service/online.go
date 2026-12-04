package service

import (
	"bytes"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gpt"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/mu300"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/online"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/plan"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/probe"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pystr"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// prepareTimeout is online_shrink.PREPARE_TIMEOUT: during online storage maintenance an upload, its sync
// and the kernel probe may take longer than an ordinary command.
const prepareTimeout = 888 * time.Second

// noTimeout is a command the backend runs without a deadline (timeout=None).
const noTimeout = 100 * 365 * 24 * time.Hour

// onlineShrink is online_shrink.OnlineShrink: Android shrinks its mounted F2FS through the kernel (the
// detached f2fs-online helper), commits userdata's smaller table entry, and the reboot lets the kernel map
// the smaller partition; the reclaimed range is then checked and the plan continues as an installation
// into GPT free space. Every step is recorded in the record's online_shrink, so a resumed operation
// continues from what the device shows, never repeating a write it cannot prove.
type onlineShrink struct {
	s         *Service
	ctx       *txn.Context
	directory string // the recovery files: the GPT copies before and after, the metadata backup
	remote    string // the helper's directory on the device
	tool      string
}

func (s *Service) onlineShrink(ctx *txn.Context) *onlineShrink {
	id := ctx.Record.ID
	remote := "/dev/openwrt-online-" + id
	return &onlineShrink{s: s, ctx: ctx, directory: filepath.Join(ctx.Directory(), "online-shrink"), remote: remote,
		tool: remote + "/f2fs-online"}
}

func (o *onlineShrink) client() *adb.Client { return o.s.run.client }

func (o *onlineShrink) job() map[string]any { return mapOf(o.ctx.Record.Data["online_shrink"]) }

func (o *onlineShrink) save() error { return o.ctx.Store.Save(o.ctx.Record) }

func (o *onlineShrink) log(message string) { o.ctx.Log(message, "info", "online-shrink") }

// same is Python's == between a probed value and one read back from the record.
func same(a, b any) bool { return fmt.Sprint(normalize(a)) == fmt.Sprint(normalize(b)) }

// plain is a probe result as the record keeps it (JSON types, numbers as json.Number).
func plain(v any) map[string]any {
	data, err := json.Marshal(v)
	if err != nil {
		return map[string]any{}
	}
	d := json.NewDecoder(bytes.NewReader(data))
	d.UseNumber()
	var out map[string]any
	if d.Decode(&out) != nil || out == nil {
		return map[string]any{}
	}
	return out
}

func sha(data []byte) string {
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:])
}

// writeSynced writes DATA to PATH and flushes it to the disk before returning.
func writeSynced(path string, data []byte) error {
	f, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_TRUNC, 0o600)
	if err != nil {
		return err
	}
	if _, err := f.Write(data); err != nil {
		f.Close()
		return err
	}
	if err := f.Sync(); err != nil {
		f.Close()
		return err
	}
	return f.Close()
}

// recoveryFiles are the resize's recovery files after their checks: the GPT copies' contents (all but
// the metadata backup), and their names in the order Python's dict holds them (as Path.iterdir listed the
// folder when the resize was prepared).
type recoveryFiles struct {
	names []string
	data  map[string][]byte
}

// readRecoveryFiles is OnlineShrink.files: each recorded file must still have its recorded SHA-256.
func readRecoveryFiles(ctx *txn.Context) (recoveryFiles, error) {
	directory := filepath.Join(ctx.Directory(), "online-shrink")
	recorded := mapOf(mapOf(ctx.Record.Data["online_shrink"])["files"])
	names := make([]string, 0, len(recorded))
	for name := range recorded {
		names = append(names, name)
	}
	sort.Strings(names)
	out := recoveryFiles{data: map[string][]byte{}}
	for _, name := range names {
		got, err := fileSHA256(filepath.Join(directory, name))
		if err != nil || got != recorded[name] {
			return out, fault.New(fault.Recovery, "%s", "Online resize recovery file changed / 在线缩容恢复文件校验失败: "+name)
		}
		if name != "metadata.bin" {
			data, err := os.ReadFile(filepath.Join(directory, name))
			if err != nil {
				return out, err
			}
			out.data[name] = data
		}
	}
	entries, err := listDirectory(directory)
	if err != nil {
		return out, err
	}
	for _, e := range entries {
		if _, ok := recorded[e.Name()]; ok && e.Type().IsRegular() {
			out.names = append(out.names, e.Name())
		}
	}
	return out, nil
}

// listDirectory is Path.iterdir: DIR's entries in the order the file system returns them.
func listDirectory(dir string) ([]os.DirEntry, error) {
	f, err := os.Open(dir)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	return f.ReadDir(-1)
}

// installationGPT is OnlineShrink.installation_gpt: the verified post-resize GPT copies the compatible
// installer's backup must hold, from the pre-resize ORIGINAL the main backup keeps for recovery.
func installationGPT(ctx *txn.Context, original [2][]byte) ([2][]byte, error) {
	r := ctx.Record
	j := mapOf(r.Data["online_shrink"])
	if j["state"] != "verified" {
		return original, fault.New(fault.Recovery, "Online resize is not verified / 在线缩容尚未校验完成")
	}
	files, err := readRecoveryFiles(ctx)
	if err != nil {
		return original, err
	}
	if !bytes.Equal(original[0], files.data["old-first"]) || !bytes.Equal(original[1], files.data["old-last"]) {
		return original, fault.New(fault.Recovery, "Original GPT backup differs from the resize record / 原始 GPT 备份与缩容记录不符")
	}
	s := mapOf(mapOf(r.Data["device"])["storage"])
	space, err := gpt.Read(original[0], original[1], planInt(s["DISK_SIZE"]))
	if err != nil {
		return original, err
	}
	data, err := space.Partition("userdata")
	if err != nil {
		return original, err
	}
	node, _ := s["NODE"].(string)
	first, last, err := online.Candidate(original[0], original[1], planInt(s["DISK_SIZE"]), node, data.End-data.Start+1, planInt(s["SIZE"]))
	if err != nil {
		return original, err
	}
	decided := mapOf(r.Data["plan"])
	if !same(j["sectors"], s["DISK_SIZE"]) || !same(j["new_sectors"], s["SIZE"]) || decided["shrink_strategy"] != "online-f2fs" ||
		!same(decided["gap_start"], data.Start+planInt(s["SIZE"])) ||
		!bytes.Equal(first, files.data["new-first"]) || !bytes.Equal(last, files.data["new-last"]) {
		return original, fault.New(fault.Recovery, "Installation GPT differs from the verified resize / 安装 GPT 与已校验缩容结果不符")
	}
	return [2][]byte{first, last}, nil
}

// pair reads the disk's two GPT ranges the resize recorded.
func (o *onlineShrink) pair() ([2][]byte, error) {
	j := o.job()
	node, _ := mapOf(mapOf(o.ctx.Record.Data["device"])["storage"])["NODE"].(string)
	disk, err := storage.DiskNode(node)
	if err != nil {
		return [2][]byte{}, err
	}
	front, tail, sectors := planInt(j["front"]), planInt(j["tail"]), planInt(j["sectors"])
	first, err := o.client().Read(fmt.Sprintf("dd if=/dev/block/%s bs=512 count=%d 2>/dev/null", disk, front), -1)
	if err != nil {
		return [2][]byte{}, err
	}
	last, err := o.client().Read(fmt.Sprintf("dd if=/dev/block/%s bs=512 skip=%d count=%d 2>/dev/null", disk, tail, sectors-tail), -1)
	if err != nil {
		return [2][]byte{}, err
	}
	return [2][]byte{first, last}, nil
}

func samePair(a [2][]byte, first, last []byte) bool {
	return bytes.Equal(a[0], first) && bytes.Equal(a[1], last)
}

// newBackup is the transport's partition backup for this operation, its staging directory recorded.
func newBackup(ctx *txn.Context, c *adb.Client) *adb.Backup {
	return &adb.Backup{Client: c, Boundary: ctx.Boundary, Transfer: ctx.Transfer,
		Warn: func(message string) { ctx.Log(message, "warning", "backup") },
		SaveStaging: func(staging string) error {
			if staging == "" {
				delete(ctx.Record.Data, "backup_staging")
			} else {
				ctx.Record.Data["backup_staging"] = staging
			}
			return ctx.Store.Save(ctx.Record)
		}}
}

// checkGenericStorage is the adapter's check_generic_storage: root verified again, the generic boot bound
// to this device before the independent resize worker can start, and its identity recorded.
func (o *onlineShrink) checkGenericStorage() error {
	r := o.ctx.Record
	c := o.client()
	status, err := c.RootStatus()
	if err != nil {
		return err
	}
	if status != "ready" {
		return fault.New(fault.Invalid, "Root is not available on the selected device / 所选设备的 root 不可用")
	}
	root, _ := mapOf(r.Data["package"])["path"].(string)
	p, err := mu300.OpenPackage(root)
	if err != nil {
		return err
	}
	a, err := mu300.NewAndroid(c, installHost{o.ctx, c, nil}, root, installArgs(r))
	if err != nil {
		return err
	}
	device := mapOf(r.Data["device"])
	cid, _ := device["cid"].(string)
	slot, _ := device["slot"].(string)
	identity, err := mu300.CheckGenericStorage(a, p, cid, slot)
	if err != nil {
		return err
	}
	r.Data["generic_device"] = identity
	return o.save()
}

// prepare is OnlineShrink.prepare: the device and its plan checked again, the generic boot bound, the
// computer backup, and the recovery files (both GPT copies before and after the resize, and the metadata
// partition under metadata encryption) saved and recorded before anything on the device changes.
func (o *onlineShrink) prepare() error {
	r := o.ctx.Record
	d := mapOf(r.Data["device"])
	actual, err := o.s.probeRun(o.ctx, "part")
	if err != nil {
		return err
	}
	// free bytes change normally; only identity and disk geometry bind the plan
	changed := false
	for _, k := range []string{"cid", "slot", "profile", "boot_id", "existing"} {
		changed = changed || !same(actual.Value(k), d[k])
	}
	saved := mapOf(d["storage"])
	current, _ := actual.Value("storage").(storage.Inventory)
	for _, k := range []string{"NODE", "CID", "START", "SIZE", "DISK_SIZE", "SOURCE"} {
		changed = changed || current.Map == nil || !same(current.Value(k), saved[k])
	}
	if changed {
		return fault.New(fault.Recovery, "Device changed since online resize planning / 在线缩容计划后的设备身份或几何已变化")
	}
	decided := mapOf(r.Data["plan"])
	openwrt := planInt(decided["openwrt_bytes"])
	if space, ok := actual.Value("gpt").(*gpt.Space); ok {
		for _, g := range space.SafeGaps {
			if g[1]*512 >= openwrt {
				return fault.New(fault.Recovery, "Free-space layout changed; review a new plan before shrinking / 空闲区布局已变化，请重新生成计划，不再按旧计划缩容")
			}
		}
	}
	info, err := plan.InspectOnline(o.client(), actual)
	if err != nil {
		return err
	}
	actual.Set("online_shrink", info)
	if info.Value("available") != true {
		reason, _ := info.Value("reason").(string)
		return o.decision(reason, true)
	}
	target, err := plan.Allocation(actual, openwrt)
	if err != nil {
		return err
	}
	for _, k := range []string{"new_sectors", "target_blocks", "gap_start", "android_bytes"} {
		if !same(target.Value(k), decided[k]) {
			return fault.New(fault.Recovery, "Online resize target changed; review a new plan / 在线缩容目标发生变化，请重新生成计划")
		}
	}
	if plan.Truthy(mapOf(r.Data["package"])["boot_payload"]) {
		if err := o.checkGenericStorage(); err != nil {
			return err
		}
	}
	device, err := recordDevice(r, actual)
	if err != nil {
		return err
	}
	if err := Backup(o.ctx, o.client(), device); err != nil {
		return err
	}
	if err := o.ctx.Boundary(); err != nil {
		return err
	}
	if err := os.MkdirAll(o.directory, 0o700); err != nil {
		return err
	}
	inventory, _ := device.Value("storage").(storage.Inventory)
	space, err := probe.ReadGPT(o.client(), inventory)
	if err != nil {
		return err
	}
	newFirst, newLast, err := online.Candidate(space.First, space.Last, inventory.Int("DISK_SIZE"), inventory.String("NODE"),
		inventory.Int("SIZE"), planInt(target.Value("new_sectors")))
	if err != nil {
		return err
	}
	for _, f := range []struct {
		name string
		data []byte
	}{{"old-first", space.First}, {"old-last", space.Last}, {"new-first", newFirst}, {"new-last", newLast}} {
		if err := writeSynced(filepath.Join(o.directory, f.name), f.data); err != nil {
			return err
		}
	}
	// Metadata-encryption keys are a separate bounded recovery input; userdata or a whole device is never
	// backed up for this operation.
	volume, _ := info.Value("volume").(*omap.Map)
	source, _ := volume.Value("source").(string)
	if strings.HasPrefix(source[strings.LastIndex(source, "/")+1:], "dm-") {
		out, err := o.client().Shell("readlink -f /dev/block/by-name/metadata", true, adb.DefaultTimeout)
		if err != nil {
			return err
		}
		node := pystr.Strip(out)
		node = node[strings.LastIndex(node, "/")+1:]
		metadataDisk, err := storage.DiskNode(node)
		if err != nil {
			return err
		}
		dataDisk, err := storage.DiskNode(inventory.String("NODE"))
		if err != nil {
			return err
		}
		if metadataDisk != dataDisk {
			return fault.New(fault.Recovery, "Metadata partition is not on the selected disk / metadata 不在所选磁盘")
		}
		backup := newBackup(o.ctx, o.client())
		err = func() error {
			defer backup.Cleanup()
			return backup.Partition("metadata", filepath.Join(o.directory, "metadata.bin"))
		}()
		if err != nil {
			return err
		}
	}
	entries, err := listDirectory(o.directory)
	if err != nil {
		return err
	}
	files := map[string]any{}
	for _, e := range entries {
		if e.Type().IsRegular() {
			sum, err := fileSHA256(filepath.Join(o.directory, e.Name()))
			if err != nil {
				return err
			}
			files[e.Name()] = sum
		}
	}
	original := map[string]any{}
	for k, v := range decided {
		original[k] = v
	}
	job := map[string]any{"version": 1, "state": "prepared", "front": space.Front, "tail": space.Tail,
		"sectors": inventory.Int("DISK_SIZE"), "old_blocks": info.Value("blocks"), "uuid": info.Value("uuid"),
		"boot_id": d["boot_id"], "original_plan": original, "files": files}
	for _, k := range target.Keys() {
		job[k] = target.Value(k)
	}
	r.Data["online_shrink"] = job
	return o.save()
}

// stage uploads the helper and the GPT copies into the helper's private directory on the device, each
// staged, copied and read back.
func (o *onlineShrink) stage() error {
	r := o.ctx.Record
	files, err := readRecoveryFiles(o.ctx)
	if err != nil {
		return err
	}
	binary, err := online.Helper()
	if err != nil {
		return err
	}
	c := o.client()
	if _, err := c.Shell("umask 077; mkdir -p "+o.remote+"; chmod 700 "+o.remote, true, adb.DefaultTimeout); err != nil {
		return err
	}
	temp, err := os.CreateTemp("", "fusion-f2fs-online-*")
	if err != nil {
		return err
	}
	defer os.Remove(temp.Name())
	if _, err := temp.Write(binary); err != nil {
		temp.Close()
		return err
	}
	if err := temp.Close(); err != nil {
		return err
	}
	locals := [][2]string{{"f2fs-online", temp.Name()}}
	for _, name := range files.names {
		if name != "metadata.bin" {
			locals = append(locals, [2]string{name, filepath.Join(o.directory, name)})
		}
	}
	id := r.ID
	staged := "/data/local/tmp/online-upload-" + id
	for _, l := range locals {
		if o.job()["state"] == "prepared" {
			if err := o.ctx.Boundary(); err != nil {
				return err
			}
		}
		remote := o.remote + "/" + l[0]
		if _, err := c.Call(prepareTimeout, true, "push", l[1], staged); err != nil {
			return err
		}
		err := func() (err error) {
			defer func() {
				if _, cleanup := c.Shell("rm -f "+staged, true, adb.DefaultTimeout); cleanup != nil {
					err = cleanup
				}
			}()
			if _, err := c.Shell(fmt.Sprintf("set -e; cp %s %s; chmod 700 %s; sync", staged, remote, remote), true, prepareTimeout); err != nil {
				return err
			}
			out, err := c.Shell("sha256sum "+remote, true, adb.DefaultTimeout)
			if err != nil {
				return err
			}
			fields := pystr.Split(out)
			if len(fields) == 0 {
				return fault.New(fault.OutOfRange, "list index out of range")
			}
			want, err := fileSHA256(l[1])
			if err != nil {
				return err
			}
			if fields[0] != want {
				return fault.New(fault.Invalid, "Online resize transfer checksum failed / 在线缩容工具传输校验失败")
			}
			return nil
		}()
		if err != nil {
			return err
		}
	}
	return nil
}

// unchanged reports whether the filesystem and both GPT copies are still those before the resize.
func (o *onlineShrink) unchanged(actual probe.Device) (bool, error) {
	j := o.job()
	files, err := readRecoveryFiles(o.ctx)
	if err != nil {
		return false, err
	}
	if actual == nil {
		if actual, err = o.s.probeRun(o.ctx, "boot"); err != nil {
			return false, err
		}
	}
	if _, ok := actual.Value("storage").(storage.Inventory); !ok {
		return false, fault.MissingKey("storage")
	}
	info, err := plan.InspectOnline(o.client(), actual)
	if err != nil {
		return false, err
	}
	if info.Value("available") != true || !same(info.Value("uuid"), j["uuid"]) || !same(info.Value("blocks"), j["old_blocks"]) {
		return false, nil
	}
	pair, err := o.pair()
	if err != nil {
		return false, err
	}
	return samePair(pair, files.data["old-first"], files.data["old-last"]), nil
}

// urlsafeToken is secrets.token_urlsafe(N).
func urlsafeToken(n int) string {
	b := make([]byte, n)
	if _, err := rand.Read(b); err != nil {
		panic(err)
	}
	return base64.RawURLEncoding.EncodeToString(b)
}

// decision stops with nothing changed: the user may ask for an explicit erase-data plan instead
// (online_fallback). Unless the resize was never prepared, the unchanged disk is proven first.
func (o *onlineShrink) decision(reason string, beforePrepare bool) error {
	r := o.ctx.Record
	if !beforePrepare {
		unchanged, err := o.unchanged(nil)
		if err != nil {
			return err
		}
		if !unchanged {
			return fault.New(fault.Recovery, "%s", "Resize changed disk state; erasing fallback is unavailable / 缩容已改变磁盘状态，不能直接转为清空流程: "+reason)
		}
	}
	r.Unsafe = false
	r.Data["online_fallback"] = map[string]any{"state": "awaiting", "nonce": urlsafeToken(24), "reason": reason}
	if err := o.ctx.Stage("online_fallback", "waiting_user", nil); err != nil {
		return err
	}
	return fault.New(fault.DecisionRequired, "")
}

var digits = regexp.MustCompile(`^[0-9]+$`)

// reclaimedHeader is an old filesystem's superblock in the reclaimed range.
type reclaimedHeader struct {
	offset int64
	kind   string
}

// prepareReclaimedGap is OnlineShrink.prepare_reclaimed_gap: free in the GPT is not blank (growing
// userdata over an old OpenWrt root and shrinking it again can leave its ext4 signature), so the old
// filesystem headers inside this transaction's proven F2FS tail are saved and erased; the normal
// protection of untracked filesystems stays everywhere else.
func (o *onlineShrink) prepareReclaimedGap(actual probe.Device) (probe.Device, error) {
	r := o.ctx.Record
	j := o.job()
	start := planInt(j["gap_start"])
	end := start + floorDiv(planInt(mapOf(r.Data["plan"])["openwrt_bytes"]), 512)
	d := mapOf(r.Data["device"])
	for _, k := range []string{"cid", "slot", "profile"} {
		if !same(actual.Value(k), d[k]) {
			return nil, fault.New(fault.Recovery, "Reclaimed range belongs to a different device / 回收区域设备身份不符")
		}
	}
	space, _ := actual.Value("gpt").(*gpt.Space)
	if space == nil {
		return nil, fault.MissingKey("gpt")
	}
	ledger := mapOf(j["reclaimed_headers"])
	if len(ledger) == 0 {
		for _, g := range space.SafeGaps {
			if g[0] <= start && end <= g[0]+g[1] {
				return actual, nil
			}
		}
	}
	files, err := readRecoveryFiles(o.ctx)
	if err != nil {
		return nil, err
	}
	s := mapOf(d["storage"])
	node, _ := s["NODE"].(string)
	sectors := planInt(j["sectors"])
	before := [2][]byte{files.data["old-first"], files.data["old-last"]}
	after := [2][]byte{files.data["new-first"], files.data["new-last"]}
	first, last, err := online.Candidate(before[0], before[1], sectors, node, planInt(s["SIZE"]), planInt(j["new_sectors"]))
	if err != nil {
		return nil, err
	}
	mismatch := !samePair(after, first, last)
	if !mismatch {
		pair, err := o.pair()
		if err != nil {
			return nil, err
		}
		mismatch = !samePair(pair, after[0], after[1])
	}
	if mismatch {
		return nil, fault.New(fault.Recovery, "Reclaimed range does not match the original userdata shrink / 回收范围与原 userdata 缩容记录不符")
	}
	oldSpace, err := gpt.Read(before[0], before[1], sectors)
	if err != nil {
		return nil, err
	}
	old, err := oldSpace.Partition("userdata")
	if err != nil {
		return nil, err
	}
	newSpace, err := gpt.Read(after[0], after[1], sectors)
	if err != nil {
		return nil, err
	}
	resized, err := newSpace.Partition("userdata")
	if err != nil {
		return nil, err
	}
	current, _ := actual.Value("storage").(storage.Inventory)
	commit, ok := j["commit_boot_id"]
	if !ok {
		commit = j["boot_id"]
	}
	if start != resized.End+1 || end > old.End+1 || current.Int("START") != resized.Start ||
		!same(current.Value("SIZE"), j["new_sectors"]) || same(actual.Value("boot_id"), commit) {
		return nil, fault.New(fault.Recovery, "Reclaimed range is not outside the rebooted Android mapping / 回收范围尚未脱离重启后的 Android 映射")
	}
	var gap *[2]int64
	for i, g := range space.Gaps {
		if g[0] <= start && end <= g[0]+g[1] {
			gap = &space.Gaps[i]
			break
		}
	}
	var headers []reclaimedHeader
	index := map[int64]int{}
	if gap != nil {
		for _, row := range space.GapSignatures {
			if gap[0] <= row.Offset && row.Offset < gap[0]+gap[1] {
				if i, ok := index[row.Offset]; ok {
					headers[i] = reclaimedHeader{row.Offset, row.Kind}
				} else {
					index[row.Offset] = len(headers)
					headers = append(headers, reclaimedHeader{row.Offset, row.Kind})
				}
			}
		}
	}
	keys := make([]string, 0, len(ledger))
	for key := range ledger {
		keys = append(keys, key)
	}
	sort.Slice(keys, func(a, b int) bool {
		if len(keys[a]) != len(keys[b]) {
			return len(keys[a]) < len(keys[b])
		}
		return keys[a] < keys[b]
	})
	for _, key := range keys {
		if !digits.MatchString(key) {
			return nil, fault.New(fault.Recovery, "Invalid reclaimed header record")
		}
		offset, _ := strconv.ParseInt(key, 10, 64)
		if _, ok := index[offset]; !ok {
			kind, _ := mapOf(ledger[key])["kind"].(string)
			index[offset] = len(headers)
			headers = append(headers, reclaimedHeader{offset, kind})
		}
	}
	outside := gap == nil || len(headers) == 0
	for _, h := range headers {
		outside = outside || h.offset%8 != 0 || !(start <= h.offset) || h.offset+16 > end
	}
	if outside {
		return nil, fault.New(fault.Recovery, "Untracked filesystem lies outside the confirmed reclaimed range / 未登记文件系统不在已确认的缩容回收范围内，不会清理")
	}
	folder := filepath.Join(o.directory, "reclaimed-headers")
	if err := os.Mkdir(folder, 0o700); err != nil && !os.IsExist(err) {
		return nil, err
	}
	disk, err := storage.DiskNode(node)
	if err != nil {
		return nil, err
	}
	disk = "/dev/block/" + disk
	if len(ledger) == 0 {
		ledger = map[string]any{}
	}
	j["reclaimed_headers"] = ledger
	empty := sha(make([]byte, 8192))
	front, tail := planInt(j["front"]), planInt(j["tail"])
	readSum := func(at, count int64) string {
		return fmt.Sprintf(`[ "$(dd if=%s bs=512 skip=%d count=%d 2>/dev/null | sha256sum | cut -d' ' -f1)" = `, disk, at, count)
	}
	c := o.client()
	for _, h := range headers {
		key := strconv.FormatInt(h.offset, 10)
		path := filepath.Join(folder, key+".bin")
		raw, err := c.Read(fmt.Sprintf("dd if=%s bs=512 skip=%d count=16 2>/dev/null", disk, h.offset), -1)
		if err != nil {
			return nil, err
		}
		if len(raw) != 8192 {
			return nil, fault.New(fault.Recovery, "Incomplete reclaimed header read / 回收区域文件系统头读取不完整")
		}
		digest := sha(raw)
		if entry, ok := ledger[key]; ok {
			got, err := fileSHA256(path)
			if err != nil || got != mapOf(entry)["sha256"] {
				return nil, fault.New(fault.Recovery, "Reclaimed header backup changed / 回收区域文件系统头备份已变化")
			}
			saved, err := os.ReadFile(path)
			if err != nil {
				return nil, err
			}
			// a disconnected zeroing write may have completed only some sectors: resume only bytes this
			// saved write explains
			explained := len(saved) == 8192
			for n := 0; explained && n < 8192; n += 512 {
				explained = bytes.Equal(raw[n:n+512], saved[n:n+512]) || bytes.Equal(raw[n:n+512], make([]byte, 512))
			}
			if !explained {
				return nil, fault.New(fault.Recovery, "Reclaimed header changed since backup / 回收区域文件系统头与备份不符")
			}
		} else {
			magic := bytes.Equal(raw[1024:1028], []byte{0x10, 0x20, 0xf5, 0xf2})
			if h.kind == "ext4" {
				magic = bytes.Equal(raw[1080:1082], []byte{0x53, 0xef})
			}
			if (h.kind != "ext4" && h.kind != "f2fs") || !magic {
				return nil, fault.New(fault.Recovery, "Reclaimed header changed after probing / 回收区域文件系统头在探测后已变化")
			}
			if err := writeSynced(path, raw); err != nil {
				return nil, err
			}
			ledger[key] = map[string]any{"sha256": digest, "kind": h.kind, "bytes": 8192}
			if err := o.save(); err != nil {
				return nil, err
			}
		}
		if digest == empty {
			continue
		}
		bootID, _ := actual.Value("boot_id").(string)
		script := "set -eu; set -o pipefail; [ \"$(cat /proc/sys/kernel/random/boot_id)\" = " + pystr.ShlexQuote(bootID) + " ]; " +
			"[ \"$(cat /sys/class/block/" + node + "/size)\" = " + fmt.Sprint(planInt(j["new_sectors"])) + " ]; " +
			readSum(0, front) + sha(after[0]) + " ]; " + readSum(tail, sectors-tail) + sha(after[1]) + " ]; " +
			readSum(h.offset, 16) + digest + " ]; " +
			fmt.Sprintf("dd if=/dev/zero of=%s bs=4096 seek=%d count=2 conv=notrunc,fsync; ", disk, floorDiv(h.offset, 8)) +
			readSum(h.offset, 16) + empty + " ]"
		r.Unsafe = true
		if err := o.save(); err != nil {
			return nil, err
		}
		o.log("Preparing reclaimed " + h.kind + " header at sector " + key + " / 清理已确认回收区的旧文件系统头")
		if _, err := c.Shell(script, true, noTimeout); err != nil {
			return nil, err
		}
	}
	verified, err := o.s.probeRun(o.ctx, "part")
	if err != nil {
		return nil, err
	}
	failed := false
	for _, k := range []string{"cid", "slot", "profile", "boot_id"} {
		failed = failed || !same(verified.Value(k), actual.Value(k))
	}
	if !failed {
		pair, err := o.pair()
		if err != nil {
			return nil, err
		}
		failed = !samePair(pair, after[0], after[1])
	}
	if !failed {
		free := false
		if space, ok := verified.Value("gpt").(*gpt.Space); ok {
			for _, g := range space.SafeGaps {
				free = free || g[0] <= start && end <= g[0]+g[1]
			}
		}
		failed = !free
	}
	if failed {
		return nil, fault.New(fault.Recovery, "Reclaimed range did not pass final checks / 回收区域清理后的复核未通过")
	}
	r.Unsafe = false
	return verified, o.save()
}

func floorDiv(a, b int64) int64 {
	q := a / b
	if a%b != 0 && (a < 0) != (b < 0) {
		q--
	}
	return q
}

func (o *onlineShrink) lockStatus() (map[string]string, error) {
	out, err := o.client().Shell("if [ -x "+o.tool+" ]; then "+o.tool+" lock-status; else echo busy=0; fi", true, adb.DefaultTimeout)
	if err != nil {
		return nil, err
	}
	return online.Values(out), nil
}

// connectionError is Python's ConnectionError and its subclasses as the transport raises them.
func connectionError(err error) bool {
	kind := fault.Of(err)
	return kind == fault.Connection || kind == fault.Command
}

// run is OnlineShrink.run: prepare once, then continue from what the device shows. The detached worker
// runs once (never while another holds its lock, never over a state it cannot explain); the committed
// table needs a reboot (Pending), after which the smaller mapping and the reclaimed range are verified
// and the plan continues into the GPT free space.
func (o *onlineShrink) run() error {
	r := o.ctx.Record
	if _, ok := r.Data["online_shrink"]; !ok {
		if err := o.prepare(); err != nil {
			return err
		}
	}
	j := o.job()
	if j["state"] == "verified" {
		return nil
	}
	if err := o.ctx.Stage("online_shrink", "running", nil); err != nil {
		return err
	}
	// The hardware is identified without parsing the GPT first: a disconnected commit may have written only
	// one copy. Known old/new copy pairs are repaired by the native worker; the general probe rejects mixed GPT.
	actual, err := o.s.probeRun(o.ctx, "boot")
	if err != nil {
		return err
	}
	d := mapOf(r.Data["device"])
	for _, k := range []string{"cid", "slot", "profile"} {
		if !same(actual.Value(k), d[k]) {
			return fault.New(fault.Recovery, "Online resize device identity changed / 在线缩容设备身份发生变化")
		}
	}
	original := mapOf(d["storage"])
	current, _ := actual.Value("storage").(storage.Inventory)
	if current.Map == nil {
		return fault.MissingKey("storage")
	}
	geometry := !same(current.Value("SIZE"), original["SIZE"]) && !same(current.Value("SIZE"), j["new_sectors"])
	for _, k := range []string{"NODE", "START", "DISK_SIZE"} {
		geometry = geometry || !same(current.Value(k), original[k])
	}
	if geometry {
		return fault.New(fault.Recovery, "Online resize kernel partition geometry changed / 在线缩容的内核分区几何不符")
	}
	if j["state"] == "started" {
		active, err := o.lockStatus()
		if err != nil {
			return err
		}
		if active["busy"] == "1" {
			return o.wait()
		}
	}
	files, err := readRecoveryFiles(o.ctx)
	if err != nil {
		return err
	}
	pair, err := o.pair()
	if err != nil {
		return err
	}
	for i, side := range []string{"first", "last"} {
		if !bytes.Equal(pair[i], files.data["old-"+side]) && !bytes.Equal(pair[i], files.data["new-"+side]) {
			return fault.New(fault.Recovery, "GPT differs from the recorded resize / GPT 与已记录缩容不符")
		}
	}
	info, err := plan.InspectOnline(o.client(), actual)
	if err != nil {
		return err
	}
	if info.Value("available") != true || !same(info.Value("uuid"), j["uuid"]) {
		return fault.New(fault.Recovery, "Online resize filesystem identity cannot be verified / 无法确认在线缩容文件系统身份")
	}
	blocks := planInt(info.Value("blocks"))
	newSectors := planInt(j["new_sectors"])
	if samePair(pair, files.data["new-first"], files.data["new-last"]) && blocks == planInt(j["target_blocks"]) {
		commit, ok := j["commit_boot_id"]
		if !ok {
			commit = j["boot_id"]
		}
		if same(actual.Value("boot_id"), commit) || current.Int("SIZE") != newSectors {
			// a resumed commit may have happened in a later Android boot: wait against that boot, not the
			// original planning boot
			j["commit_boot_id"] = actual.Value("boot_id")
			d["boot_id"] = actual.Value("boot_id")
			j["state"] = "gpt-committed"
			r.Unsafe = false
			if err := o.save(); err != nil {
				return err
			}
			if err := o.ctx.Boundary(); err != nil {
				return err
			}
			if err := o.ctx.Stage("android_boot", "waiting_device", nil); err != nil {
				return err
			}
			if _, err := o.client().Call(adb.DefaultTimeout, true, "reboot"); err != nil {
				return err
			}
			return fault.New(fault.Pending, "")
		}
		volume, _ := info.Value("volume").(*omap.Map)
		if current.Int("SIZE") != newSectors || planInt(volume.Value("mapped_bytes")) != newSectors*512 {
			return fault.New(fault.Recovery, "Android mapping did not adopt the resized partition / Android 未采用缩容后的映射容量")
		}
		if actual, err = o.s.probeRun(o.ctx, "part"); err != nil {
			return err
		}
		if actual, err = o.prepareReclaimedGap(actual); err != nil {
			return err
		}
		gapStart, need := planInt(j["gap_start"]), floorDiv(planInt(mapOf(r.Data["plan"])["openwrt_bytes"]), 512)
		free := false
		if space, ok := actual.Value("gpt").(*gpt.Space); ok {
			for _, g := range space.SafeGaps {
				free = free || g[0] <= gapStart && g[0]+g[1] >= gapStart+need
			}
		}
		if !free {
			return fault.New(fault.Recovery, "Reclaimed space is not free / 缩容回收范围不是可用空闲区")
		}
		j["state"] = "verified"
		r.Data["device"] = plain(actual)
		r.Unsafe = false
		decided := mapOf(r.Data["plan"])
		decided["target"] = "GPT unallocated space"
		decided["two_stage"] = false // only E5 installs into free space in two stages
		decided["offline"] = false
		if err := o.save(); err != nil {
			return err
		}
		o.log("Online F2FS resize and Android reboot verified; continuing free-space installation")
		return o.ctx.Boundary()
	}
	// If Android rebooted before the GPT commit it may have grown F2FS back: a new explicit plan is offered
	// only after proving everything is unchanged.
	if !same(actual.Value("boot_id"), j["boot_id"]) {
		unchanged, err := o.unchanged(actual)
		if err != nil {
			return err
		}
		if unchanged {
			return o.decision("Android restarted before the resized GPT was committed / Android 在缩容 GPT 提交前重启，当前布局未改变", false)
		}
	}
	if blocks != planInt(j["old_blocks"]) && blocks != planInt(j["target_blocks"]) {
		return fault.New(fault.Recovery, "Unexpected intermediate F2FS capacity / F2FS 处于无法确认的中间容量")
	}
	// a running detached worker must never have its inputs overwritten
	busy, err := o.lockStatus()
	if err != nil {
		return err
	}
	if busy["busy"] != "1" {
		if err := o.stage(); err != nil {
			return err
		}
		volume, _ := info.Value("volume").(*omap.Map)
		source, _ := volume.Value("source").(string)
		if blocks == planInt(j["old_blocks"]) {
			if _, err := o.client().Shell(o.tool+" probe /data "+pystr.ShlexQuote(source), true, prepareTimeout); err != nil {
				if fault.Of(err) == fault.Command {
					return o.decision("Kernel online-resize probe failed / 内核在线缩容能力检查失败: "+err.Error(), false)
				}
				return err
			}
		}
		if j["state"] == "prepared" {
			if err := o.ctx.Boundary(); err != nil {
				return err
			}
		}
		r.Unsafe = true
		j["state"] = "started"
		if err := o.save(); err != nil {
			return err
		}
		o.ctx.Snapshot()
		disk, err := storage.DiskNode(current.String("NODE"))
		if err != nil {
			return err
		}
		command := []string{o.tool, "start", "/data", source, fmt.Sprint(planInt(j["old_blocks"])), fmt.Sprint(planInt(j["target_blocks"])),
			"/dev/block/" + disk, fmt.Sprint(planInt(j["tail"]) * 512), fmt.Sprint(planInt(j["sectors"]) * 512),
			fmt.Sprint(j["uuid"]), o.remote}
		quoted := make([]string, len(command))
		for i, word := range command {
			quoted[i] = pystr.ShlexQuote(word)
		}
		if _, err := o.client().Shell(strings.Join(quoted, " "), true, adb.DefaultTimeout); err != nil {
			if !connectionError(err) {
				return err
			}
			unchanged := false
			if out, failure := o.client().Shell(o.tool+" lock-status", true, adb.DefaultTimeout); failure == nil {
				if online.Values(out)["busy"] == "0" {
					same, failure := o.unchanged(nil)
					switch {
					case failure == nil:
						unchanged = same
					case !connectionError(failure) && fault.Of(failure) != fault.Invalid && fault.Of(failure) != fault.IO:
						return failure
					}
				}
			} else if !connectionError(failure) {
				return failure
			}
			if unchanged {
				return o.decision("Online worker launch was rejected / 在线缩容任务未能启动: "+err.Error(), false)
			}
			// ADB may have disconnected after the fork: the saved recipe and the worker lock are
			// authoritative; an erasing retry never starts
			return fault.New(fault.Recovery, "Online resize launch needs readback; reconnect and resume / 在线缩容启动结果待复核，请重连后继续")
		}
	}
	return o.wait()
}

// wait follows the detached worker through its status file until it is idle. Cancellation is deferred
// until the filesystem and the GPT form a complete pair.
func (o *onlineShrink) wait() error {
	r := o.ctx.Record
	r.Unsafe = true
	if err := o.save(); err != nil {
		return err
	}
	for {
		out, err := o.client().Shell("cat "+o.remote+"/status 2>/dev/null; "+o.tool+" lock-status", true, adb.DefaultTimeout)
		if err != nil {
			return err
		}
		result := online.Values(out)
		phase, known := result["phase"]
		text := phase
		if !known {
			text = "None"
		}
		o.log("Online F2FS phase: " + text)
		busy, reported := result["busy"]
		if known && phase == "complete" && reported && busy == "0" {
			// the readback in run checks both GPT copies and the UUID
			r.Unsafe = false
			if err := o.save(); err != nil {
				return err
			}
			return o.run()
		}
		if reported && busy == "0" {
			if known && (phase == "unchanged" || phase == "failed") {
				errno, ok := result["errno"]
				if !ok {
					errno = "?"
				}
				return o.decision("Online resize was rejected (errno "+errno+") / 内核拒绝在线缩容，原容量已复核", false)
			}
			return fault.New(fault.Recovery, "Online worker stopped; resume to verify filesystem/GPT / 在线缩容任务已停止，需继续复核文件系统及 GPT")
		}
		time.Sleep(2 * time.Second)
	}
}
