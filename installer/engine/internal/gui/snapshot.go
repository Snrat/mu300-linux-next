package gui

import (
	"encoding/json"
	"errors"
	"strings"
)

// Snapshot is what the screens read of a record's public snapshot (txn.Public): the engine's events and
// answers, decoded leniently (a field of another type stays empty; the engine decides, the screens only
// show).
type Snapshot struct {
	ID              string     `json:"id"`
	Status          string     `json:"status"`
	Stage           string     `json:"stage"`
	Revision        int64      `json:"revision"`
	Updated         float64    `json:"updated"`
	StageStartedAt  *float64   `json:"stage_started_at"`
	StageFinishedAt *float64   `json:"stage_finished_at"`
	Details         Details    `json:"details"`
	Unsafe          bool       `json:"unsafe"`
	CancelRequested bool       `json:"cancel_requested"`
	Error           *Failure   `json:"error"`
	Result          *Result    `json:"result"`
	Choices         Choices    `json:"choices"`
	Package         Package    `json:"package"`
	Device          DeviceInfo `json:"device"`
	Plan            *PlanInfo  `json:"plan"`
	OnlineFallback  *Offer     `json:"online_fallback"`
	Uninstall       *struct {
		Armed                bool `json:"armed"`
		InstallationEvidence *struct {
			Source string `json:"source"`
		} `json:"installation_evidence"`
	} `json:"uninstall"`
	Expand        *ExpandInfo `json:"expand"`
	ModelOverride *struct {
		Confirmation string `json:"confirmation"`
	} `json:"model_override"`
	Extensions []struct {
		ID      string `json:"id"`
		Version string `json:"version"`
	} `json:"extensions"`
}

// Details are a stage's details; only the ones the screens show.
type Details struct {
	Host              string
	Tool              string
	RebootManually    *bool
	BootConfirmed     bool
	VerificationError string
	ConnectionState   string
}

// UnmarshalJSON reads the known keys of their types and ignores the rest.
func (d *Details) UnmarshalJSON(data []byte) error {
	var m map[string]any
	if err := json.Unmarshal(data, &m); err != nil {
		return nil
	}
	text := func(key string) string { s, _ := m[key].(string); return s }
	d.Host, d.Tool = text("host"), text("tool")
	d.VerificationError, d.ConnectionState = text("verification_error"), text("connection_state")
	if b, ok := m["reboot_manually"].(bool); ok {
		d.RebootManually = &b
	}
	d.BootConfirmed, _ = m["boot_confirmed"].(bool)
	return nil
}

// Failure is a failed operation's error.
type Failure struct {
	Code      string `json:"code"`
	Message   string `json:"message"`
	Retryable *bool  `json:"retryable"`
}

// Result is a completed operation's result.
type Result struct {
	FilesystemBytes          int64    `json:"filesystem_bytes"`
	URL                      string   `json:"url"`
	BackupDirectory          string   `json:"backup_directory"`
	Hotspot                  *Hotspot `json:"hotspot"`
	DataPreserved            *bool    `json:"data_preserved"`
	ResetVerified            bool     `json:"reset_verified"`
	PriorDataIdentityChanged bool     `json:"prior_data_identity_changed"`
}

// Hotspot is the hotspot an installation set up; Password is set only in the completion snapshot of a
// generated hotspot (contract D6).
type Hotspot struct {
	Source      string `json:"source"`
	SSID        string `json:"ssid"`
	SSIDPattern string `json:"ssid_pattern"`
	Password    string `json:"password"`
}

// Choices are the record's choices.
type Choices struct {
	Method      string   `json:"method"`
	Host        string   `json:"host"`
	HotspotSSID string   `json:"hotspot_ssid"`
	APN         string   `json:"apn"`
	Extensions  []string `json:"extensions"`
	Wipe        bool     `json:"wipe"`
}

// Package is the record's package.
type Package struct {
	Path           string `json:"path"`
	Name           string `json:"name"`
	Adapter        string `json:"adapter"`
	Profile        string `json:"profile"`
	Kernel         string `json:"kernel"`
	ReleaseVersion string `json:"release_version"`
	Signer         string `json:"signer"`
}

// DeviceInfo is the record's device; the serial is reduced to its last four characters.
type DeviceInfo struct {
	Serial string `json:"serial"`
	Model  string `json:"model"`
	Board  string `json:"board"`
	System string `json:"system"`
	Slot   string `json:"slot"`
}

