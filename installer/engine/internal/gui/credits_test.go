package gui

import (
	"strings"
	"testing"
)

// The overview keeps the former desktop interface's credits: the installer's author and each upstream
// project with its authors and address.
func TestCredits(t *testing.T) {
	if InstallerAuthor != "Minikano" {
		t.Errorf("installer author %q", InstallerAuthor)
	}
	want := map[string]string{
		"e5-linux":    "https://github.com/sprd-linux-devs/e5-linux",
		"mu300-linux": "https://github.com/dikeckaan/mu300-linux",
	}
	if len(Credits) != len(want) {
		t.Fatalf("%d credits", len(Credits))
	}
	for _, c := range Credits {
		if want[c.Name] != c.URL || !strings.Contains(c.Authors, "Minikano") {
			t.Errorf("credit %+v", c)
		}
	}
	for _, lang := range []Lang{Chinese, English} {
		if got := lang.T("credits.author", InstallerAuthor); !strings.Contains(got, InstallerAuthor) {
			t.Errorf("%v: %q", lang, got)
		}
	}
}
