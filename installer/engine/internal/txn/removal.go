package txn

// Snapshots are the GPT copies an uninstallation or an expansion saved before and after its edit: the
// disk's size in sectors, where the copies' ranges end (Front) and begin (Tail), and the four files'
// SHA-256 by name (before-first, before-last, after-first, after-last).
type Snapshots struct {
	Total     int64             `json:"total"`
	Front     int64             `json:"front"`
	Tail      int64             `json:"tail"`
	Checksums map[string]string `json:"checksums"`
}

// Growth is the progress an uninstallation and an expansion share: the Android boot they wait to see
// replaced (the planning boot until set), whether Android's data still has to grow, and the stock-Android
// pre-mount growth once it was armed.
type Growth struct {
	WaitBootID    string         `json:"wait_boot_id,omitempty"`
	GrowthPending bool           `json:"growth_pending,omitempty"`
	AndroidGrowth *AndroidGrowth `json:"android_growth,omitempty"`
}

// AndroidGrowth is a pre-mount growth's maintenance boot, armed in Android's own slot for one boot: the
// container it went into (boot, or init_boot on U30 Pro / F50 Pro), the SHA-256 of Android's own image
// and of the maintenance image, and (an expansion) whether Android's own image was verified restored.
type AndroidGrowth struct {
	Container    string `json:"container"`
	SourceSHA256 string `json:"source_sha256"`
	SHA256       string `json:"sha256"`
	Restored     bool   `json:"restored,omitempty"`
}

// Uninstall is a removal's state, the record's "uninstall": what its plan found and decided, then the
// removal's progress.
type Uninstall struct {
	// Action is what happens to Android's data: gap, reset, grow-ext4, grow-f2fs or grow-android-f2fs;
	// ResetAuthorized is the user's confirmation of a reset.
	Action          string `json:"action"`
	ResetAuthorized bool   `json:"reset_authorized"`
	// SystemsAuthorized is the user's ERASE of the systems other than OpenWrt the root holds, and
	// MigrateAuthorized the user's MIGRATE of a third-party installation (INSTALLER-MIGRATION 7.6).
	SystemsAuthorized bool `json:"systems_erase_authorized,omitempty"`
	MigrateAuthorized bool `json:"migrate_authorized,omitempty"`
	Snapshots
	// RootStart and RootSize are the root's sectors; RootLayout the layout of a raw region ("" for a
	// partition); RootName a third-party partition's GPT name ("" for mu300root).
	RootStart  int64  `json:"root_start"`
	RootSize   int64  `json:"root_size"`
	RootLayout string `json:"root_layout,omitempty"`
	RootName   string `json:"root_name,omitempty"`
	// Nodes are the block nodes of userdata, the root, misc and both boots, by name.
	Nodes map[string]string `json:"nodes"`
	// Volume is Android's data as the plan measured it, ToolHashes the growth tools' SHA-256 by name and
	// InstallationEvidence the proof that the root is this project's installation.
	Volume               *Volume            `json:"volume"`
	ToolHashes           map[string]string  `json:"tool_hashes"`
	InstallationEvidence *InstallationProof `json:"installation_evidence,omitempty"`

	// Recheck: an unfinished removal found again on its device, whose growth is checked once more.
	Recheck bool `json:"recheck,omitempty"`
	// Remote is the maintenance boot's staging folder; the SHA-256 are of the maintenance boot, Android's
	// boot and the trial selection the arm wrote, and of the Linux boot an explicit retry expects.
	Remote           string `json:"remote,omitempty"`
	BootSHA256       string `json:"boot_sha256,omitempty"`
	AndroidSHA256    string `json:"android_sha256,omitempty"`
	TrialSHA256      string `json:"trial_sha256,omitempty"`
	RetryLinuxSHA256 string `json:"retry_linux_sha256,omitempty"`
	// Armed: the maintenance boot and its selection were written.
	Armed bool `json:"armed,omitempty"`
	Growth
	// CurrentVolume is Android's data as a retry found it; IdentityChanged that it was another filesystem.
	CurrentVolume   *Volume `json:"current_volume,omitempty"`
	IdentityChanged bool    `json:"identity_changed,omitempty"`
	// GrowthBeforeBC and GrowthTrial are a re-armed growth's boot selection before and after (hex).
	GrowthBeforeBC string `json:"growth_before_bc,omitempty"`
	GrowthTrial    string `json:"growth_trial,omitempty"`

	// Outside is a removal whose root is outside the disk's partition table (the TF card or the userdata
	// image): no maintenance boot, all of it done from Android (INSTALLER-MIGRATION 7.6, G9c-3).
	Outside *OutsideRemoval `json:"outside,omitempty"`
}

// Outside is a root outside the disk's partition table (INSTALLER-MIGRATION 7.6, G9c-3): Kind "tf", the
// TF card's node (Card its identity), or "image", this project's userdata image file; its size in bytes.
type Outside struct {
	Kind  string      `json:"kind"`
	Path  string      `json:"path"`
	Bytes int64       `json:"bytes"`
	Card  *TFIdentity `json:"card,omitempty"`
}

// OutsideRemoval is the removal of an Outside root: the Linux slot's boot as the plan proved it
// (LinuxSHA256), whether the card is erased (the user's ERASE), and an image's earlier copy (Extra) that
// goes with it.
type OutsideRemoval struct {
	Outside
	LinuxSHA256 string   `json:"linux_sha256"`
	Erase       bool     `json:"erase,omitempty"`
	Extra       []string `json:"extra,omitempty"`
}

// Region reports whether the removal releases an upstream raw region (not a partition).
func (u *Uninstall) Region() bool { return u.RootLayout != "" }

// RootPartition is the GPT name of a partition root: a third party's own name, else mu300root.
func (u *Uninstall) RootPartition() string {
	if u.RootName != "" {
		return u.RootName
	}
	return "mu300root"
}

// Expand is an expansion's state, the record's "expand": what its plan found and decided, then its progress.
type Expand struct {
	// Action is reset, grow-android-f2fs or grow-online-ext4; ResetAuthorized as for a removal.
	Action          string `json:"action"`
	ResetAuthorized bool   `json:"reset_authorized"`
	Snapshots
	// UserdataStart is userdata's first sector, MappingOverhead the bytes of userdata its mapping does not
	// cover, and BCBSHA256 the bootloader message before the expansion.
	UserdataStart   int64  `json:"userdata_start"`
	MappingOverhead int64  `json:"mapping_overhead"`
	BCBSHA256       string `json:"bcb_sha256"`
	// Volume is Android's data as the plan measured it, ToolHashes the growth tools' SHA-256 by name.
	Volume     *Volume           `json:"volume"`
	ToolHashes map[string]string `json:"tool_hashes"`

	// Committed: the grown table was written and read back. ResetArmed: stock recovery's data wipe was
	// requested. ResetOffer: the erase-data choice offered after the growth failed.
	Committed  bool   `json:"committed,omitempty"`
	ResetArmed bool   `json:"reset_armed,omitempty"`
	ResetOffer *Offer `json:"reset_offer,omitempty"`
	Growth
}

// Offer is the reset offer of an expansion (nil when there is none).
func (x *Expand) Offer() *Offer {
	if x == nil {
		return nil
	}
	return x.ResetOffer
}
