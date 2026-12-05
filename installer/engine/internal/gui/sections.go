package gui

// The installer's sections, as the window's navigation shows them: what the user is doing, and where in
// that the current page is.

// Section is one entry of the navigation.
type Section struct {
	ID    string // home, or a purpose
	Group string // the navigation group's text key, "" for none
}

// Sections are the navigation's entries in order: the overview, the device operations over ADB, the
// installed system over SSH, and the records.
var Sections = []Section{
	{ID: "home"},
	{ID: "install", Group: "group.device"}, {ID: "uninstall", Group: "group.device"}, {ID: "other", Group: "group.device"},
	{ID: "update", Group: "group.ssh"}, {ID: "rollback", Group: "group.ssh"},
	{ID: "resume", Group: "group.records"}, {ID: "records", Group: "group.records"},
}

// Current is the section the page belongs to.
func (m *Model) Current() string {
	switch m.Screen {
	case ScreenOptions, ScreenPlan, ScreenProgress:
		if m.Mode == "" {
			return "home"
		}
		return m.Mode
	case ScreenResume:
		return "resume"
	case ScreenRemote:
		return m.Remote.Mode
	case ScreenRecords:
		return "records"
	}
	return "home"
}

// canNavigate: the navigation leads elsewhere only while nothing runs and nothing is asked.
func (m *Model) canNavigate() bool {
	return m.Busy == 0 && m.Dialog() == "" && !m.OperationActive() && !m.Remote.running()
}

// navigate opens SECTION from wherever the user is (the home page's choices, from the navigation).
func (m *Model) navigate(section string) {
	m.goHome()
	if section != "home" {
		m.choose(section)
	}
}

// Steps of the page's flow: the step names' keys and the current step (-1: the page has no steps).
func (m *Model) Flow() ([]string, int) {
	switch m.Current() {
	case "install", "uninstall", "other", "resume":
		steps := []string{"flow.choose", "flow.review", "flow.run", "flow.done"}
		switch m.Screen {
		case ScreenOptions, ScreenResume:
			return steps, 0
		case ScreenPlan:
			return steps, 1
		case ScreenProgress:
			if m.Tx != nil && m.Tx.Status == "completed" {
				return steps, 3
			}
			return steps, 2
		}
	case "update", "rollback":
		steps := []string{"flow.connect", "flow.key", "flow.confirm", "flow.progress", "flow.done"}
		switch m.Remote.Phase {
		case "key":
			return steps, 1
		case "confirm":
			return steps, 2
		case "running", "password":
			if m.Remote.Confirmed {
				return steps, 3
			}
			return steps, 2
		case "done":
			return steps, 4
		}
		return steps, 0
	}
	return nil, -1
}
