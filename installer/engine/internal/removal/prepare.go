package removal

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/canon"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/evidence"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gpt"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/probe"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/sh"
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

// NeedsConfirmation is a question a removal plan needs answered first (INSTALLER-MIGRATION 7.6), bound to
// the evidence FINGERPRINT: KIND "migrate_third_party" for a third-party installation (its CONTAINER and
// all its SYSTEMS are shown), "erase_systems" when the root holds systems other than OpenWrt (all its
// SYSTEMS are shown). KIND "tf_card" is a choice, not bound to evidence: whether a root on the TF card
// (CONTAINER, its SYSTEMS shown) is erased too (G9c-3). Nothing was written.
type NeedsConfirmation struct {
	Kind        string
	Fingerprint string
	Container   *Container
	Systems     []txn.SystemProof
}

// Container is where an installation a question is about lies: a raw region of the disk ("region"), a GPT
// entry ("partition", NAME), the TF card ("tf", NAME its node) or the userdata image ("image", NAME its
// file); its ext4 LABEL (a third party's), its offset and size in bytes.
type Container struct {
	Kind   string `json:"kind"`
	Name   string `json:"name,omitempty"`
	Label  string `json:"label"`
	Offset int64  `json:"offset_bytes"`
	Bytes  int64  `json:"bytes"`
}

func (e *NeedsConfirmation) Error() string {
	return "The removal needs the user's confirmation / 卸载需要用户确认: " + e.Kind
}

// IsNeedsConfirmation reports a NeedsConfirmation error.
func IsNeedsConfirmation(err error) (*NeedsConfirmation, bool) {
	var n *NeedsConfirmation
	return n, errors.As(err, &n)
}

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
	// Confirmed reports whether the user answered the question KIND (a NeedsConfirmation) for the
	// evidence FINGERPRINT.
	Confirmed func(kind, fingerprint string) bool
	// EraseCard is the user's choice for a root on the TF card: nil until made (the question "tf_card").
	EraseCard *bool
}

// Plan is a removal or an expansion plan: the plan, the state the record keeps for it (Uninstall or
// Expand, its snapshots' checksums filled in when they are saved) and the GPT snapshots before and after.
type Plan struct {
	Plan      *txn.Plan
	Uninstall *txn.Uninstall
	Expand    *txn.Expand
	Files     []File // before-first, before-last, after-first, after-last
}

func shaHex(data []byte) string { s := sha256.Sum256(data); return hex.EncodeToString(s[:]) }

