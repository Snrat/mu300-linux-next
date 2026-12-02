MU300 Fusion 1.1.0

- System updates now use signed full releases. The differential OTA (system patch plugin, Diff Studio) and the Android app are removed.
- New device web page "System -> System update": when opened, or on "Check for updates", it looks for a newer release on this project's GitHub Releases and, after two confirmations, downloads and installs it. Settings, accounts, vendor files and your packages are kept, and the old system stays as the previous version you can roll back to. The update source can point to a mirror.
- New device command fusion-update: check, download, apply, rollback, status, clean.
- The portable entry Fusion-Install.py gains "update" and "roll back" (--update, --rollback): update an installed device from a computer over SSH, including devices on 1.0.0.
- The release index fusion-index.json and the bundle are signed with the release key; the device and the computer check them, and unsigned or wrongly signed releases are not installed.
- New device web page "System -> Extensions": install extension packages from the signed extension catalog on this project's GitHub Releases, update or remove installed ones on their own, or upload a signed package to install offline. Only one extension of a mutually exclusive group can be installed. Extensions are released on their own schedule, independent of the system version.
- A full system update keeps the installed extensions: the new system installs them again at its first boot, with their settings. A 1.0.0 device being updated gets packages for the new system from the extension catalog; the portable entry can also supply them with --extension.
- Extension packages and the extension catalog are signed with the release key; unsigned extension packages are refused by default. The device command fusion-update gains extensions, extension-install and extension-remove; mu300-ext updates an extension in place and goes back to the installed version if that fails.
- Fix: after an update or a reinstall that keeps the settings, the first boot no longer sets the hostname, time zone, language, theme, status lamps, LAN, WAN, DHCP and firewall settings back to their defaults.
- Fix: installer ZIPs built on Windows recorded ordinary files as world-writable.

Tested on a U30 Air; V50, U30 Pro and F50 Pro are verified offline only.
