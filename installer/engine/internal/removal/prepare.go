package removal

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/evidence"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gpt"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/omap"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/probe"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/pyjson"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// PreservationUnavailable is uninstall_growth.PreservationUnavailable: Android data cannot be kept, and
// a reset needs the user's explicit authorization of exactly this evidence (FINGERPRINT).
type PreservationUnavailable struct {
	Reason      string
	Fingerprint string
}

func (e *PreservationUnavailable) Error() string { return e.Reason }

// Request is what a removal plan needs of the planning operation.
type Request struct {
	Client  *adb.Client
	Device  probe.Device
	Package txn.Package // the inspected package
	// Recovery holds the device locks while a proven installation's pending journal is replayed.
	Recovery func() (func(), error)
	Notice   func(code string)
	// Authorize reports whether the user confirmed a reset of the evidence FINGERPRINT.
	Authorize func(fingerprint string) bool
}

// Plan is a removal plan: the plan, the record's uninstall metadata and the GPT snapshots before and after.
type Plan struct {
	Plan     *omap.Map
	Metadata *omap.Map
	Files    []File // before-first, before-last, after-first, after-last
}

func shaHex(data []byte) string { s := sha256.Sum256(data); return hex.EncodeToString(s[:]) }

// Prepare is uninstall.prepare: the removal planned from what is on the disk now (never from
// installation history): the root's GPT entry removed (or the raw region released), userdata grown into
// an adjacent root when its data can be kept, the installation proven, and the one-shot maintenance boot
// built once to prove the package supports it. Nothing is written.
func Prepare(r Request) (*Plan, error) {
	device, c := r.Device, r.Client
	if device.Value("readiness") != "ready" || device.Value("existing") != true {
		return nil, fault.New(fault.Recovery, "Boot rooted Android with an installed internal partition / 请先启动有 root 的 Android，并确认存在内置 OpenWrt 分区")
	}
	inventory, _ := device.Value("storage").(storage.Inventory)
	total := inventory.Int("DISK_SIZE")
	space, err := probe.ReadGPT(c, inventory)
	if err != nil {
		return nil, err
	}
	current := [2][]byte{space.First, space.Last}
	const name = "mu300root"
	region := inventory.String("ROOT_LAYOUT") == evidence.Layout
	var after [2][]byte
	var data gpt.Part
	var root evidence.Root
	expands := true
	if region {
		if after, data, root, err = evidence.RegionLayout(current[0], current[1], total, inventory.Int("ROOT_START"), inventory.Int("ROOT_SIZE")); err != nil {
			return nil, err
		}
	} else {
		var part gpt.Part
		if after, data, part, expands, err = DeviceLayout(current[0], current[1], total, name); err != nil {
			return nil, err
		}
		root = evidence.Root{N: part.N, Name: part.Name, Start: part.Start, End: part.End}
	}
	slotText, _ := device.Value("slot").(string)
	profileName := r.Package.Profile
	proof, err := evidence.Installation{Client: c, Storage: inventory, Slot: slotText,
		Native:  profileName == "u30pro" || profileName == "f50pro",
		ReadGPT: func() (*gpt.Space, error) { return probe.ReadGPT(c, inventory) }, Recovery: r.Recovery,
		Notice: r.Notice}.Inspect(root)
	if err != nil {
		return nil, err
	}
	node, err := storage.DiskNode(inventory.String("NODE"))
	if err != nil {
		return nil, err
	}
	expectedRoot := node
	if !region {
		if expectedRoot, err = storage.PartNode(node, root.N); err != nil {
			return nil, err
		}
	}
	userdata := intOf(device.Value("userdata_bytes"))
	if inventory.String("ROOT") != expectedRoot || inventory.Int("START") != data.Start || inventory.Int("SIZE")*512 != userdata {
		return nil, fault.New(fault.Recovery, "Kernel partition nodes differ from GPT; reboot Android / 内核分区节点与 GPT 不符，请重启 Android")
	}
	for _, bootname := range []string{"boot_a", "boot_b", "misc"} {
		if _, err := space.Partition(bootname); err != nil {
			return nil, err
		}
	}
	// every removal, an authorized reset included, boots this one-shot image: a missing package file or
	// an unusable stock boot stops here, and says nothing about whether Android data can be kept
	slot := strings.TrimPrefix(slotText, "_")
	if !r.Package.Generic() {
		return nil, fault.New(fault.Invalid, "The Go engine removes installations of generic packages only / Go 引擎只卸载通用安装包的安装")
	}
	template, err := ReadStockBoot(c, slot)
	if err != nil {
		return nil, err
	}
	base, err := BaseBoot(r.Package, template)
	if err != nil {
		return nil, err
	}
	if _, err := Build(base, nil, slot); err != nil {
		return nil, err
	}
	var tools []File
	reason, action := "", "gap"
	volume, err := Volume(c, device, false)
	if err != nil {
		if fault.Of(err) != fault.Recovery || !expands {
			return nil, err
		}
		volume = omap.Of("filesystem", "unknown", "mapping_overhead", 0, "filesystem_bytes", 0)
		reason = err.Error()
	}
	if expands {
		err := func() error {
			if reason != "" {
				return fault.New(fault.Invalid, "%s", reason)
			}
			if device.Value("encrypted") == true && text(volume, "filesystem") == "f2fs" {
				if _, err := Capability(c); err != nil {
					return err
				}
				grown, err := InspectAndroidGrowth(c, device, volume, "dm")
				if err != nil {
					return err
				}
				volume, action = grown, "grow-android-f2fs"
			} else {
				if err := Eligible(device, volume); err != nil {
					return err
				}
				found, err := GrowthTools(r.Package.Path, text(volume, "filesystem"))
				if err != nil {
					return err
				}
				tools, action = found, "grow-"+text(volume, "filesystem")
			}
			_, err := Build(base, tools, slot)
			return err
		}()
		if err != nil {
			// only a failed preservation check is evidence: a lost connection, a damaged package or a local
			// error is reported, never turned into an offer to erase Android
			if fault.Of(err) != fault.Invalid {
				return nil, err
			}
			reason = err.Error()
			fingerprint, ferr := Fingerprint(device, current, proof, volume, reason)
			if ferr != nil {
				return nil, ferr
			}
			if r.Authorize == nil || !r.Authorize(fingerprint) {
				return nil, &PreservationUnavailable{Reason: reason, Fingerprint: fingerprint}
			}
			action, tools = "reset", nil
		}
	}
	wipe := action == "reset"
	rootBytes := (root.End - root.Start + 1) * 512
	androidBytes := (data.End - data.Start + 1) * 512
	released := int64(0)
	if !expands {
		released = rootBytes
	}
	decided := omap.Of("method", "uninstall", "target", inventory.String("ROOT"), "wipe", wipe, "two_stage", true,
		"offline", true, "data_action", action, "preservation_error", reason, "grow", false, "openwrt_bytes", rootBytes,
		"android_bytes", androidBytes, "previous_android_bytes", userdata, "reclaimed_bytes", androidBytes-userdata,
		"source_transaction", nil, "layout_source", "device", "released_unallocated_bytes", released)
	hashes := omap.New()
	for _, t := range tools {
		hashes.Set(t.Name, shaHex(t.Data))
	}
	nodes := omap.New()
	for _, p := range space.Parts {
		switch p.Name {
		case "userdata", name, "misc", "boot_a", "boot_b":
			partNode, err := storage.PartNode(node, p.N)
			if err != nil {
				return nil, err
			}
			nodes.Set(p.Name, partNode)
		}
	}
	version := 3
	if region {
		version = 4
	}
	metadata := omap.Of("version", version, "action", action, "reset_authorized", wipe, "total", total,
		"front", space.Front, "tail", space.Tail, "tool_hashes", hashes, "root_start", root.Start,
		"root_size", root.End-root.Start+1, "nodes", nodes, "volume", volume)
	if proof != nil {
		metadata.Set("installation_evidence", proof)
	}
	if region {
		nodes.Set(name, node)
		metadata.Set("root_layout", evidence.Layout)
		decided.Set("root_layout", evidence.Layout)
		decided.Set("root_offset_bytes", root.Start*512)
	}
	files := []File{{"before-first", current[0]}, {"before-last", current[1]}, {"after-first", after[0]}, {"after-last", after[1]}}
	return &Plan{Plan: decided, Metadata: metadata, Files: files}, nil
}

func stringOf(v any) string { s, _ := v.(string); return s }

// Fingerprint is the evidence a reset authorization is bound to: the device, both GPT copies, the
// installation proof, the encryption, the data volume and the reason (json.dumps(sort_keys=True)).
func Fingerprint(device probe.Device, layout [2][]byte, proof, volume *omap.Map, reason string) (string, error) {
	evidenceMap := omap.Of("cid", device.Value("cid"), "slot", device.Value("slot"), "profile", device.Value("profile"),
		"layout", []string{shaHex(layout[0]), shaHex(layout[1])}, "installation", proof,
		"encryption", []any{device.Value("encrypted"), device.Value("encryption_state"), device.Value("encryption_type")},
		"volume", volume, "reason", reason)
	value, err := pyjson.FromGo(evidenceMap)
	if err != nil {
		return "", err
	}
	text, err := pyjson.DumpsSpaced(value)
	if err != nil {
		return "", err
	}
	return shaHex([]byte(text)), nil
}

// IsPreservationUnavailable reports a PreservationUnavailable error.
func IsPreservationUnavailable(err error) (*PreservationUnavailable, bool) {
	var p *PreservationUnavailable
	return p, errors.As(err, &p)
}
