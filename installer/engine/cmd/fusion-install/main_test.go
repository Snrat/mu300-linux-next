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
		{[]string{"--tf"}, "--tf is not in this build yet"},
		{[]string{"--install", "--size", "0"}, "--size needs a positive number"},
		{[]string{"--install", "--size", "NaN"}, "--size needs a positive number"},
		{[]string{}, "no mode was given and standard input is not a terminal"},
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

// With --json even a usage error is a hello, then the done event.
func TestJSONUsageErrors(t *testing.T) {
	for _, args := range [][]string{{"--json", "--tf"}, {"--json", "--no-such-option"}, {"--json", "--install", "--size", "-1"}} {
		code, stdout, _ := runCLI(args...)
		lines := strings.Split(strings.TrimSpace(stdout), "\n")
		if code != exitUsage || len(lines) != 2 || !strings.Contains(lines[0], `"event":"hello"`) ||
			!strings.Contains(lines[1], `"event":"done"`) || !strings.Contains(lines[1], `"status":"usage"`) {
			t.Fatalf("%v: %d %q", args, code, stdout)
		}
	}
}

// The menu in answers mode: names or numbers, the "Other" menu below it; a choice outside the menu is an
// answer that is not accepted (exit 4), and the modes of later steps are refused.
func TestMenuAnswers(t *testing.T) {
	t.Setenv("FUSION_NONINTERACTIVE", "1")
	for _, c := range []struct {
		menu, other string
		code        int
		want        string
	}{
		{"bogus", "", exitUnanswered, "Not a choice of the menu: bogus"},
		{"9", "", exitUnanswered, "Not a choice of the menu: 9"},
		{"other", "resume", exitUsage, "--resume is not in this build yet"},
		{"5", "1", exitUsage, "--tf is not in this build yet"},
		{"other", "", exitUsage, "--tf is not in this build yet"},
	} {
		t.Setenv("FUSION_ANS_MENU", c.menu)
		if c.other != "" || c.menu == "other" {
			t.Setenv("FUSION_ANS_OTHER", c.other)
		}
		code, stdout, stderr := runCLI("--json")
		if code != c.code || !strings.Contains(stdout+stderr, c.want) || !strings.Contains(stdout, `"id":"FUSION_ANS_MENU"`) ||
			!strings.Contains(stdout, `"mode":"menu"`) {
			t.Fatalf("%+v: %d %q %q", c, code, stdout, stderr)
		}
	}
	os.Unsetenv("FUSION_ANS_MENU")
	if code, stdout, _ := runCLI("--json"); code != exitUnanswered || !strings.Contains(stdout, "FUSION_ANS_MENU is not set") {
		t.Fatalf("%d %q", code, stdout)
	}
}

func TestMenuChoice(t *testing.T) {
	for answer, want := range map[string]string{"1": "install", " 2 ": "uninstall", "rollback": "rollback", "5": "other"} {
		if got, ok := menuChoice(answer, mainChoices); !ok || got != want {
			t.Fatalf("%q: %q %v", answer, got, ok)
		}
	}
	for _, answer := range []string{"0", "6", "Install", "", "1.0"} {
		if got, ok := menuChoice(answer, mainChoices); ok {
			t.Fatalf("%q: %q", answer, got)
		}
	}
}

func TestUpdateNeedsASignedBundleWithItsUpdater(t *testing.T) {
	code, stdout, _ := runCLI("--update", "--bundle", t.TempDir(), "--json")
	if code != exitFailed || !strings.Contains(stdout, `"event":"done"`) || !strings.Contains(stdout, `"status":"failed"`) {
		t.Fatalf("%d %q", code, stdout)
	}
}
