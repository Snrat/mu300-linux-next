package gui

import (
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/service"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// Backend is what the graphical installer needs of the engine. The engine adapter (engine.go) calls the
// service layer in this process; the tests use a fake device and service. Every call except SetEvents may
// block (the model runs them in the background); the events arrive in the engine's goroutines.
type Backend interface {
	// SetEvents receives the engine's events: kind "transaction" (a record's public snapshot), "transfer",
	// "log" and "notice". The function must not block.
	SetEvents(func(kind string, data any))
	// Bundle reads the package at the installer's root without a device: its signer, release and products.
	Bundle() BundleInfo
	// StateDir is the folder of the records and backups.
	StateDir() string

	Devices() ([]adb.Device, error)
	ConnectADB(address string) (adb.Connected, error)
	DisconnectADB(serial string) (adb.Connected, error)

	// SelectPackage verifies the root's package (a bundle's product composed for SERIAL).
	SelectPackage(serial string, allowUnsigned bool) (*txn.Package, error)
	Probe(serial, method string) (*txn.Device, error)
	ImportExtensions(paths []string, allowUnsigned bool) ([]service.Imported, error)
	Plan(req service.PlanRequest) (*service.Planned, error)
	Run(req service.RunRequest) error
	Cancel() (requested, deferred bool, err error)
	CanClose() bool
	VerifyOpenWrt(id, host, password string) error
	RebootDevice(id string) error
	// OnlineFallback and ExpandReset accept a run's erase-data offer (typed yes): the record's plan becomes
	// the reviewed erase-data plan, which still needs its own confirmation. Nothing is written.
	OnlineFallback(id, nonce string) (*Snapshot, error)
	ExpandReset(id, nonce string) (*Snapshot, error)

	// Records are every record's public snapshot, newest first.
	Records() []*Snapshot
	// RecordEntries are the records with their size, for the record manager.
	RecordEntries() ([]RecordEntry, error)
	Export(id, path string) (string, error)
	Import(directory string) (*Snapshot, error)
	Delete(id string) error
	Diagnostics(id string) (string, error)

	// HostKey reads the SSH host key of HOST without logging in.
	HostKey(host string) (HostKey, error)
	// Remote runs an update or a rollback over SSH; it asks and reports through UI.
	Remote(req RemoteRequest, ui RemoteUI) error
}

// BundleInfo is the installer's package as the home page shows it.
type BundleInfo struct {
	Path     string
	Bundle   bool     // a Fusion bundle (products for several models) rather than an extracted package
	Signer   string   // "" when unsigned
	Version  string   // the release version, "" when unknown
	Products []string // the bundle's products, or the package's profile
	Err      string   // why the package cannot be used
}

// RecordEntry is one record of the record manager.
type RecordEntry struct {
	Record  *Snapshot
	Bytes   int64
	Files   int64
	Running bool
}

// HostKey is a device's SSH host key: the engine's fingerprint (hex SHA-256 of the key, which the
// session binds) and the OpenSSH form a user compares with the device ("SHA256:" and base64).
type HostKey struct {
	Type        string
	Fingerprint string
	OpenSSH     string
}

// RemoteRequest is an update or rollback over SSH: MODE "update" or "rollback", the device's address, the
// host key fingerprint the user accepted (every login must present it) and the extension packages an
// update gives the new system.
type RemoteRequest struct {
	Mode          string
	Host          string
	Fingerprint   string
	Extensions    []string
	AllowUnsigned bool
}

// RemoteUI is how a remote session asks and reports: the progress lines, the root password (asked again
// after a wrong one) and the typed confirmation (yes) before anything changes.
type RemoteUI interface {
	Say(line string)
	Password(prompt string) (string, error)
	Confirm(prompt string) (string, error)
}
