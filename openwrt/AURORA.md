# Built-in Aurora packages

`build-rootfs.sh` installs the official Aurora theme 1.4.4 and its configuration
app 1.2.5 into the rootfs. This is shared by TF and other OpenWrt installation
methods using this builder. Bootstrap remains available; Aurora remains the
default theme.

The configuration app is available under **System → Aurora Theme Design**.
English is built into the app; Chinese (Simplified) and Turkish translation
packages are included. No first-boot package download is needed.

Official source and pinned release:

- Theme 1.4.4-r20261209 (source commit
  [1e0488f3](https://github.com/eamonxg/luci-theme-aurora/commit/1e0488f3),
  `PKG_VERSION` 1.4.4): published only in the author's package feed,
  https://openwrt.eamonxg.fun/snapshots/apk/, not as a GitHub release.
  `build-rootfs.sh` and `platforms/ums9632/tools/public-inputs.lock.json` pin
  the file by SHA-256 (`bae3f2f3…d7fa`, 185,897 bytes), and
  `tools/build-layout.json` names the UMS9632 cache copy. The feed index
  `packages.adb` (`ee7c8b31…8c75` on 2026-12-10) verifies with the author's key
  `eamonxg.pem` (SHA-256 `b1ca40fd…9354`) and is rejected as untrusted without
  it; apk installed this file through that signed index in a throwaway container
  on 2026-12-10. The package itself is not signed with that key, as with 1.4.0
  and 1.4.3, so the build installs the pinned file with `--allow-untrusted`.
  The feed is a snapshot channel: if the file is withdrawn, a build without
  the cached copy in `work/` fails on the download or the checksum, never
  with another file.
- Changes from 1.4.3 (`298dbcc7`, the only commit between them): the login page
  loads `cbi.js` too. LuCI 26.339's `luci.js` needs its `String.prototype.format`
  while it starts, and the login page threw
  `"%s/%s.js%s".format is not a function` in the console (our report,
  eamonxg/luci-theme-aurora#104). Compared file by file with 1.4.3, only
  `header.ut` differs: that line and the asset version strings 1.4.3 → 1.4.4.
  The 1.4.3 file has been withdrawn from the feed.
- Changes from 1.4.0 to 1.4.3: notifications can be dismissed again (upstream
  #103), faster navigation loading, and a login template that accepts LuCI's
  authentication plugin fields. The author's feed pairs these themes with the
  same configuration app 1.2.5 and translations 26.262.58276 as pinned here.
- https://github.com/eamonxg/luci-app-aurora-config/releases/tag/v1.2.5
- `aurora-config-packages.sha256` pins the three official release assets.

The author's update source is built in (2026-12-07): `etc/uci-defaults/96-aurora-feed` does on the first boot
what the "Add" button of System → Aurora Theme Design does, so the page no longer asks on a new installation.
It installs the signing key that ships with the configuration app (`/usr/share/aurora/feed/eamonxg.pem`) into
`/etc/apk/keys` and adds `https://openwrt.eamonxg.fun/snapshots/apk/packages.adb` to
`/etc/apk/repositories.d/customfeeds.list` unless a line of that host is already there. The image keeps the
package's own `customfeeds.list`, so the build's reviewed package list is not affected and a system update keeps
the device's file (its own feeds and this line); a removed line comes back after the next system update. The
image stays on the pinned 1.4.4; upgrading from the author's feed is the user's choice on the Software page.

Downloads are cached under `work/` and verified before installation. To update,
review the upstream theme/config compatibility, update the release URL, package
mounts and checksum manifest together, then rebuild. Missing UI, menu, ACL or
translation files fail both rootfs and TF package validation.

The MU300 dashboard remains a separate plugin and does not depend on this
configuration app. Its existing Aurora and standard LuCI theme support is
unchanged.
