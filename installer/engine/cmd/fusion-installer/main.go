//go:build windows || cgo

// Command fusion-installer is the MU300 Fusion graphical installer (Fusion-Installer): a native Gio window
// over the engine's service layer in this process, with the command line's questions, confirmation words
// and safety rules. Build it for Windows with
//
//	GOOS=windows GOARCH=amd64 CGO_ENABLED=0 go build -ldflags "-H windowsgui" -o Fusion-Installer.exe ./cmd/fusion-installer
//
// (no console window); macOS and Linux need cgo (.github/workflows/gui-native.yml), and a build without cgo
// there leaves this program out.
package main

import (
	"errors"
	"flag"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"runtime/debug"

	"gioui.org/app"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gui"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/gui/window"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// defaultBundle is the folder of this program, as for the command line.
func defaultBundle() string {
	exe, err := os.Executable()
	if err != nil {
		return "."
	}
	if real, err := filepath.EvalSymlinks(exe); err == nil {
		exe = real
	}
	return filepath.Dir(exe)
}

func version() string {
	commit := "unknown"
	if info, ok := debug.ReadBuildInfo(); ok {
		for _, s := range info.Settings {
			if s.Key == "vcs.revision" {
				commit = s.Value
			}
		}
	}
	return fmt.Sprintf("Fusion-Installer (engine %s, %s)", commit, runtime.Version())
}

func main() {
	flags := flag.NewFlagSet("fusion-installer", flag.ContinueOnError)
	bundle := flags.String("bundle", "", "the extracted Fusion bundle (default: this program's folder)")
	state := flags.String("state", "", "records and backups (default: <bundle>/fusion-state)")
	adbPath := flags.String("adb", "", "the adb executable (default: the bundle's, then PATH)")
	allowUnsigned := flags.Bool("allow-unsigned", false, "accept a bundle without a signature (only one you built yourself)")
	lang := flags.String("lang", "", "zh or en (default: the system's language)")
	showVersion := flags.Bool("version", false, "print the version")
	if err := flags.Parse(os.Args[1:]); err != nil {
		os.Exit(2)
	}
	if *showVersion {
		fmt.Println(version())
		return
	}
	root := *bundle
	if root == "" {
		root = defaultBundle()
	}
	if *state == "" {
		*state = filepath.Join(root, "fusion-state")
	}
	language := gui.SystemLanguage()
	switch *lang {
	case "zh":
		language = gui.Chinese
	case "en":
		language = gui.English
	}
	// one installer per user: a second start brings the running window to the front and ends
	instance, err := gui.Claim(txn.AppDirectory())
	if errors.Is(err, gui.ErrRunning) {
		os.Exit(0)
	}
	go func() {
		code := run(root, *state, *adbPath, *allowUnsigned, language, instance, err)
		os.Exit(code)
	}()
	app.Main()
}

// run opens the engine and its window. A claim that failed for another reason than a running installer
// leaves this one without the single-instance socket; the engine's device locks still exclude a second.
func run(root, state, adbPath string, allowUnsigned bool, language gui.Lang, instance *gui.Instance, claimErr error) int {
	if instance != nil {
		defer instance.Close()
	}
	engine, err := gui.NewEngine(root, state, adbPath)
	if err != nil {
		return window.RunError(language, err.Error())
	}
	model := gui.NewModel(engine, language, gui.Config{AllowUnsigned: allowUnsigned})
	if claimErr != nil {
		model.Banner = &gui.Banner{Kind: "warning", Text: claimErr.Error()}
	}
	return window.Run(model, instance)
}
