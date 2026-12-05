package profile

import (
	"encoding/json"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
)

type vectors struct {
	Android  [][]json.RawMessage `json:"android"`
	Products [][]json.RawMessage `json:"products"`
}

func load(t *testing.T) vectors {
	t.Helper()
	data, err := os.ReadFile(filepath.Join("testdata", "vectors.json"))
	if err != nil {
		t.Fatal(err)
	}
	var v vectors
	if err := json.Unmarshal(data, &v); err != nil {
		t.Fatal(err)
	}
	if len(v.Android) < 1000 || len(v.Products) < 300 {
		t.Fatalf("too few vectors: %d, %d", len(v.Android), len(v.Products))
	}
	return v
}

func str(t *testing.T, raw json.RawMessage) string {
	var s string
	if err := json.Unmarshal(raw, &s); err != nil {
		t.Fatal(err)
	}
	return s
}

// installer/backend/model_compat.py mu300_android decided every vector: [model, board, platform,
// expected, profile, warning or null], except for the whitespace Python alone counts (pythonSeparators).
func TestAndroidAgreesWithPython(t *testing.T) {
	for _, v := range load(t).Android {
		model, board, platform, expected := str(t, v[0]), str(t, v[1]), str(t, v[2]), str(t, v[3])
		if pythonSeparators(model, board, platform) {
			continue
		}
		want := str(t, v[4])
		var wantWarning map[string]any
		if err := json.Unmarshal(v[5], &wantWarning); err != nil {
			t.Fatal(err)
		}
		got, warning := Android(model, board, platform, expected)
		var gotWarning map[string]any
		if warning != nil {
			b, _ := json.Marshal(warning)
			if err := json.Unmarshal(b, &gotWarning); err != nil {
				t.Fatal(err)
			}
		}
		if got != want || !reflect.DeepEqual(gotWarning, wantWarning) {
			t.Errorf("%q %q %q expecting %s: got %s %v, Python %s %v",
				model, board, platform, expected, got, gotWarning, want, wantWarning)
		}
	}
}

// pythonSeparators reports a text with the characters U+001C to U+001F, which Python's str.strip() and splitlines() treat as
// whitespace and line breaks and Go does not. The engine reads getprop with Go's whitespace (contract D43);
// the vectors with these characters exist only for Python's rule.
func pythonSeparators(texts ...string) bool {
	for _, s := range texts {
		if strings.ContainsAny(s, "\x1c\x1d\x1e\x1f") {
			return true
		}
	}
	return false
}

// fusion_profile decided every vector: [model, board, platform, {"product"} or {"error"}], except for the
// whitespace Python alone counts (pythonSeparators).
func TestProductAgreesWithPython(t *testing.T) {
	for _, v := range load(t).Products {
		model, board, platform := str(t, v[0]), str(t, v[1]), str(t, v[2])
		if pythonSeparators(model, board, platform) {
			continue
		}
		var want struct {
			Product *string `json:"product"`
			Error   *string `json:"error"`
		}
		if err := json.Unmarshal(v[3], &want); err != nil {
			t.Fatal(err)
		}
		got, err := Product(model, board, platform)
		switch {
		case want.Product != nil && (err != nil || got != *want.Product):
			t.Errorf("%q %q %q: got %q %v, Python %q", model, board, platform, got, err, *want.Product)
		case want.Error != nil && (err == nil || err.Error() != *want.Error):
			t.Errorf("%q %q %q: got %q %v, Python error %q", model, board, platform, got, err, *want.Error)
		}
	}
}

func TestEveryRuleIsReachable(t *testing.T) {
	seen := map[string]bool{}
	for _, v := range load(t).Android {
		seen[str(t, v[4])] = true
	}
	for _, r := range data.Rules {
		if !seen[r.Profile] {
			t.Errorf("no vector reaches %s", r.Profile)
		}
	}
	if !seen[data.UnmatchedProfile] {
		t.Error("no vector reaches the unmatched profile")
	}
}
