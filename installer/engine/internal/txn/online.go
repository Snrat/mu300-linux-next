package txn

// OnlineShrink is an online F2FS resize's progress, the record's "online_shrink". It is saved once the
// resize's recovery files are (State "prepared") and updated at each step: "started" when the device
// worker is launched, "gpt-committed" once the smaller table is in place and Android must restart,
// "verified" when the reclaimed range was checked, and "declined" when the user chose the erase-data plan
// instead.
type OnlineShrink struct {
	State string `json:"state"`
	// Front and Tail are where the GPT copies' ranges end and begin, in sectors; Sectors is the disk's size.
	Front   int64 `json:"front"`
	Tail    int64 `json:"tail"`
	Sectors int64 `json:"sectors"`
	// OldBlocks and UUID are the F2FS filesystem before the resize, BootID the Android boot the resize was
	// prepared in and CommitBootID the one its table was committed in (BootID until it is set).
	OldBlocks    int64  `json:"old_blocks"`
	UUID         string `json:"uuid"`
	BootID       string `json:"boot_id"`
	CommitBootID string `json:"commit_boot_id,omitempty"`
	// OriginalPlan is the plan before the verified resize changed its target.
	OriginalPlan *Plan `json:"original_plan"`
	// Files are the recovery files' SHA-256, by name.
	Files map[string]string `json:"files"`
	// The plan's allocation: userdata's new size in sectors, the filesystem's in blocks, the root's first
	// sector and Android's bytes.
	NewSectors   int64 `json:"new_sectors"`
	TargetBlocks int64 `json:"target_blocks"`
	GapStart     int64 `json:"gap_start"`
	AndroidBytes int64 `json:"android_bytes"`
	// ReclaimedHeaders are the old filesystem headers saved (and then erased) in the reclaimed range, by
	// their first sector.
	ReclaimedHeaders map[string]ReclaimedHeader `json:"reclaimed_headers,omitempty"`
}

// ReclaimedHeader is a saved filesystem header: its backup's SHA-256, the filesystem and the bytes saved.
type ReclaimedHeader struct {
	SHA256 string `json:"sha256"`
	Kind   string `json:"kind"`
	Bytes  int64  `json:"bytes"`
}

// Phase is the resize's state, "" before it is prepared.
func (j *OnlineShrink) Phase() string {
	if j == nil {
		return ""
	}
	return j.State
}

// CommittedIn is the Android boot the smaller table was committed in.
func (j *OnlineShrink) CommittedIn() string {
	if j.CommitBootID != "" {
		return j.CommitBootID
	}
	return j.BootID
}

// Offer is a choice the operation waits for (the record's "online_fallback", an expansion's
// "reset_offer"): "awaiting" with its nonce and reason until the user confirms it ("confirmed"; an
// expansion's offer also notes when).
type Offer struct {
	State       string   `json:"state"`
	Nonce       string   `json:"nonce"`
	Reason      string   `json:"reason"`
	ConfirmedAt *float64 `json:"confirmed_at,omitempty"`
}

// Awaiting reports whether the offer waits for the user.
func (o *Offer) Awaiting() bool { return o != nil && o.State == "awaiting" }
