// Package questions asks the command line's questions (docs/INSTALLER-CONTRACT.zh-CN.md section 2): in
// interactive mode on the terminal, in answers mode from FUSION_ANS_* variables of an answers file or the
// environment. Every question has its own variable; a variable set to an empty value takes the question's
// default, which is never destructive; a missing variable ends the run before anything is written. Secrets
// (the SSH password, a hotspot key) are never shown and leave this process's environment at start.
package questions

import (
	"bufio"
	"bytes"
	"errors"
	"fmt"
	"io"
	"os"
	"strings"
	"unicode/utf8"

	"golang.org/x/term"
)

// Names are the answer variables (contract 2.4).
var Names = []string{
	"FUSION_ANS_MENU", "FUSION_ANS_OTHER", "FUSION_ANS_DEVICE", "FUSION_ANS_RESUME", "FUSION_ANS_MODEL_MISMATCH",
	"FUSION_ANS_SIZE_GIB", "FUSION_ANS_FORMAT_ANDROID", "FUSION_ANS_EXTENSIONS", "FUSION_ANS_HOTSPOT_SSID",
	"FUSION_ANS_HOTSPOT_KEY", "FUSION_ANS_APN", "FUSION_ANS_CONFIRM", "FUSION_ANS_REBOOT", "FUSION_ANS_SSH_PASSWORD",
}

// Secrets are the variables whose answers are never shown.
var Secrets = map[string]bool{"FUSION_ANS_SSH_PASSWORD": true, "FUSION_ANS_HOTSPOT_KEY": true}

const noninteractive = "FUSION_NONINTERACTIVE"

// UsageError is a malformed answers file or an unknown variable in it: exit code 2, nothing done.
type UsageError struct{ Message string }

func (e *UsageError) Error() string { return e.Message }

// Unanswered is a question without its variable in answers mode, or one asked twice: exit code 4,
// before anything is written.
type Unanswered struct {
	Name    string
	Message string
}

func (e *Unanswered) Error() string { return e.Message }

// IsUsage and IsUnanswered classify an error for the exit code.
func IsUsage(err error) bool      { var u *UsageError; return errors.As(err, &u) }
func IsUnanswered(err error) bool { var u *Unanswered; return errors.As(err, &u) }

func known(name string) bool {
	for _, n := range Names {
		if n == name {
			return true
		}
	}
	return false
}

// Load decides the mode and reads the answers: nil for an interactive run, else the variables (FILE's over
// the environment's). Answers mode is FILE, FORCED (--json) or FUSION_NONINTERACTIVE=1. The secrets are
// removed from this process's environment in either mode, so no child process inherits them.
func Load(file string, forced bool) (map[string]string, error) {
	env := map[string]string{}
	for _, name := range Names {
		if value, ok := os.LookupEnv(name); ok {
			env[name] = value
		}
	}
	for name := range Secrets {
		os.Unsetenv(name)
	}
	if file == "" && !forced && os.Getenv(noninteractive) != "1" {
		return nil, nil
	}
	if file != "" {
		data, err := readFile(file)
		if err != nil {
			return nil, err
		}
		answers, err := Parse(data)
		if err != nil {
			return nil, err
		}
		for name, value := range answers {
			env[name] = value
		}
	}
	return env, nil
}

// readFile reads an answers file the way 2.3 requires: no link, and on Linux and macOS a regular file of
// this user that no one else may read or write.
func readFile(path string) ([]byte, error) {
	info, err := os.Lstat(path)
	if err != nil {
		return nil, &UsageError{fmt.Sprintf("--answers: cannot read the answers file (%v) / 无法读取答案文件", err)}
	}
	if info.Mode()&os.ModeSymlink != 0 {
		return nil, &UsageError{"--answers: the answers file is a link; give the file itself / 答案文件不能是链接"}
	}
	if !info.Mode().IsRegular() || checkOwner(info) != nil {
		return nil, &UsageError{"--answers: the answers file must be your own regular file that only you can read " +
			"(chmod 600) / 答案文件必须是你自己的普通文件，且只有你能读写（chmod 600）"}
	}
	if info.Size() > 1<<20 {
		return nil, &UsageError{"--answers: the answers file is larger than 1 MiB / 答案文件超过 1 MiB"}
	}
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, &UsageError{fmt.Sprintf("--answers: cannot read the answers file (%v) / 无法读取答案文件", err)}
	}
	return data, nil
}

