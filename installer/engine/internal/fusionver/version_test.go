package fusionver

import "testing"

func TestVersionOrder(t *testing.T) {
	order := []string{"fusion-0.9.9", "fusion-1.1.1-test", "fusion-1.1.1", "fusion-1.9.0", "fusion-1.10.0", "fusion-01.10.1"}
	for i := 1; i < len(order); i++ {
		a, err := VersionKey(order[i-1])
		if err != nil {
			t.Fatal(err)
		}
		b, _ := VersionKey(order[i])
		if a.Compare(b) >= 0 || b.Compare(a) <= 0 {
			t.Fatalf("%s should sort before %s", order[i-1], order[i])
		}
	}
	if _, err := VersionKey("fusion-1.2"); err == nil || err.Error() != `Not a Fusion release version: "fusion-1.2"` {
		t.Fatalf("%v", err)
	}
	for private, want := range map[string]string{
		"fusion-1.0.0-r20261201.153726-g97a7d641-sabc": "fusion-1.0.0",
		"fusion-0.0.0-pre-r20261101.000000-g0123456":   "fusion-0.0.0-pre",
		"fusion-1.2.3-r20261201.153726":                "fusion-1.2.3",
	} {
		if got, err := ReleaseVersion(private); err != nil || got != want {
			t.Fatalf("%s: %q %v", private, got, err)
		}
	}
	if _, err := ReleaseVersion("mu300-1.0"); err == nil || err.Error() != `Not a Fusion build version: "mu300-1.0"` {
		t.Fatalf("%v", err)
	}
}