// PlanInfo is what the plan decided.
type PlanInfo struct {
	Method                   string `json:"method"`
	Target                   string `json:"target"`
	Wipe                     bool   `json:"wipe"`
	TwoStage                 bool   `json:"two_stage"`
	OpenWrtBytes             int64  `json:"openwrt_bytes"`
	AndroidBytes             int64  `json:"android_bytes"`
	Grow                     bool   `json:"grow"`
	Offline                  *bool  `json:"offline"`
	GapStart                 *int64 `json:"gap_start"`
	ShrinkStrategy           string `json:"shrink_strategy"`
	OnlineUnavailable        string `json:"online_unavailable"`
	DataAction               string `json:"data_action"`
	PreservationError        string `json:"preservation_error"`
	PreviousAndroidBytes     *int64 `json:"previous_android_bytes"`
	ReclaimedBytes           *int64 `json:"reclaimed_bytes"`
	LayoutSource             string `json:"layout_source"`
	ReleasedUnallocatedBytes *int64 `json:"released_unallocated_bytes"`
	RootLayout               string `json:"root_layout"`
	RootOffsetBytes          *int64 `json:"root_offset_bytes"`
	Container                string `json:"container"`
	EraseCard                bool   `json:"erase_card"`
	ContinuingRemoval        bool   `json:"continuing_removal"`
	Leftovers                []struct {
		Kind string `json:"kind"`
		Path string `json:"path"`
	} `json:"leftovers"`
	BootCheck *struct {
		Required bool     `json:"required"`
		Reason   string   `json:"reason"`
		Target   string   `json:"target"`
		Targets  []string `json:"targets"`
	} `json:"boot_check"`
}

// Offer is an erase-data offer a run left for the user.
type Offer struct {
	State  string `json:"state"`
	Nonce  string `json:"nonce"`
	Reason string `json:"reason"`
}

// Awaiting reports an offer that waits for the user's answer.
func (o *Offer) Awaiting() bool { return o != nil && o.State == "awaiting" }

// ExpandInfo is an expansion's state.
type ExpandInfo struct {
	Committed  bool   `json:"committed"`
	ResetArmed bool   `json:"reset_armed"`
	ResetOffer *Offer `json:"reset_offer"`
}

// DecodeSnapshot reads a public snapshot (a map the engine emitted or returned, or JSON bytes).
func DecodeSnapshot(data any) (*Snapshot, error) {
	raw, ok := data.([]byte)
	if !ok {
		var err error
		if raw, err = json.Marshal(data); err != nil {
			return nil, err
		}
	}
	s := &Snapshot{}
	if err := json.Unmarshal(raw, s); err != nil {
		var typeErr *json.UnmarshalTypeError
		if !errors.As(err, &typeErr) {
			return nil, err
		}
	}
	if s.ID == "" {
		return nil, errors.New("not a record")
	}
	return s, nil
}

// Terminal reports a finished operation: completed, failed or cancelled.
func (s *Snapshot) Terminal() bool {
	return s.Status == "completed" || s.Status == "failed" || s.Status == "cancelled"
}

// Waiting reports an operation that waits for the user or the device.
func (s *Snapshot) Waiting() bool { return strings.HasPrefix(s.Status, "waiting") }

// Retryable reports whether a failed operation may be continued.
func (s *Snapshot) Retryable() bool {
	return s.Error == nil || s.Error.Retryable == nil || *s.Error.Retryable
}

// Resumable is the command line's resumable: everything but a completed operation and an unconfirmed plan.
func (s *Snapshot) Resumable() bool { return s.Status != "completed" && s.Status != "ready" }

// Unfinished is the command line's unfinished: an operation that is neither finished nor a mere plan;
// while one exists, no new operation starts.
func (s *Snapshot) Unfinished() bool { return !s.Terminal() && s.Status != "ready" }

// ExpandOffer is the expansion's reset offer, nil when there is none.
func (s *Snapshot) ExpandOffer() *Offer {
	if s.Expand == nil {
		return nil
	}
	return s.Expand.ResetOffer
}

// PendingOffer is the erase-data offer that waits for the user: the online-shrink fallback or the
// expansion's reset, with its kind.
func (s *Snapshot) PendingOffer() (string, *Offer) {
	if s.OnlineFallback.Awaiting() {
		return "online_fallback", s.OnlineFallback
	}
	if o := s.ExpandOffer(); o.Awaiting() {
		return "expand_reset", o
	}
	return "", nil
}

// Short is the record's ID as the lists show it.
func (s *Snapshot) Short() string {
	if len(s.ID) > 8 {
		return s.ID[:8]
	}
	return s.ID
}

// Migrated reports a removal of upstream's or a third party's installation: the first half of a
// migration, after which a new Fusion installation follows (INSTALLER-MIGRATION 7.4, G9c-2).
func (s *Snapshot) Migrated() bool {
	if s == nil || s.Uninstall == nil || s.Uninstall.InstallationEvidence == nil {
		return false
	}
	source := s.Uninstall.InstallationEvidence.Source
	return source == "upstream" || source == "third-party"
}
