package questions

import (
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
)

func TestParse(t *testing.T) {
	answers, err := Parse([]byte("# comment\r\n\nFUSION_ANS_CONFIRM=yes\r\nFUSION_ANS_SSH_PASSWORD= a b=c \nFUSION_NONINTERACTIVE=1\n"))
	if err != nil {
		t.Fatal(err)
	}
	if len(answers) != 2 || answers["FUSION_ANS_CONFIRM"] != "yes" || answers["FUSION_ANS_SSH_PASSWORD"] != " a b=c " {
		t.Fatalf("%q", answers)
	}
	for text, want := range map[string]string{
		"FUSION_ANS_CONFIRM\n":                  "line 1 is not NAME=value",
		"\nFUSION_ANS_NOPE=1\n":                 "line 2 names an unknown variable",
		"MU300_ANS_CONFIRM=yes\n":               "line 1 names an unknown variable",
		"FUSION_ANS_APN=a\nFUSION_ANS_APN=b\n":  "line 2 repeats a variable",
		"FUSION_ANS_APN=\xff\n":                 "line 1 is not UTF-8",
		" FUSION_ANS_CONFIRM=yes\n":             "line 1 names an unknown variable",
		"FUSION_ANS_SSH_PASSWORD=secret\nbad\n": "line 2 is not NAME=value",
	} {
		_, err := Parse([]byte(text))
		if !IsUsage(err) || !strings.Contains(err.Error(), want) {
			t.Fatalf("%q: %v", text, err)
		}
		if strings.Contains(err.Error(), "secret") {
			t.Fatalf("an error shows the line's text: %v", err)
		}
	}
}

func TestAnswersMode(t *testing.T) {
	var out strings.Builder
	var events []map[string]any
	a := New(map[string]string{"FUSION_ANS_SSH_PASSWORD": "pw", "FUSION_ANS_CONFIRM": ""}, strings.NewReader(""), &out,
		func(fields map[string]any) { events = append(events, fields) })
	if a.Interactive() {
		t.Fatal("answers mode")
	}
	password, err := a.Secret("FUSION_ANS_SSH_PASSWORD", "SSH password: ")
	if err != nil || password != "pw" {
		t.Fatalf("%q %v", password, err)
	}
	confirm, err := a.Ask("FUSION_ANS_CONFIRM", "Type yes to start: ", "")
	if err != nil || confirm != "" {
		t.Fatalf("an empty variable takes the default: %q %v", confirm, err)
	}
	if out.String() != "SSH password: ******\nType yes to start:\n" || strings.Contains(out.String(), "pw") {
		t.Fatalf("%q", out.String())
	}
	if events[0]["secret"] != true || events[0]["answer"] != nil || events[1]["answer"] != "" {
		t.Fatalf("%v", events)
	}
	if _, err := a.Secret("FUSION_ANS_SSH_PASSWORD", "again: "); !IsUnanswered(err) {
		t.Fatalf("a question asked twice: %v", err)
	}
	if _, err := a.Ask("FUSION_ANS_REBOOT", "Restart? ", "no"); !IsUnanswered(err) ||
		!strings.Contains(err.Error(), "FUSION_ANS_REBOOT is not set") {
		t.Fatalf("a missing variable: %v", err)
	}
}

// A secret typed visibly (the hotspot password) is masked in answers mode as any secret, and read as a
// plain line otherwise.
func TestVisibleSecret(t *testing.T) {
	var out strings.Builder
	var events []map[string]any
	a := New(map[string]string{"FUSION_ANS_HOTSPOT_KEY": "hot key 1"}, strings.NewReader(""), &out,
		func(fields map[string]any) { events = append(events, fields) })
	key, err := a.VisibleSecret("FUSION_ANS_HOTSPOT_KEY", "Hotspot key: ")
	if err != nil || key != "hot key 1" {
		t.Fatalf("%q %v", key, err)
	}
	if out.String() != "Hotspot key: ******\n" || len(events) != 1 || events[0]["secret"] != true || events[0]["answer"] != nil {
		t.Fatalf("%q %v", out.String(), events)
	}
	out.Reset()
	a = New(nil, strings.NewReader(" typed key \n"), &out, nil)
	if key, err = a.VisibleSecret("FUSION_ANS_HOTSPOT_KEY", "Hotspot key: "); err != nil || key != " typed key " {
		t.Fatalf("%q %v", key, err)
	}
	if out.String() != "Hotspot key: \n" {
		t.Fatalf("%q", out.String())
	}
}

func TestInteractiveFromAPipe(t *testing.T) {
	var out strings.Builder
	a := New(nil, strings.NewReader("pw\r\nyes\nlast"), &out, nil)
	for _, want := range []string{"pw", "yes", "last"} {
		got, err := a.Secret("FUSION_ANS_SSH_PASSWORD", "Q: ")
		if err != nil || got != want {
			t.Fatalf("%q %v", got, err)
		}
	}
	if out.String() != "Q: \nQ: \nQ: \n" {
		t.Fatalf("%q", out.String())
	}
	if _, err := a.Ask("FUSION_ANS_CONFIRM", "Q: ", ""); err == nil {
		t.Fatal("no input left")
	}
}

func TestLoad(t *testing.T) {
	t.Setenv("FUSION_ANS_SSH_PASSWORD", "from env")
	t.Setenv("FUSION_ANS_CONFIRM", "no")
	t.Setenv("FUSION_NONINTERACTIVE", "")
	answers, err := Load("", false)
	if err != nil || answers != nil {
		t.Fatalf("interactive: %v %v", answers, err)
	}
	if _, set := os.LookupEnv("FUSION_ANS_SSH_PASSWORD"); set {
		t.Fatal("the secret stays in the environment")
	}
	t.Setenv("FUSION_ANS_SSH_PASSWORD", "from env")
	dir := t.TempDir()
	file := filepath.Join(dir, "answers")
	os.WriteFile(file, []byte("FUSION_ANS_CONFIRM=yes\n"), 0o600)
	answers, err = Load(file, false)
	if err != nil || answers["FUSION_ANS_CONFIRM"] != "yes" || answers["FUSION_ANS_SSH_PASSWORD"] != "from env" {
		t.Fatalf("the file over the environment: %v %v", answers, err)
	}
	t.Setenv("FUSION_NONINTERACTIVE", "1")
	if answers, err := Load("", false); err != nil || answers["FUSION_ANS_CONFIRM"] != "no" {
		t.Fatalf("FUSION_NONINTERACTIVE: %v %v", answers, err)
	}
	if runtime.GOOS != "windows" {
		os.Chmod(file, 0o640)
		if _, err := Load(file, true); !IsUsage(err) {
			t.Fatalf("a group-readable file: %v", err)
		}
		os.Chmod(file, 0o600)
	}
	link := filepath.Join(dir, "link")
	if os.Symlink(file, link) == nil {
		if _, err := Load(link, true); !IsUsage(err) || !strings.Contains(err.Error(), "link") {
			t.Fatalf("a link: %v", err)
		}
	}
	if _, err := Load(filepath.Join(dir, "missing"), true); !IsUsage(err) {
		t.Fatalf("a missing file: %v", err)
	}
}
