package main

import (
	"errors"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/profile"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/questions"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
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
		{[]string{"--resume", "a", "b"}, "give one mode at most"},
		{[]string{"--resume-id=a"}, "give one mode at most"},
		{[]string{"--install", "extra"}, "give one mode at most"},
		{[]string{"--tf", "--adb", filepath.Join(t.TempDir(), "missing-adb")}, "ADB executable not found"},
		{[]string{"--install", "--size", "0"}, "--size needs a positive number"},
		{[]string{"--install", "--size", "NaN"}, "--size needs a positive number"},
		{[]string{}, "no mode was given and standard input is not a terminal"},
		{[]string{"--update", "--rollback"}, "give one mode at most"},
		{[]string{"--rollback", "--extension", "x.apk"}, "--extension gives packages to an installation, a reinstall or --update"},
		{[]string{"--uninstall", "--extension", "x.apk"}, "--extension gives packages to an installation"},
		{[]string{"--boot-openwrt", "--extension", "x.apk"}, "--extension gives packages to an installation"},
		{[]string{"--resume", "--extension", "x.apk"}, "--extension gives packages to an installation"},
		{[]string{"--check", "--extension", "x.apk"}, "--extension gives packages to an installation"},
		{[]string{"--update", "--answers", answers}, "line 3 names an unknown variable"},
		// the command-line installer's resume records are not read (D30)
		{[]string{"--resume", "--backup-dir", t.TempDir()}, "flag provided but not defined: -backup-dir"},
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
	for _, args := range [][]string{{"--json", "--update", "--rollback"}, {"--json", "--no-such-option"},
		{"--json", "--install", "--size", "-1"}} {
		code, stdout, _ := runCLI(args...)
		lines := strings.Split(strings.TrimSpace(stdout), "\n")
		if code != exitUsage || len(lines) != 2 || !strings.Contains(lines[0], `"event":"hello"`) ||
			!strings.Contains(lines[1], `"event":"done"`) || !strings.Contains(lines[1], `"status":"usage"`) {
			t.Fatalf("%v: %d %q", args, code, stdout)
		}
	}
}

