package removal

import (
	"bytes"
	"encoding/binary"
	"regexp"
	"strconv"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/boot"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/evidence"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gpt"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/probe"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pyjson"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pystr"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
)

// backend/expand_space.py: Android grown into the unallocated space right after userdata, without moving
// or removing another partition. The running kernel keeps the old boundary until Android restarts; the
// filesystem then grows through a supported Android route, or stock recovery resets it when the user
// explicitly authorized that.

// GrowLayout is expand_space.grow_layout: both GPT copies with only userdata's end moved, in native GPT
// units, to TARGETBYTES; returns them and userdata's new extent.
func GrowLayout(first, last []byte, total, targetBytes int64) ([2][]byte, gpt.Part, error) {
	var none [2][]byte
	space, err := gpt.Read(first, last, total)
	if err != nil {
		return none, gpt.Part{}, err
	}
	data, err := space.Partition("userdata")
	if err != nil {
		return none, gpt.Part{}, err
	}
	factor := int64(space.SectorSize / 512)
	if targetBytes%4096 != 0 {
		return none, gpt.Part{}, fault.New(fault.Invalid, "Android target size must align to 4 KiB / Android 目标容量需按 4 KiB 对齐")
	}
	sectors := targetBytes / 512
	end := data.Start + sectors - 1
	usableEnd := (int64(binary.LittleEndian.Uint64(first[space.SectorSize+48:]))+1)*factor - 1
	following := usableEnd + 1
	for _, p := range space.Parts {
		if p.Start > data.End {
			following = min(following, p.Start)
		}
	}
	if sectors <= data.End-data.Start+1 || end >= following || end > usableEnd || (end+1)%factor != 0 {
		return none, gpt.Part{}, fault.New(fault.Recovery, "Target is not adjacent unallocated space / 目标不在紧邻 userdata 的未分配空间内")
	}
	updated, err := gpt.Table(first)
	if err != nil {
		return none, gpt.Part{}, err
	}
	binary.LittleEndian.PutUint64(updated[(data.N-1)*128+40:], uint64((end+1)/factor-1))
	a, b, err := gpt.WithTable(first, last, updated, total)
	if err != nil {
		return none, gpt.Part{}, err
	}
	after, err := gpt.Read(a, b, total)
	if err != nil {
		return none, gpt.Part{}, err
	}
	result, err := after.Partition("userdata")
	if err != nil {
		return none, gpt.Part{}, err
	}
	if result.Start != data.Start || (result.End-result.Start+1)*512 != targetBytes {
		return none, gpt.Part{}, fault.New(fault.Recovery, "Expansion layout verification failed / 扩容布局校验失败")
	}
	return [2][]byte{a, b}, result, nil
}

// AndroidF2FSProof is expand_space.android_f2fs_proof: the stock pre-mount growth evidence (on the
// decrypted mapper, or on userdata itself), an Android boot the maintenance hook can use, and Magisk.
func AndroidF2FSProof(c *adb.Client, device probe.Device, volume *omap.Map) (*omap.Map, error) {
	node := storageNode(device)
	raw := "/dev/block/" + node
	mapping := "dm"
	if source := text(volume, "source"); source == raw || source == strings.Replace(raw, "/block/", "/", 1) {
		mapping = "raw"
	}
	proof, err := InspectAndroidGrowth(c, device, volume, mapping)
	if err != nil {
		return nil, err
	}
	slot := strings.TrimPrefix(stringOf(device.Value("slot")), "_")
	if slot != "a" && slot != "b" {
		return nil, fault.New(fault.Invalid, "Android boot slot unavailable / 无法确认 Android 启动槽位")
	}
	path := "/dev/block/by-name/boot_" + slot
	out, err := c.Shell("blockdev --getsize64 "+path, true, adb.DefaultTimeout)
	if err != nil {
		return nil, err
	}
	size, err := strconv.ParseInt(pystr.Strip(out), 10, 64)
	if err != nil {
		return nil, fault.New(fault.Invalid, "invalid literal for int() with base 10: %s", pystr.Repr(pystr.Strip(out)))
	}
	header, err := c.Read("dd if="+path+" bs=4096 count=1 2>/dev/null", -1)
	if err != nil {
		return nil, err
	}
	if size != 64<<20 || len(header) != 4096 || !bytes.HasPrefix(header, []byte("ANDROID!")) ||
		binary.LittleEndian.Uint32(header[40:]) != 3 && binary.LittleEndian.Uint32(header[40:]) != 4 ||
		binary.LittleEndian.Uint32(header[8:]) == 0 || binary.LittleEndian.Uint32(header[12:]) == 0 {
		return nil, fault.New(fault.Invalid, "Current Android boot cannot use verified pre-mount maintenance / 当前 Android 启动格式不支持已核验的挂载前维护")
	}
	if _, err := Capability(c); err != nil {
		return nil, err
	}
	return proof, nil
}

