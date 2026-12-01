MU300 Fusion 1.1.0

- System updates now use signed full releases. The differential OTA (system patch plugin, Diff Studio) and the Android app are removed.
- New device web page "System -> System update": when opened, or on "Check for updates", it looks for a newer release on this project's GitHub Releases and, after two confirmations, downloads and installs it. Settings, accounts, vendor files and your packages are kept, and the old system stays as the previous version you can roll back to. The update source can point to a mirror.
- New device command fusion-update: check, download, apply, rollback, status, clean.
- The portable entry Fusion-Install.py gains "update" and "roll back" (--update, --rollback): update an installed device from a computer over SSH, including devices on 1.0.0.
- The release index fusion-index.json and the bundle are signed with the release key; the device and the computer check them, and unsigned or wrongly signed releases are not installed.
- Fix: installer ZIPs built on Windows recorded ordinary files as world-writable.

Tested on a U30 Air; V50, U30 Pro and F50 Pro are verified offline only.
