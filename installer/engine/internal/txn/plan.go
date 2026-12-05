package txn

import (
	"bytes"
	"encoding/json"
)

// Plan is what an operation decided before it writes anything: the record's "plan". Every plan has the
// method, target, the erase and two-stage decisions, the OpenWrt and Android sizes and whether OpenWrt grows.
// An installation adds its data impact and, by method, its own targets and geometry; a removal (uninstall,
// expand) adds what happens to Android's data and the sizes it changes. A pointer field is written when
// set (also as zero); a plain optional field when it is not its zero value.
type Plan struct {
	Method       string `json:"method"`
	Target       string `json:"target"`
	Wipe         bool   `json:"wipe"`
	TwoStage     bool   `json:"two_stage"`
	OpenWrtBytes int64  `json:"openwrt_bytes"`
	AndroidBytes int64  `json:"android_bytes"`
	Grow         bool   `json:"grow"`
	// Offline: the work happens outside Android (a shrink or a removal); false once an online resize
	// was verified, and for an expansion.
	Offline *bool `json:"offline,omitempty"`

	// An installation's data impact (its method).
	DataImpact string `json:"data_impact,omitempty"`
	// Temporary: a temporary boot.
	Temporary bool `json:"temporary,omitempty"`
	// TargetIdentity binds a TF installation to its card.
	TargetIdentity *TFIdentity `json:"target_identity,omitempty"`
	// GapStart is the first sector of the free space (or the reclaimed space) the root goes into.
	GapStart *int64 `json:"gap_start,omitempty"`
	// ShrinkStrategy "online-f2fs": Android shrinks its data online first, to NewSectors and TargetBlocks.
	ShrinkStrategy string `json:"shrink_strategy,omitempty"`
	NewSectors     int64  `json:"new_sectors,omitempty"`
	TargetBlocks   int64  `json:"target_blocks,omitempty"`
	// OnlineUnavailable is why an online shrink was not possible (the shrink then erases Android's data).
	OnlineUnavailable string `json:"online_unavailable,omitempty"`
	// BootCheck is a temporary boot's check of the installed boot.
	BootCheck *BootCheck `json:"boot_check,omitempty"`

	// A removal's data action and why Android's data could not be kept ("" when it is).
	DataAction           string  `json:"data_action,omitempty"`
	PreservationError    *string `json:"preservation_error,omitempty"`
	PreviousAndroidBytes *int64  `json:"previous_android_bytes,omitempty"`
	ReclaimedBytes       *int64  `json:"reclaimed_bytes,omitempty"`
	// An uninstallation's evidence source, the unallocated space it releases and the upstream region's layout.
	LayoutSource             string `json:"layout_source,omitempty"`
	ReleasedUnallocatedBytes *int64 `json:"released_unallocated_bytes,omitempty"`
	RootLayout               string `json:"root_layout,omitempty"`
	RootOffsetBytes          *int64 `json:"root_offset_bytes,omitempty"`
	// Container is where a removal's root lies when it is outside the disk's partition table: "tf" (the
	// TF card) or "image" (the userdata image); EraseCard that the card is erased too (G9c-3).
	Container string `json:"container,omitempty"`
	EraseCard bool   `json:"erase_card,omitempty"`
	// ContinuingRemoval: the plan continues a removal an earlier run armed.
	ContinuingRemoval bool `json:"continuing_removal,omitempty"`
	// Leftovers are what earlier installers left on Android that a removal clears once Android is verified
	// (INSTALLER-MIGRATION 7.4, G9c-1): the exact items the plan found.
	Leftovers []Leftover `json:"leftovers,omitempty"`
	// Space is an expansion's reclaimable space.
	Space *Space `json:"space,omitempty"`
}

// Ref is a pointer to V, for the plan's fields that are written also as zero.
func Ref[T any](v T) *T { return &v }

// Deref is *P, or the zero value for nil.
func Deref[T any](p *T) T {
	if p == nil {
		var zero T
		return zero
	}
	return *p
}

// decodePlan is the plan a record keeps: nil for an empty object (an operation without a plan), an error
// for an unknown key or a value of another type.
func decodePlan(data json.RawMessage) (*Plan, error) {
	var empty map[string]json.RawMessage
	if err := json.Unmarshal(data, &empty); err != nil {
		return nil, err
	}
	if len(empty) == 0 {
		return nil, nil
	}
	d := json.NewDecoder(bytes.NewReader(data))
	d.DisallowUnknownFields()
	var p Plan
	if err := d.Decode(&p); err != nil {
		return nil, err
	}
	return &p, nil
}

// Leftover is one item an earlier installer left on Android: a Magisk module ("module", its id: marked
// for Magisk to remove at its next boot), a file ("file") or an empty mount point ("dir"), by path.
type Leftover struct {
	Kind string `json:"kind"`
	Path string `json:"path"`
}
