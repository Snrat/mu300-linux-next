package main

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func runCLI(args ...string) (int, string, string) {
	var stdout, stderr strings.Builder
	code := run(args, strings.NewReader(""), &stdout, &stderr)
	return code, stdout.String(), stderr.String()
}

func TestUsageErrors(t *testing.T) {
	answers := filepath.Join(t.TempDir(), "answers")
	os.WriteFile(answers, []byte("FUSION_ANS_CONFIRM=yes\nFUSION_ANS_SSH_PASSWORD=secret\nMU300_ANS_X=1\n"), 0o600)
	for _, c := range []struct {
		args []string
		want string
	}{
		{[]string{"--install"}, "--install is not in this build yet"},
		{[]string{"--update", "--rollback"}, "give one mode at most"},
		{[]string{"--rollback", "--extension", "x.apk"}, "--extension gives packages to --update"},
		{[]string{"--update", "--answers", answers}, "line 3 uses an R2 variable"},
	} {
		code, _, stderr := runCLI(c.args...)
		if code != exitUsage || !strings.Contains(stderr, c.want) {
			t.Fatalf("%v: %d %q", c.args, code, stderr)
		}
		if strings.Contains(stderr, "secret") {
			t.Fatalf("%v: an answer is shown: %q", c.args, stderr)
		}
	}
}

func TestUpdateNeedsASignedBundleWithItsUpdater(t *testing.T) {
	code, stdout, _ := runCLI("--update", "--bundle", t.TempDir(), "--json")
	if code != exitFailed || !strings.Contains(stdout, `"event":"done"`) || !strings.Contains(stdout, `"status":"failed"`) {
		t.Fatalf("%d %q", code, stdout)
	}
}
