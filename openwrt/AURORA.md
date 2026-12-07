# Built-in Aurora packages

`build-rootfs.sh` installs the official Aurora theme 1.4.3 and its configuration
app 1.2.5 into the rootfs. This is shared by TF and other OpenWrt installation
methods using this builder. Bootstrap remains available; Aurora remains the
default theme.

The configuration app is available under **System → Aurora Theme Design**.
English is built into the app; Chinese (Simplified) and Turkish translation
packages are included. No first-boot package download is needed.

Official source and pinned release:

- Theme 1.4.3-r20261104 (source commit
  [298dbcc7](https://github.com/eamonxg/luci-theme-aurora/commit/298dbcc7),
  `PKG_VERSION` 1.4.3): published only in the author's package feed,
  https://openwrt.eamonxg.fun/snapshots/apk/, not as a GitHub release.
  `build-rootfs.sh` and `platforms/ums9632/tools/public-inputs.lock.json` pin
  the file by SHA-256 (`cbd8044c…a831`, 185,890 bytes). The feed index
  `packages.adb` verifies with the author's key `eamonxg.pem` (SHA-256
  `b1ca40fd…9354`) and lists this file; apk installed it through that signed
  index on 2026-12-06. The package itself is not signed with that key, as with
  1.4.0, so the build installs the pinned file with `--allow-untrusted`.
  The feed is a snapshot channel: if the file is withdrawn, a build without
  the cached copy in `work/` fails on the download or the checksum, never
  with another file.
- Changes from 1.4.0: notifications can be dismissed again (upstream #103),
  faster navigation loading, and a login template that accepts LuCI's
  authentication plugin fields. The author's feed pairs this theme with the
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
image stays on the pinned 1.4.3; upgrading from the author's feed is the user's choice on the Software page.

Downloads are cached under `work/` and verified before installation. To update,
review the upstream theme/config compatibility, update the release URL, package
mounts and checksum manifest together, then rebuild. Missing UI, menu, ACL or
translation files fail both rootfs and TF package validation.

The MU300 dashboard remains a separate plugin and does not depend on this
configuration app. Its existing Aurora and standard LuCI theme support is
unchanged.
