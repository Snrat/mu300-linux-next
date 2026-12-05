package boot

import (
	"errors"
	"reflect"
	"strings"
	"testing"
)

// The repair manifest's tools come in its own order; a manifest without them, or with a tool listed twice
// or a checksum that is not text, is refused.
func TestRepairTools(t *testing.T) {
	tools, err := RepairTools([]byte(`{"format": 1, "sha256": {"usr/sbin/resize2fs": "b", "lib/libc.so": "a"}}`))
	want := []RepairTool{{"usr/sbin/resize2fs", "b"}, {"lib/libc.so", "a"}}
	if err != nil || !reflect.DeepEqual(tools, want) {
		t.Fatalf("%v %v", tools, err)
	}
	for _, text := range []string{`[]`, `{}`, `{"sha256": null}`, `{"sha256": ["a"]}`, `{"sha256": "x"}`} {
		if _, err := RepairTools([]byte(text)); !errors.Is(err, ErrNoRepairTools) {
			t.Errorf("%s: %v", text, err)
		}
	}
	for text, message := range map[string]string{
		`{"sha256": {"a": "1", "a": "2"}}`: "listed twice",
		`{"sha256": {"a": 1}}`:             "not text",
		`{"sha256": {"a": "1"}} x`:         "not valid JSON",
		`{"sha256": {"a": "1"`:             "not valid JSON",
	} {
		if _, err := RepairTools([]byte(text)); err == nil || errors.Is(err, ErrNoRepairTools) ||
			!strings.Contains(err.Error(), message) {
			t.Errorf("%s: %v", text, err)
		}
	}
}
