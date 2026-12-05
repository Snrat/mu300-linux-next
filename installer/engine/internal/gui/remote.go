package gui

import (
	"errors"
	"strings"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/questions"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/update"
)

// defaultRemoteHost is the installed OpenWrt's address unless the user gives another.
const defaultRemoteHost = update.DefaultHost

// RemoteState is the update or rollback over SSH: the address, password and extension files the user
// gives, the host key they accept, the session's lines and the question it waits for.
//
// Phase: "" (not started), "reading" (the host key), "key" (the key waits for the user), "running",
// "password" (a wrong password, asked again), "confirm" (the typed yes before anything changes), "done",
// "declined" or "failed".
type RemoteState struct {
	Mode       string
	Host       string
	Password   string
	ExtPath    string
	Extensions []string
	Phase      string
	Key        HostKey
	Lines      []string
	Typed      string
	Confirmed  bool   // the user typed yes: the device may be changing
	Message    string // the end's message
	reply      chan string
}

func (r *RemoteState) running() bool {
	switch r.Phase {
	case "reading", "running", "password", "confirm":
		return true
	}
	return false
}

func (r *RemoteState) reset() {
	*r = RemoteState{Mode: r.Mode, Host: r.Host, Extensions: r.Extensions}
	if r.Host == "" {
		r.Host = defaultRemoteHost
	}
}

// Running reports a session that runs (for the window).
func (r *RemoteState) Running() bool { return r.running() }

// remoteConnect reads the device's host key for the user to compare before the password is sent.
func (m *Model) remoteConnect() {
	host := strings.TrimSpace(m.Remote.Host)
	m.Remote.Phase, m.Remote.Lines, m.Remote.Message, m.Remote.Confirmed = "reading", nil, "", false
	m.Banner = nil
	m.do(func() func() {
		key, err := m.B.HostKey(host)
		return func() {
			if err != nil {
				m.Remote.Phase = ""
				m.fail(err)
				return
			}
			m.Remote.Key, m.Remote.Phase = key, "key"
		}
	})
}

// remoteTrust starts the session bound to the accepted host key.
func (m *Model) remoteTrust() {
	r := &m.Remote
	req := RemoteRequest{Mode: r.Mode, Host: strings.TrimSpace(r.Host), Fingerprint: r.Key.Fingerprint,
		Extensions: append([]string(nil), r.Extensions...), AllowUnsigned: m.Cfg.AllowUnsigned}
	r.Phase, r.Typed = "running", ""
	r.reply = make(chan string)
	ui := &remoteUI{m: m, reply: r.reply, password: r.Password}
	m.background(func() func() {
		err := m.B.Remote(req, ui)
		return func() { m.remoteEnded(err) }
	})
}

func (m *Model) remoteEnded(err error) {
	r := &m.Remote
	r.reply = nil
	switch {
	case err == nil:
		r.Phase, r.Message = "done", m.Lang.T("remote.done")
		m.Say("success", "remote.done")
	case errors.Is(err, update.ErrDeclined):
		r.Phase, r.Message = "declined", m.Lang.T("remote.declined")
		m.Say("info", "remote.declined")
	default:
		r.Phase, r.Message = "failed", m.Lang.T("remote.failed", err.Error())
		m.fail(err)
	}
	r.Password = ""
}

// remoteAnswer gives the waiting session its answer: the typed confirmation or a new password.
func (m *Model) remoteAnswer(answer string, confirmed bool) {
	r := &m.Remote
	if r.reply == nil {
		return
	}
	if confirmed {
		r.Confirmed = true
	}
	r.Phase, r.Typed = "running", ""
	reply := r.reply
	m.waitingUI.Add(-1)
	go func() { reply <- answer }()
}

// remoteUI is the session's questions as the window asks them: each waits on the UI goroutine's answer.
type remoteUI struct {
	m        *Model
	reply    chan string
	password string
	asked    int
}

func (u *remoteUI) Say(line string) {
	u.m.q.post(func() {
		u.m.Remote.Lines = append(u.m.Remote.Lines, line)
		u.m.log(line)
	})
}

// ask shows PHASE and waits for the user's answer. The wait counts as waiting for the user until the
// answer is given (remoteAnswer, on the UI goroutine).
func (u *remoteUI) ask(phase string) string {
	u.m.q.post(func() {
		u.m.Remote.Phase, u.m.Remote.Typed = phase, ""
		if phase == "password" {
			u.m.Remote.Password = ""
			u.m.Say("error", "remote.password.again")
		}
	})
	u.m.waitingUI.Add(1)
	return <-u.reply
}

// Password is the password the user entered, then (after a wrong one) the one entered again.
func (u *remoteUI) Password(string) (string, error) {
	u.asked++
	if u.asked == 1 && u.password != "" {
		return u.password, nil
	}
	answer := u.ask("password")
	if answer == "" {
		return "", &questions.Unanswered{Name: "FUSION_ANS_SSH_PASSWORD", Message: "no password / 没有密码"}
	}
	return answer, nil
}

// Confirm is the typed confirmation: "yes" starts, anything else declines.
func (u *remoteUI) Confirm(string) (string, error) { return u.ask("confirm"), nil }
