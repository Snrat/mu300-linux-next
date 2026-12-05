package gui

import "golang.org/x/sys/windows"

// SystemLanguage is the user's preferred Windows display language.
func SystemLanguage() Lang {
	if names, err := windows.GetUserPreferredUILanguages(windows.MUI_LANGUAGE_NAME); err == nil && len(names) > 0 {
		return languageOf(names[0])
	}
	return English
}
