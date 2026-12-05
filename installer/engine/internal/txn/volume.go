package txn

// Volume is Android's data volume as an operation read it: the device its data is mounted from (userdata
// or a mapping over it), the mapping's and the filesystem's sizes, the filesystem and its UUID, and what
// the mapping takes of userdata. AndroidGrowth is the stock Android pre-mount F2FS resize evidence, when a
// removal or an expansion inspected it.
type Volume struct {
	Source          string       `json:"source"`
	MappedBytes     int64        `json:"mapped_bytes"`
	FilesystemBytes int64        `json:"filesystem_bytes"`
	Filesystem      string       `json:"filesystem"`
	UUID            string       `json:"uuid"`
	MappingOverhead int64        `json:"mapping_overhead"`
	AndroidGrowth   *GrowthProof `json:"android_growth,omitempty"`
}

// GrowthProof is the evidence that stock Android grows its F2FS before mounting it: the format (1), the
// userdata partition under the mapping, "raw" when the F2FS is on userdata itself (no mapping), the
// filesystem manager that runs the resizer and both binaries' SHA-256.
type GrowthProof struct {
	Version       int    `json:"version"`
	Slave         string `json:"slave"`
	MappingKind   string `json:"mapping_kind,omitempty"`
	Manager       string `json:"manager,omitempty"`
	ManagerSHA256 string `json:"manager_sha256,omitempty"`
	ResizerSHA256 string `json:"resizer_sha256,omitempty"`
}

// SameGrowth reports the same growth evidence (or none on both sides).
func SameGrowth(a, b *GrowthProof) bool {
	return a == nil && b == nil || a != nil && b != nil && *a == *b
}

// OnlineEligibility is whether Android can shrink its data online, as a plan read it: unavailable with the
// Reason, or available with the Volume and its F2FS geometry (blocks, blocks per section, UUID).
type OnlineEligibility struct {
	Available     bool    `json:"available"`
	Reason        string  `json:"reason,omitempty"`
	Volume        *Volume `json:"volume,omitempty"`
	Blocks        int64   `json:"blocks,omitempty"`
	SectionBlocks int64   `json:"section_blocks,omitempty"`
	UUID          string  `json:"uuid,omitempty"`
}
