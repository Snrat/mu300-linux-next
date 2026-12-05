package gui

import (
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/service"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

func flowAt(t *testing.T, m *Model, want int) {
	t.Helper()
	if _, step := m.Flow(); step != want {
		t.Fatalf("section %s screen %s: step %d, want %d", m.Current(), m.Screen, step, want)
	}
}

// The navigation shows where the user is, and leads elsewhere only while nothing runs.
func TestSectionsAndNavigation(t *testing.T) {
	f := newFake()
	f.planned = []*service.Planned{{Record: installPlan("rec1")}}
	h := newHarness(t, f)
	if h.m.Current() != "home" {
		t.Fatalf("section %s", h.m.Current())
	}
	flowAt(t, h.m, -1)
	h.cannot("nav:home")
	h.can("nav:install", "nav:uninstall", "nav:other", "nav:update", "nav:rollback", "nav:resume", "nav:records")
	h.act("nav:records")
	h.screen(ScreenRecords)
	h.act("nav:install")
	h.screen(ScreenOptions)
	if h.m.Current() != "install" {
		t.Fatalf("section %s", h.m.Current())
	}
	flowAt(t, h.m, 0)
	h.act("plan")
	flowAt(t, h.m, 1)
	h.m.Typed = "yes"
	h.act("start")
	flowAt(t, h.m, 2)
	for _, s := range Sections {
		h.cannot("nav:" + s.ID)
	}
	done := installPlan("rec1")
	done.Status, done.Stage, done.Revision = "completed", "complete", 9
	f.setAlive(false)
	h.emit(done)
	flowAt(t, h.m, 3)
	h.act("nav:uninstall")
	if h.m.Current() != "uninstall" || h.m.Tx != nil || h.m.Following != "" {
		t.Fatalf("section %s, followed %q", h.m.Current(), h.m.Following)
	}
	h.act("nav:update")
	if h.m.Current() != "update" {
		t.Fatalf("section %s", h.m.Current())
	}
	flowAt(t, h.m, 0)
	h.act("nav:home")
	h.screen(ScreenHome)
}

// A record continued from the overview belongs to the resume section; its plan's back leads there.
func TestContinuedRecordIsInTheResumeSection(t *testing.T) {
	f := newFake()
	waiting := installPlan("of1")
	waiting.Status, waiting.Stage = "waiting_user", "online_fallback"
	waiting.OnlineFallback = &txn.Offer{State: "awaiting", Nonce: "n1", Reason: "why"}
	f.records = []*txn.Record{waiting}
	replanned := installPlan("of1")
	replanned.Plan.Wipe = true
	replanned.Revision = 5
	f.fallback = replanned
	h := newHarness(t, f)
	h.act("continue:of1")
	if h.m.Current() != "resume" {
		t.Fatalf("section %s", h.m.Current())
	}
	h.m.DecisionTyped = "yes"
	h.act("decision-accept")
	flowAt(t, h.m, 1)
	h.act("back")
	h.screen(ScreenResume)
}
