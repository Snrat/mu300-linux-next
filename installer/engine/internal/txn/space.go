package txn

// Space is the disk's unallocated space as an expansion sees it: the disk's and userdata's sizes, all the
// unallocated bytes and how many an expansion can take, every gap, and userdata's node and storage kind.
type Space struct {
	DiskBytes        int64      `json:"disk_bytes"`
	UserdataBytes    int64      `json:"userdata_bytes"`
	UnallocatedBytes int64      `json:"unallocated_bytes"`
	RecoverableBytes int64      `json:"recoverable_bytes"`
	Gaps             []SpaceGap `json:"gaps"`
	UserdataNode     string     `json:"userdata_node"`
	StorageKind      string     `json:"storage_kind"`
}

// SpaceGap is one unallocated range, in sectors and in bytes, with what an expansion can take of it and
// why not more ("filesystem": an old filesystem is there, "not_adjacent": not right after userdata,
// "alignment": too small once aligned; "" when it can take the range).
type SpaceGap struct {
	Start            int64  `json:"start"`
	Sectors          int64  `json:"sectors"`
	StartBytes       int64  `json:"start_bytes"`
	Bytes            int64  `json:"bytes"`
	RecoverableBytes int64  `json:"recoverable_bytes"`
	Reason           string `json:"reason"`
}

// BootCheck is a temporary boot's check of the installed Linux boot in the other slot: its partition and
// SHA-256, to which the trial selection is bound, and on U30 Pro / F50 Pro the digests of the native
// containers and the partitions the trial uses. Required is a rebuild the plan would need (never planned
// by the Go engine).
type BootCheck struct {
	Version      int         `json:"version"`
	Required     bool        `json:"required"`
	Target       string      `json:"target"`
	Slot         string      `json:"slot"`
	AndroidSlot  string      `json:"android_slot"`
	BeforeSHA256 string      `json:"before_sha256"`
	NativeBefore *NativeBoot `json:"native_before,omitempty"`
	Targets      []string    `json:"targets,omitempty"`
}

// NativeBoot are the SHA-256 of a native Linux slot's vendor_boot, init_boot and dtbo.
type NativeBoot struct {
	VendorBoot string `json:"vendor_boot"`
	InitBoot   string `json:"init_boot"`
	DTBO       string `json:"dtbo"`
}