var mapperNode = regexp.MustCompile(`^/dev/(?:block/)?dm-\d+$`)

// VerifyDataSource is expand_space.verify_data_source: Android's /data is userdata itself, or one mapper
// over exactly userdata.
func VerifyDataSource(c *adb.Client, device probe.Device, source string) error {
	node := storageNode(device)
	if source == "/dev/block/"+node || source == "/dev/"+node {
		return nil
	}
	if mapperNode.MatchString(source) {
		mapper := source[strings.LastIndex(source, "/")+1:]
		out, err := c.Shell("for p in /sys/class/block/"+mapper+"/slaves/*; do [ ! -e \"$p\" ] || echo \"${p##*/}\"; done", true, adb.DefaultTimeout)
		if err != nil {
			return err
		}
		if slaves := pystr.Split(out); len(slaves) == 1 && slaves[0] == node {
			return nil
		}
	}
	return fault.New(fault.Recovery, "Android /data is not the verified userdata mapping / Android /data 并非已核实的 userdata 映射，不会扩容其他分区")
}

var blockSource = regexp.MustCompile(`^/dev/(?:block/)?(?:dm-\d+|mmcblk\d+p\d+|sd[a-z]+\d+)$`)

// PrepareExpand is expand_space.prepare: the expansion planned from the disk as it is: userdata grown into
// all the recoverable space after it, and how its data follows (the stock pre-mount F2FS growth, an online
// ext4 resize, or an explicitly authorized reset). Nothing is written.
func PrepareExpand(r Request) (*Plan, error) {
	device, c := r.Device, r.Client
	if device.Value("readiness") != "ready" {
		return nil, fault.New(fault.Recovery, "Rooted Android must be ready / 请先完成 Android 初始化、调试和 root 授权")
	}
	inventory, _ := device.Value("storage").(storage.Inventory)
	read, err := probe.ReadGPT(c, inventory)
	if err != nil {
		return nil, err
	}
	info, summary, err := evidence.InspectSpace(c, inventory, read)
	if err != nil {
		return nil, err
	}
	available := summary.Value("recoverable_bytes").(int64)
	if available == 0 {
		return nil, fault.New(fault.Recovery, "No reclaimable space directly after userdata / 没有紧邻 userdata 尾部、可直接回收的未分配空间；不会移动或删除其他分区")
	}
	total := inventory.Int("DISK_SIZE")
	current := [2][]byte{info.First, info.Last}
	data, err := info.Partition("userdata")
	if err != nil {
		return nil, err
	}
	userdata := intOf(device.Value("userdata_bytes"))
	if data.Start != inventory.Int("START") || (data.End-data.Start+1)*512 != userdata {
		return nil, fault.New(fault.Recovery, "Kernel userdata boundary differs from GPT; reboot Android / 内核 userdata 边界与 GPT 不一致，请先重启 Android")
	}
	target := userdata + available
	after, grown, err := GrowLayout(current[0], current[1], total, target)
	if err != nil {
		return nil, err
	}
	for _, name := range []string{"misc", "boot_a", "boot_b"} {
		if _, err := info.Partition(name); err != nil {
			return nil, err
		}
	}
	// someone else's pending recovery or Android OTA request is never overwritten
	control, err := c.Read("dd if=/dev/block/by-name/misc bs=4096 count=1 2>/dev/null", -1)
	if err != nil {
		return nil, err
	}
	if len(control) != 4096 {
		return nil, fault.New(fault.Recovery, "Incomplete misc read / misc 读取不完整")
	}
	if _, err := UninstallBCB(control[:2048]); err != nil {
		return nil, err
	}
	if _, err := boot.TrialControl(control[2048:2080], strings.TrimPrefix(stringOf(device.Value("slot")), "_")); err != nil {
		return nil, err
	}
	out, err := c.Shell("readlink -f "+pystr.ShlexQuote(inventory.String("SOURCE")), true, adb.DefaultTimeout)
	if err != nil {
		return nil, err
	}
	source := pystr.Strip(out)
	if !blockSource.MatchString(source) {
		return nil, fault.New(fault.Recovery, "Android /data source is not a supported block mapping / Android /data 不是可确认的块设备映射")
	}
	if err := VerifyDataSource(c, device, source); err != nil {
		return nil, err
	}
	out, err = c.Shell("blockdev --getsize64 "+source, true, adb.DefaultTimeout)
	if err != nil {
		return nil, err
	}
	mapped, err := strconv.ParseInt(pystr.Strip(out), 10, 64)
	if err != nil {
		return nil, fault.New(fault.Invalid, "invalid literal for int() with base 10: %s", pystr.Repr(pystr.Strip(out)))
	}
	if !(0 < mapped && mapped <= userdata) {
		return nil, fault.New(fault.Recovery, "Android /data mapping exceeds userdata / Android /data 映射超出 userdata")
	}
	reason, action := "", ""
	volume := omap.New()
	var tools []File
	err = func() error {
		measured, err := Volume(c, device, true)
		if err != nil {
			return err
		}
		volume = measured
		if uuid := text(volume, "uuid"); !uuidText.MatchString(uuid) || uuid == strings.Repeat("0", 32) {
			return fault.New(fault.Invalid, "Android filesystem identity is unavailable / 无法确认 Android 文件系统身份")
		}
		switch text(volume, "filesystem") {
		case "f2fs":
			proven, err := AndroidF2FSProof(c, device, volume)
			if err != nil {
				return err
			}
			volume, action = proven, "grow-android-f2fs"
		case "ext4":
			// resize2fs delegates mounted growth to ext4's online ioctl, after Android restarts with the
			// enlarged mapping
			if intOf(volume.Value("mapped_bytes")) != userdata || text(volume, "uuid") == "" {
				return fault.New(fault.Invalid, "Ext4 mapping does not cover userdata / ext4 映射未完整覆盖 userdata")
			}
			found, err := GrowthTools(stringOf(r.Package["path"]), "ext4")
			if err != nil {
				return err
			}
			tools, action = found, "grow-online-ext4"
		default:
			return fault.New(fault.Invalid, "Unsupported Android filesystem / Android 文件系统不受支持")
		}
		return nil
	}()
	if err != nil {
		switch fault.Of(err) {
		case fault.Invalid, fault.IO, fault.Missing, fault.Recovery:
		default:
			// a lost connection or a damaged package file says nothing about Android data
			return nil, err
		}
		reason = err.Error()
		evidenceMap := omap.Of("cid", device.Value("cid"), "slot", device.Value("slot"),
			"layout", []string{shaHex(current[0]), shaHex(current[1])}, "volume", volume,
			"encryption", []any{device.Value("encrypted"), device.Value("encryption_state"), device.Value("encryption_type")},
			"reason", reason)
		value, err := pyjson.FromGo(evidenceMap)
		if err != nil {
			return nil, err
		}
		encoded, err := pyjson.DumpsSpaced(value)
		if err != nil {
			return nil, err
		}
		fingerprint := shaHex([]byte(encoded))
		if r.Authorize == nil || !r.Authorize(fingerprint) {
			return nil, &PreservationUnavailable{Reason: reason, Fingerprint: fingerprint}
		}
		action, tools = "reset", nil
	}
	decided := omap.Of("method", "expand", "target", inventory.String("NODE"), "wipe", action == "reset",
		"two_stage", action == "reset", "offline", false, "data_action", action, "preservation_error", reason,
		"openwrt_bytes", 0, "grow", false, "previous_android_bytes", userdata, "android_bytes", target,
		"reclaimed_bytes", available, "space", summary)
	hashes := omap.New()
	for _, t := range tools {
		hashes.Set(t.Name, shaHex(t.Data))
	}
	metadata := omap.Of("version", 1, "action", action, "total", total, "front", info.Front, "tail", info.Tail,
		"volume", volume, "tool_hashes", hashes, "mapping_overhead", userdata-mapped, "bcb_sha256", shaHex(control[:2048]),
		"reset_authorized", action == "reset", "userdata_start", grown.Start)
	files := []File{{"before-first", current[0]}, {"before-last", current[1]}, {"after-first", after[0]}, {"after-last", after[1]}}
	return &Plan{Plan: decided, Metadata: metadata, Files: files}, nil
}