// The menu in answers mode: names or numbers, the "Other" menu below it; a choice outside the menu is an
// answer that is not accepted (exit 4). The chosen mode then runs (here it stops before any device: no
// unfinished record to resume, an adb that does not exist).
func TestMenuAnswers(t *testing.T) {
	t.Setenv("FUSION_NONINTERACTIVE", "1")
	state, adb := t.TempDir(), filepath.Join(t.TempDir(), "missing-adb")
	for _, c := range []struct {
		menu, other string
		code        int
		want        string
	}{
		{"bogus", "", exitUnanswered, "Not a choice of the menu: bogus"},
		{"9", "", exitUnanswered, "Not a choice of the menu: 9"},
		{"other", "resume", exitFailed, "No unfinished operation in this state folder"},
		{"5", "4", exitFailed, "No unfinished operation in this state folder"},
		{"5", "1", exitUsage, "ADB executable not found"},
		{"other", "", exitUsage, "ADB executable not found"},
	} {
		t.Setenv("FUSION_ANS_MENU", c.menu)
		if c.other != "" || c.menu == "other" {
			t.Setenv("FUSION_ANS_OTHER", c.other)
		}
		args := []string{"--json", "--state", state}
		if c.code == exitUsage {
			args = append(args, "--adb", adb)
		}
		code, stdout, stderr := runCLI(args...)
		if code != c.code || !strings.Contains(stdout+stderr, c.want) || !strings.Contains(stdout, `"id":"FUSION_ANS_MENU"`) ||
			!strings.Contains(stdout, `"mode":"menu"`) {
			t.Fatalf("%+v: %d %q %q", c, code, stdout, stderr)
		}
	}
	os.Unsetenv("FUSION_ANS_MENU")
	if code, stdout, _ := runCLI("--json", "--state", state); code != exitUnanswered || !strings.Contains(stdout, "FUSION_ANS_MENU is not set") {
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

// --resume with or without an ID (also --resume=ID) reads the records before any device.
func TestResumeWithoutRecords(t *testing.T) {
	state := t.TempDir()
	for _, args := range [][]string{{"--resume"}, {"--resume", "0123"}, {"--resume=0123"}} {
		code, _, stderr := runCLI(append(args, "--state", state, "--json")...)
		want := "No unfinished operation"
		if len(args) > 1 || strings.Contains(args[0], "=") {
			want = "No record 0123"
		}
		if code != exitFailed || !strings.Contains(stderr, want) {
			t.Fatalf("%v: %d %q", args, code, stderr)
		}
	}
}

func TestUpdateNeedsASignedBundleWithItsUpdater(t *testing.T) {
	code, stdout, _ := runCLI("--update", "--bundle", t.TempDir(), "--json")
	if code != exitFailed || !strings.Contains(stdout, `"event":"done"`) || !strings.Contains(stdout, `"status":"failed"`) {
		t.Fatalf("%d %q", code, stdout)
	}
}

// The "Other" installations ask the hotspot and the APN (R2's settings(), D28): the name and the APN
// become choices, the password stays with the driver for the plans and is never shown; an answer the
// engine would refuse ends the program (exit 4) before the plan.
func TestSettingsQuestions(t *testing.T) {
	ask := func(answers map[string]string) (*driver, txn.Choices, string, error) {
		var out strings.Builder
		d := &driver{ask: questions.New(answers, strings.NewReader(""), &out, nil)}
		choices := txn.Choices{Method: "tf"}
		err := d.settings(&choices)
		return d, choices, out.String(), err
	}
	d, choices, said, err := ask(map[string]string{"FUSION_ANS_HOTSPOT_SSID": "", "FUSION_ANS_APN": ""})
	if err != nil || !reflect.DeepEqual(choices, txn.Choices{Method: "tf"}) || d.hotspotKey != "" || strings.Contains(said, "Hotspot key") {
		t.Fatalf("defaults: %v %+v %q", err, choices, said)
	}
	d, choices, said, err = ask(map[string]string{"FUSION_ANS_HOTSPOT_SSID": " My AP ", "FUSION_ANS_HOTSPOT_KEY": "secret key",
		"FUSION_ANS_APN": " cmnet "})
	if err != nil || choices.HotspotSSID != "My AP" || choices.APN != "cmnet" || d.hotspotKey != "secret key" ||
		strings.Contains(said, "secret key") {
		t.Fatalf("given: %v %+v %q", err, choices, said)
	}
	for _, c := range []struct {
		answers map[string]string
		name    string
	}{
		{map[string]string{"FUSION_ANS_HOTSPOT_SSID": "My AP"}, "FUSION_ANS_HOTSPOT_KEY"},
		{map[string]string{"FUSION_ANS_HOTSPOT_SSID": "My AP", "FUSION_ANS_HOTSPOT_KEY": "short"}, "FUSION_ANS_HOTSPOT_KEY"},
		{map[string]string{"FUSION_ANS_HOTSPOT_SSID": strings.Repeat("x", 33)}, "FUSION_ANS_HOTSPOT_SSID"},
		{map[string]string{"FUSION_ANS_HOTSPOT_SSID": "", "FUSION_ANS_APN": "bad_apn"}, "FUSION_ANS_APN"},
		{map[string]string{"FUSION_ANS_HOTSPOT_SSID": ""}, "FUSION_ANS_APN"},
	} {
		_, _, said, err := ask(c.answers)
		var unanswered *questions.Unanswered
		if !errors.As(err, &unanswered) || unanswered.Name != c.name || strings.Contains(err.Error()+said, "short") {
			t.Fatalf("%v: %v %q", c.answers, err, said)
		}
	}
}

// A mode the menu chose does not take --extension either: the usage error comes after the choice.
func TestMenuExtensionUsage(t *testing.T) {
	t.Setenv("FUSION_ANS_MENU", "uninstall")
	t.Setenv("FUSION_NONINTERACTIVE", "1")
	code, stdout, _ := runCLI("--extension", "x.fusion-ext.zip", "--json", "--state", t.TempDir(),
		"--adb", filepath.Join(t.TempDir(), "missing-adb"))
	if code != exitUsage || !strings.Contains(stdout, `"status":"usage"`) || !strings.Contains(stdout, "--extension gives packages") {
		t.Fatalf("%d %q", code, stdout)
	}
}

// A model mismatch is told in one line: the device's model, board and platform, and the package's models.
func TestMismatchLine(t *testing.T) {
	w := &profile.Warning{ExpectedProfile: "u30air", ExpectedModels: []string{"MU300", "MU5352"}, ActualModel: "F50",
		ActualBoard: "F50", ActualPlatform: "ums9230"}
	if got := mismatch(w); got != "the device is F50 (board F50, platform ums9230), the package is for u30air (MU300, MU5352)" {
		t.Errorf("%q", got)
	}
	if mismatch(nil) != "?" {
		t.Error("no warning")
	}
}