// Parse reads NAME=value lines (2.3): the value runs to the end of the line, unquoted and unexpanded;
// empty lines and lines starting with # are skipped; LF or CRLF. Errors name the line, never its text.
func Parse(data []byte) (map[string]string, error) {
	answers := map[string]string{}
	for i, line := range bytes.Split(data, []byte("\n")) {
		number := i + 1
		line = bytes.TrimSuffix(line, []byte("\r"))
		if !utf8.Valid(line) {
			return nil, &UsageError{fmt.Sprintf("--answers: line %d is not UTF-8 / 答案文件第 %d 行不是 UTF-8", number, number)}
		}
		text := string(line)
		if strings.TrimSpace(text) == "" || strings.HasPrefix(text, "#") {
			continue
		}
		name, value, ok := strings.Cut(text, "=")
		switch {
		case !ok:
			return nil, &UsageError{fmt.Sprintf("--answers: line %d is not NAME=value / 答案文件第 %d 行不是 名字=值", number, number)}
		case strings.HasPrefix(name, "MU300_ANS_"):
			return nil, &UsageError{fmt.Sprintf("--answers: line %d uses an R2 variable (MU300_ANS_*); the questions are "+
				"FUSION_ANS_* / 答案文件第 %d 行用了 R2 的变量，请改用 FUSION_ANS_*", number, number)}
		case !known(name) && name != noninteractive:
			return nil, &UsageError{fmt.Sprintf("--answers: line %d names an unknown variable / 答案文件第 %d 行的变量名未知", number, number)}
		}
		if _, seen := answers[name]; seen {
			return nil, &UsageError{fmt.Sprintf("--answers: line %d repeats a variable / 答案文件第 %d 行重复了变量", number, number)}
		}
		answers[name] = value
	}
	delete(answers, noninteractive)
	return answers, nil
}

// Asker asks the questions of one run.
type Asker struct {
	answers map[string]string
	in      *bufio.Reader
	file    *os.File // standard input when it is a terminal (secrets are read without echo)
	out     io.Writer
	event   func(fields map[string]any)
	asked   map[string]bool
}

// New asks from ANSWERS (answers mode) or, when it is nil, from IN on OUT. EVENT receives the question
// events of --json (may be nil).
func New(answers map[string]string, in io.Reader, out io.Writer, event func(fields map[string]any)) *Asker {
	a := &Asker{answers: answers, in: bufio.NewReader(in), out: out, event: event, asked: map[string]bool{}}
	if f, ok := in.(*os.File); ok && term.IsTerminal(int(f.Fd())) {
		a.file = f
	}
	return a
}

// Interactive reports whether the questions go to the terminal.
func (a *Asker) Interactive() bool { return a.answers == nil }

// Ask asks ID with PROMPT; DEF is the answer an empty variable stands for.
func (a *Asker) Ask(id, prompt, def string) (string, error) {
	return a.ask(id, prompt, def, false, false)
}

// Secret asks a secret: never shown, read without echo on a terminal.
func (a *Asker) Secret(id, prompt string) (string, error) { return a.ask(id, prompt, "", true, true) }

// VisibleSecret asks a secret the user types visibly on a terminal (R2's hotspot password, "明文输入");
// in answers mode it is never shown, as Secret.
func (a *Asker) VisibleSecret(id, prompt string) (string, error) {
	return a.ask(id, prompt, "", true, false)
}

func (a *Asker) ask(id, prompt, def string, secret, hidden bool) (string, error) {
	text := strings.TrimRight(prompt, " ")
	if a.answers == nil {
		fmt.Fprint(a.out, prompt)
		var answer string
		var err error
		if hidden && a.file != nil {
			var raw []byte
			raw, err = term.ReadPassword(int(a.file.Fd()))
			answer = string(raw)
			fmt.Fprintln(a.out)
		} else {
			answer, err = a.in.ReadString('\n')
			if a.file == nil {
				// the answer came from a pipe, not typed: end the prompt's line as a terminal would
				fmt.Fprintln(a.out)
			}
			if err == io.EOF && answer != "" {
				err = nil
			}
			answer = strings.TrimSuffix(strings.TrimSuffix(answer, "\n"), "\r")
		}
		if err != nil {
			return "", fmt.Errorf("no answer to %q: %w", text, err)
		}
		return answer, nil
	}
	if a.asked[id] {
		return "", &Unanswered{id, fmt.Sprintf("%s was asked a second time; check the answers / 同一问题第二次出现：%s", id, id)}
	}
	a.asked[id] = true
	value, ok := a.answers[id]
	if !ok {
		return "", &Unanswered{id, fmt.Sprintf("%s is not set: %s / 没有设置 %s", id, text, id)}
	}
	if value == "" {
		value = def
	}
	shown := value
	fields := map[string]any{"id": id, "text": text, "default": def}
	if secret {
		shown = "******"
		fields["secret"] = true
	} else {
		fields["answer"] = value
	}
	if shown != "" {
		text += " " + shown
	}
	fmt.Fprintln(a.out, text)
	if a.event != nil {
		a.event(fields)
	}
	return value, nil
}
