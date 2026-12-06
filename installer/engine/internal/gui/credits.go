package gui

// The credits the overview shows, as the former desktop interface (installer/ui) did: the author of the
// installer this one comes from (OpenWrt Tools) and the projects it builds on, with their authors. The
// user decided on 2026-12-06 to keep these and leave out the community groups and the donation dialog.

// InstallerAuthor wrote OpenWrt Tools, the installer this one was forked from.
const InstallerAuthor = "Minikano"

// Credit is a project the installer builds on.
type Credit struct{ Name, URL, Authors string }

// Credits are the upstream projects, in the order the overview lists them.
var Credits = []Credit{
	{Name: "e5-linux", URL: "https://github.com/sprd-linux-devs/e5-linux", Authors: "Enceka · Minikano"},
	{Name: "mu300-linux", URL: "https://github.com/dikeckaan/mu300-linux", Authors: "dikeckaan · Minikano"},
}
