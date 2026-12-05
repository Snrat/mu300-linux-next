package gui

import (
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

func TestSnapshotOfPublicRecord(t *testing.T) {
	r := record("abc123456789", "waiting_user", "openwrt_boot", "part")
	r.Details = map[string]any{"host": "10.0.0.1", "reboot_manually": true, "verification_error": nil, "tool": 7}
	r.Error = map[string]any{"message": "x", "retryable": false}
	r.OnlineFallback = &txn.Offer{State: "awaiting", Nonce: "n", Reason: "why"}
	s, err := DecodeSnapshot(txn.Public(r))
	if err != nil {
		t.Fatal(err)
	}
	if s.Device.Serial != "••••1234" {
		t.Fatalf("the public serial is redacted: %q", s.Device.Serial)
	}
	if s.Details.Host != "10.0.0.1" || s.Details.RebootManually == nil || !*s.Details.RebootManually || s.Details.Tool != "" {
		t.Fatalf("details %+v (a value of another type stays empty)", s.Details)
	}
	if s.Retryable() || !s.Waiting() || s.Terminal() || !s.Unfinished() || !s.Resumable() {
		t.Fatalf("states of %+v", s)
	}
	if kind, offer := s.PendingOffer(); kind != "online_fallback" || offer.Nonce != "n" {
		t.Fatalf("offer %s %+v", kind, offer)
	}
	if s.Short() != "abc12345" {
		t.Fatalf("short %q", s.Short())
	}
	if _, err := DecodeSnapshot(map[string]any{"status": "running"}); err == nil {
		t.Fatal("a map without an id is not a record")
	}
	// a field of another type does not lose the rest
	s, err = DecodeSnapshot(map[string]any{"id": "x", "status": 5, "stage": "backup"})
	if err != nil || s.Stage != "backup" || s.Status != "" {
		t.Fatalf("lenient decode: %+v, %v", s, err)
	}
}