// Prepare is uninstall.prepare: the removal planned from what is on the disk now (never from
// installation history): the root's GPT entry removed (or the raw region released), userdata grown into
// an adjacent root when its data can be kept, the installation proven, and the one-shot maintenance boot
// built once to prove the package supports it. Nothing is written.
func Prepare(r Request) (*Plan, error) {
	device, c := r.Device, r.Client
	if device.Readiness != "ready" || device.Existing != true {
		if device.Readiness == "ready" {
			// no container on the disk: a root outside its partition table, if the other slot boots Linux (G9c-3)
			linux, err := OtherSlotLinux(c, device.Slot)
			if err != nil {
				return nil, err
			}
			if linux {
				return prepareOutside(r)
			}
			// dikeckaan/mu5358-linux, which only UMS9632 models can have (INSTALLER-MIGRATION 7.5, C6): its
			// other slot's boot says nothing, its root's label does
			if device.Platform == "ums9632" && device.GPT != nil {
				disk, err := storage.DiskNode(device.Storage.String("NODE"))
				if err != nil {
					return nil, err
				}
				if root, err := evidence.FindMU5358(c, disk, device.GPT); err != nil {
					return nil, err
				} else if root != nil {
					return nil, evidence.RefuseMU5358(root)
				}
			}
		}
		return nil, fault.New(fault.Recovery, "Boot rooted Android with an installed internal partition / 请先启动有 root 的 Android，并确认存在内置 OpenWrt 分区")
	}
	if r.EraseCard != nil {
		return nil, fault.New(fault.Invalid, "This removal has no TF card to erase / 这次卸载没有要清空的 TF 卡")
	}
	inventory := device.Storage
	total := inventory.Int("DISK_SIZE")
	space, err := probe.ReadGPT(c, inventory)
	if err != nil {
		return nil, err
	}
	current := [2][]byte{space.First, space.Last}
	// this project's and upstream's partition is mu300root; a third-party one keeps its own name
	name := "mu300root"
	if n := inventory.String("ROOT_NAME"); n != "" {
		name = n
	}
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
	slotText := device.Slot
	profileName := r.Package.Profile
	proof, err := evidence.Installation{Client: c, Storage: inventory, Slot: slotText,
		Native:  profileName == "u30pro" || profileName == "f50pro",
		ReadGPT: func() (*gpt.Space, error) { return probe.ReadGPT(c, inventory) }, Recovery: r.Recovery,
		Notice: r.Notice}.Inspect(root)
	if err != nil {
		return nil, err
	}
	if proof.Source != "fusion" {
		if err := SameBootchain(c); err != nil {
			return nil, err
		}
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
	userdata := device.UserdataBytes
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
	var unavailable *PreservationUnavailable
	reason, action := "", "gap"
	volume, err := Volume(c, device, false)
	if err != nil {
		if fault.Of(err) != fault.Recovery || !expands {
			return nil, err
		}
		volume = &txn.Volume{Filesystem: "unknown"}
		reason = err.Error()
	}
	if expands {
		err := func() error {
			if reason != "" {
				return fault.New(fault.Invalid, "%s", reason)
			}
			if device.Encrypted == true && volume.Filesystem == "f2fs" {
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
				found, err := GrowthTools(r.Package.Path, volume.Filesystem)
				if err != nil {
					return err
				}
				tools, action = found, "grow-"+volume.Filesystem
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
				unavailable = &PreservationUnavailable{Reason: reason, Fingerprint: fingerprint}
			}
			action, tools = "reset", nil
		}
	}
	// what earlier installers left on Android, cleared once Android is verified (G9c-1); read only here
	leftovers, err := FindLeftovers(c)
	if err != nil {
		return nil, err
	}
	// a third-party installation is removed only with the user's MIGRATE, the root's systems other than
	// OpenWrt only with ERASE (INSTALLER-MIGRATION 7.6); both are asked before a reset of Android's data
	migrateAuthorized := false
	if proof.Source == "third-party" {
		fingerprint, err := Question(device, current, proof, "migrate_third_party")
		if err != nil {
			return nil, err
		}
		if r.Confirmed == nil || !r.Confirmed("migrate_third_party", fingerprint) {
			where := &Container{Kind: "partition", Name: root.Name, Label: proof.Label, Offset: root.Start * 512,
				Bytes: (root.End - root.Start + 1) * 512}
			if region {
				where.Kind, where.Name = "region", ""
			}
			return nil, &NeedsConfirmation{Kind: "migrate_third_party", Fingerprint: fingerprint, Container: where,
				Systems: proof.Systems}
		}
		migrateAuthorized = true
	}
	systemsAuthorized := false
	if len(proof.Others()) > 0 {
		fingerprint, err := Question(device, current, proof, "erase_systems")
		if err != nil {
			return nil, err
		}
		if r.Confirmed == nil || !r.Confirmed("erase_systems", fingerprint) {
			return nil, &NeedsConfirmation{Kind: "erase_systems", Fingerprint: fingerprint, Systems: proof.Systems}
		}
		systemsAuthorized = true
	}
	if unavailable != nil {
		return nil, unavailable
	}
	wipe := action == "reset"
	rootBytes := (root.End - root.Start + 1) * 512
	androidBytes := (data.End - data.Start + 1) * 512
	released := int64(0)
	if !expands {
		released = rootBytes
	}
	decided := &txn.Plan{Method: "uninstall", Target: inventory.String("ROOT"), Wipe: wipe, TwoStage: true,
		Offline: txn.Ref(true), DataAction: action, PreservationError: txn.Ref(reason), OpenWrtBytes: rootBytes,
		AndroidBytes: androidBytes, PreviousAndroidBytes: txn.Ref(userdata), ReclaimedBytes: txn.Ref(androidBytes - userdata),
		LayoutSource: "device", ReleasedUnallocatedBytes: txn.Ref(released), Leftovers: leftovers}
	hashes := map[string]string{}
	for _, t := range tools {
		hashes[t.Name] = shaHex(t.Data)
	}
	nodes := map[string]string{}
	for _, p := range space.Parts {
		switch p.Name {
		case "userdata", name, "misc", "boot_a", "boot_b":
			partNode, err := storage.PartNode(node, p.N)
			if err != nil {
				return nil, err
			}
			nodes[p.Name] = partNode
		}
	}
	state := &txn.Uninstall{Action: action, ResetAuthorized: wipe, SystemsAuthorized: systemsAuthorized,
		MigrateAuthorized: migrateAuthorized,
		Snapshots:         txn.Snapshots{Total: total, Front: space.Front, Tail: space.Tail}, RootStart: root.Start,
		RootSize: root.End - root.Start + 1, Nodes: nodes, Volume: volume, ToolHashes: hashes, InstallationEvidence: proof}
	if name != "mu300root" {
		state.RootName = name
	}
	if region {
		nodes[name] = node
		state.RootLayout = evidence.Layout
		decided.RootLayout, decided.RootOffsetBytes = evidence.Layout, txn.Ref(root.Start*512)
	}
	files := []File{{"before-first", current[0]}, {"before-last", current[1]}, {"after-first", after[0]}, {"after-last", after[1]}}
	return &Plan{Plan: decided, Uninstall: state, Files: files}, nil
}

func stringOf(v any) string { s, _ := v.(string); return s }

// Fingerprint is the evidence a reset authorization is bound to: the device, both GPT copies, the
// installation proof, the encryption, the data volume and the reason, as canonical JSON.
func Fingerprint(device probe.Device, layout [2][]byte, proof *txn.InstallationProof, volume *txn.Volume, reason string) (string, error) {
	evidenceMap := map[string]any{"cid": device.CID, "slot": device.Slot, "profile": device.Profile,
		"layout": []string{shaHex(layout[0]), shaHex(layout[1])}, "installation": proof,
		"encryption": []any{device.Encrypted, device.EncryptionState, device.EncryptionType},
		"volume":     volume, "reason": reason}
	text, err := canon.JSON(evidenceMap)
	if err != nil {
		return "", err
	}
	return shaHex(text), nil
}

// Question is the evidence a NeedsConfirmation's answer is bound to: the device, both GPT copies, the
// installation proof and the question KIND, as canonical JSON.
func Question(device probe.Device, layout [2][]byte, proof *txn.InstallationProof, kind string) (string, error) {
	text, err := canon.JSON(map[string]any{"cid": device.CID, "slot": device.Slot, "profile": device.Profile,
		"layout": []string{shaHex(layout[0]), shaHex(layout[1])}, "installation": proof, "question": kind})
	if err != nil {
		return "", err
	}
	return shaHex(text), nil
}

// IsPreservationUnavailable reports a PreservationUnavailable error.
func IsPreservationUnavailable(err error) (*PreservationUnavailable, bool) {
	var p *PreservationUnavailable
	return p, errors.As(err, &p)
}

// SameBootchain refuses an upstream or third-party removal whose slots' trustos or vbmeta differ
// (INSTALLER-MIGRATION 7.5, C4): a boot chain patched for a locked bootloader, or one an Android update left
// apart, which this release cannot tell from each other. This project's installer synchronizes them.
func SameBootchain(c *adb.Client) error {
	names := []string{"trustos_a", "trustos_b", "vbmeta_a", "vbmeta_b"}
	command := "sha256sum"
	for _, n := range names {
		command += " /dev/block/by-name/" + n
	}
	out, err := c.Shell(command, true, adb.DefaultTimeout)
	if err != nil {
		return err
	}
	sums := map[string]string{}
	for _, line := range sh.Lines(out) {
		fields := strings.Fields(line)
		if len(fields) == 2 && len(fields[0]) == 64 {
			sums[strings.TrimPrefix(fields[1], "/dev/block/by-name/")] = fields[0]
		}
	}
	if len(sums) != len(names) {
		return fault.New(fault.Invalid, "Cannot read the boot chain's digests / 无法读取启动链摘要")
	}
	if sums["trustos_a"] != sums["trustos_b"] || sums["vbmeta_a"] != sums["vbmeta_b"] {
		return evidence.Unsupported("The two slots' trustos or vbmeta differ: the boot chain may have been patched / 两槽的 trustos 或 vbmeta 不同，启动链可能被改过")
	}
	return nil
}
