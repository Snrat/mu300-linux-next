package txn

import (
	"bytes"
	"encoding/json"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
)

// Package is a verified package as the engine and its records know it: what it is (adapter, product
// profile, layout, kernel and release), where it is, the checksums its payloads were verified against
// and, for a Fusion bundle's product, the device it was selected for and the bundle's signer.
type Package struct {
	Adapter string `json:"adapter"`
	// BootPayload is the generic boot payload's descriptor (format 3 packages), nil otherwise.
	BootPayload *BootPayload `json:"boot_payload,omitempty"`
	Kernel      string       `json:"kernel"`
	Layout      string       `json:"layout"`
	Name        string       `json:"name"`
	Path        string       `json:"path"`
	// Payloads are the SHA-256 checksums the package's payloads were verified against, by file name.
	Payloads map[string]string `json:"payloads"`
	Profile  string            `json:"profile"`
	Protocol int               `json:"protocol"`
	// ReleaseVersion is the release's image version, "" for a package without a release description.
	ReleaseVersion string `json:"release_version,omitempty"`
	// SelectionSerial is the device a bundle's product was selected for, "" for an extracted package.
	SelectionSerial string `json:"selection_serial,omitempty"`
	// Signer is the bundle's signer, "" when unsigned or not a bundle (contract D37).
	Signer string `json:"signer,omitempty"`
}

// BootPayload is the descriptor of a generic boot payload: its format and file.
type BootPayload struct {
	Format int    `json:"format"`
	Path   string `json:"path"`
}

// Generic reports a generic boot payload (the device's own stock boot carries it).
func (id *Package) Generic() bool { return id.BootPayload != nil }

// DecodePackage is the Package a record keeps (a decoded JSON object): an error for an unknown key, a
// value of another type or no adapter.
func DecodePackage(v any) (Package, error) {
	bad := fault.New(fault.Invalid, "The record's package is damaged / 记录中的安装包信息已损坏")
	if _, ok := v.(map[string]any); !ok {
		return Package{}, bad
	}
	data, err := json.Marshal(v)
	if err != nil {
		return Package{}, bad
	}
	d := json.NewDecoder(bytes.NewReader(data))
	d.DisallowUnknownFields()
	var id Package
	if err := d.Decode(&id); err != nil || id.Adapter == "" {
		return Package{}, bad
	}
	return id, nil
}
