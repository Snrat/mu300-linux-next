package txn

import "github.com/Snrat/mu300-linux-next/installer/engine/internal/storage"

// Preparation is the first stage of an installation that erases Android data, kept in the record
// ("prepared") until the second stage has written the root: what the offline preparation was asked to do
// (the storage identity, userdata's new size, the root's, the token the prepared root carries), and what
// binds the second stage to it (the package's payload and manifest, the device's build and stock boot).
type Preparation struct {
	// State is "prepared-request" until the root is written and verified, then "installed".
	State       string `json:"state"`
	Serial      string `json:"serial"`
	AndroidSlot string `json:"android_slot"`
	// Storage is the storage inventory the preparation saw, in its keys' order.
	Storage         storage.Inventory `json:"storage"`
	Target          int64             `json:"target"`
	Need            int64             `json:"need"`
	Token           string            `json:"token"`
	Package         string            `json:"package"`
	PayloadIdentity string            `json:"payload_identity"`
	VendorIdentity  *VendorIdentity   `json:"vendor_identity"`
}

// VendorIdentity is the Android a generic boot was bound to: its stock boot, build fingerprint and
// product profile. An installation keeps the one it approved ("generic_device"), a preparation the one it saw.
type VendorIdentity struct {
	StockSHA256 string `json:"stock_sha256"`
	Build       string `json:"build"`
	Profile     string `json:"profile"`
}

// Hotspot is the hotspot an installation set up: where its name came from ("user", "android" or
// "generated"), the name, the model and, for a generated one, how the first boot names it.
type Hotspot struct {
	Source      string `json:"source"`
	SSID        string `json:"ssid"`
	Model       string `json:"model"`
	SSIDPattern string `json:"ssid_pattern,omitempty"`
}

// Secrets are an installation's hotspot password until it completes, then the password's fingerprint (the
// first 8 hex digits of its SHA-256; contract D6).
type Secrets struct {
	WifiKey            string `json:"wifi_key,omitempty"`
	WifiKeyFingerprint string `json:"wifi_key_fingerprint,omitempty"`
}

// ModelApproval is the user's "yes" to a model mismatch, bound to the package, device and method by
// Fingerprint.
type ModelApproval struct {
	Fingerprint  string  `json:"fingerprint"`
	Confirmation string  `json:"confirmation"`
	ConfirmedAt  float64 `json:"confirmed_at"`
}

// Extension is an extension package the installation places in the image: its id, version and manifest
// digest, and the file it was imported from with that file's SHA-256. A package taken from a bundle (D66)
// names the bundle as its file and its own name there as Member; SHA256 is then the package's.
type Extension struct {
	ID             string `json:"id"`
	Version        string `json:"version"`
	ManifestSHA256 string `json:"manifest_sha256"`
	File           string `json:"file"`
	Member         string `json:"member,omitempty"`
	SHA256         string `json:"sha256"`
}

// CapacityCheck is the final check of the installed root's ext4 capacity on the running OpenWrt.
type CapacityCheck struct {
	Device          string `json:"device"`
	FilesystemBytes int64  `json:"filesystem_bytes"`
	AllocatedBytes  int64  `json:"allocated_bytes"`
	ExpectedBytes   int64  `json:"expected_bytes"`
	Grow            bool   `json:"grow"`
	Adapter         string `json:"adapter"`
	Model           string `json:"model"`
	Method          string `json:"method"`
	// Status is "checking", then "verified" or "mismatch".
	Status string `json:"status"`
}

// AndroidCapacityCheck is a removal's final check of Android's data volume: what the volume reads (its
// mapping, filesystem and their sizes) and the mapped size it must have.
type AndroidCapacityCheck struct {
	Source              string `json:"source"`
	MappedBytes         int64  `json:"mapped_bytes"`
	FilesystemBytes     int64  `json:"filesystem_bytes"`
	Filesystem          string `json:"filesystem"`
	MappingOverhead     int64  `json:"mapping_overhead"`
	ExpectedMappedBytes int64  `json:"expected_mapped_bytes"`
}

// TransportChange is a removal moved to another connection of the same device: the serial it had until then.
type TransportChange struct {
	Serial    string  `json:"serial"`
	ChangedAt float64 `json:"changed_at"`
}

// InstallationProof is the proof that a root is a completed installation, read before a removal is
// planned and again before it writes: where it came from (Source: "fusion" for this project's
// installations, "upstream" for upstream MU300's, "third-party" for another; INSTALLER-MIGRATION 7.6), the
// Linux boot's header and ramdisk, the root's superblock and its marker files (path to SHA-256), the
// systems the root holds, whether the boot was a native removal's maintenance boot, the upstream system the
// selector chose, an upstream region's first 4 KiB, and a third-party container's label and folders.
type InstallationProof struct {
	Version            int               `json:"version"`
	Source             string            `json:"source"`
	BootHeaderSHA256   string            `json:"boot_header_sha256"`
	RamdiskSHA256      string            `json:"ramdisk_sha256"`
	SuperblockSHA256   string            `json:"superblock_sha256"`
	Markers            map[string]string `json:"markers"`
	Systems            []SystemProof     `json:"systems"`
	Maintenance        bool              `json:"maintenance,omitempty"`
	UpstreamOS         string            `json:"upstream_os,omitempty"`
	RegionHeaderSHA256 string            `json:"region_header_sha256,omitempty"`
	// Label and MarkerDirs are a third-party container's ext4 label and hidden folders.
	Label      string   `json:"label,omitempty"`
	MarkerDirs []string `json:"marker_dirs,omitempty"`
	// LeftoverHeader is the sector of an old ext4 header inside an upstream region's filesystem, left by
	// upstream's making room (INSTALLER-MIGRATION 7.6, M2); 0 for none.
	LeftoverHeader int64 `json:"leftover_header,omitempty"`
	// Outside is a root outside the disk's partition table: the TF card or the userdata image (G9c-3).
	Outside *Outside `json:"outside,omitempty"`
}

// SystemProof is a system the root holds: its directory ("/" for the root itself, else "/name"), the
// identity its os-release (or, without one, its openwrt_release) gives, and that file's path below the
// directory, symlinks followed, and SHA-256.
type SystemProof struct {
	Directory string `json:"directory"`
	Name      string `json:"name"`
	ID        string `json:"id"`
	Version   string `json:"version"`
	File      string `json:"file"`
	SHA256    string `json:"sha256"`
}

// OpenWrt reports whether the system is OpenWrt.
func (s SystemProof) OpenWrt() bool { return s.ID == "openwrt" }

// Others are the systems the proof lists that are not OpenWrt: removing them needs the user's ERASE.
func (p *InstallationProof) Others() []SystemProof {
	var others []SystemProof
	for _, s := range p.Systems {
		if !s.OpenWrt() {
			others = append(others, s)
		}
	}
	return others
}
