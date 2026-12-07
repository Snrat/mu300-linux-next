MU300 Fusion 1.2.0 Beta

This is the first public release of MU300 Fusion, a Beta for now (fusion-1.2.0-beta). The full release fusion-1.2.0 will update over it, from the device page or with the desktop installer.

Desktop installer

- The desktop installer is now a native program; the computer no longer needs Python. There is one package per system: Windows x64, macOS (Apple silicon) and Linux x64, each with the graphical Fusion-Installer, the command-line fusion-install and a pinned ADB.
- The graphical installer is divided by function: install, uninstall, other methods (TF card, own partition, reinstall, temporary boot), update, roll back, resume and records. It names the models (F50, V50, U30 Air, M3, U30 Pro, M3 Pro, F50 Pro).
- Fields that take only ASCII (passwords, addresses, confirmation words, partition size, hotspot password, APN) switch the input method off on Windows; full-width letters and digits become half-width.
- The device's host key is checked by its ed25519 key first, and the command the instructions give matches the key shown.
- Moving to Fusion from an earlier Fusion, upstream mu300-linux or another third-party port: the installer recognizes the installation on the device, proves the space belongs to the old system, removes it and then installs Fusion as new; old settings are not carried over. A container that also holds another system such as Ubuntu asks for ERASE, a third-party port also for MIGRATE; unclear cases (a changed boot chain, a region on 4K-sector storage, no container found) are refused with the reason.
- Removal also handles systems on a TF card and in an image on Android's data partition; back in Android it clears the Magisk modules and installer files earlier installers left.
- A device update package without desktop programs (-device-update.zip) is what the device's web update downloads.

Feature extension pack

- The feature extension pack (fusion-extensions-bundle.zip): one file with the signed extension catalog and every extension it lists, the one file of extensions the release offers. Its extensions form one mutually exclusive group, one installed at a time; all are rebuilt against the 1.2.0 images and today's official feeds, the LuCI libraries they bring are 26.339 like the image's, and the Software page no longer lists them as upgradable.
- The desktop installer can import the pack when it installs or reinstalls and offers its extensions to tick (none by default); the new system installs them at its first boot. The device's page System → Extensions can also upload the pack and install from it offline.
- Another extension of the same mutually exclusive group can replace the installed one: after confirmation the old one is removed and its configuration deleted (no backup), then the new one is installed; a failure puts the old one and its configuration back. The configuration includes files the packages' conffiles lists declare and the packages make themselves (such as an extension's own settings in /etc/config), and the copies their removal scripts leave in /tmp. A plain removal clears /tmp the same way.

Models

- New: the M3 Pro (MU5358E), installed as a U30 Pro without a screen with the U30 Pro's system; hostname and default hotspot name M3Pro. The screen program and the charging screen do not start and calls are not shown on a screen. Holding power shuts down; the Home key's hold and double press and the power double press can be set on the Buttons page and do nothing by default.

System

- The image's packages are updated to the reviewed versions of the OpenWrt 25.12.6 feeds, with fixes such as libubox's blobmsg_json out-of-bounds read, uhttpd's unauthenticated denial of service (GHSA-p2hf-3hpj-hfpc), px5g, ca-bundle and LuCI 26.339; see the table below.
- The ucode packages stay as they were: libucode 2026.07.09 in the feed makes anchored validations accept a multi-line value whose first line matches, fixed upstream only on 2026-11-27. Please do not upgrade ucode on its own on the Software page.
- The device's scripts validate input against the whole value, unaffected by that ucode behaviour.
- Aurora theme 1.4.3. The theme author's update source is built in: the first boot adds the author's snapshots feed and the key that ships with the theme, so the theme design page no longer asks for it; the image stays on the reviewed 1.4.3, and upgrading from that feed is the user's choice on the Software page.
- Hotspot fix (#511): clients that never made an IPv4 DHCP exchange (static IPv4, IPv6 only) now receive unicast IPv6; neighbour discovery and ping6 work.
- Emoji in SMS and USSD text are no longer garbled (#507).
- The U30 Pro, M3 Pro and F50 Pro images no longer carry Attended Sysupgrade and owut either, like the other models: they upgrade by whole-disk images and would bypass Fusion's update and rollback.
- The wireless page's "Exclude DFS channels" option for automatic 5 GHz channels and its description are translated into Chinese.

System updates

- The device's page System → System update can upload a release package and update offline: the upload is checked first (signed, for this model, newer than the installed system) and refused and deleted otherwise; a checked package installs after two confirmations, and the uploaded file is deleted afterwards.
- The update and extension pages show their finished and failed messages in Chinese on a Chinese page. After an update or rollback and its reboot the page says it is installed and rebooted with the running version, instead of still asking for the reboot.
- An update keeps the package feeds the user added with the keys they use, edited package configuration files and the files /etc/sysupgrade.conf lists, by the rules of OpenWrt's own sysupgrade.

The packages of the images are updated to the reviewed versions of the OpenWrt 25.12.6 feeds:

| Package | Was | Now | Models |
| --- | --- | --- | --- |
| ca-bundle | 20260816-r1 | 20260816-r2 | all |
| jshn | 2026.06.19~7dd12784-r1 | 2026.11.02~ff13b89e-r1 | all |
| libblobmsg-json20260213 | 2026.06.19~7dd12784-r1 | 2026.11.02~ff13b89e-r1 | all |
| libjson-script20260213 | 2026.06.19~7dd12784-r1 | 2026.11.02~ff13b89e-r1 | all |
| libubox20260213 | 2026.06.19~7dd12784-r1 | 2026.11.02~ff13b89e-r1 | all |
| luci | 26.288.56989~75a306d | 26.339.72443~397a3fe | all |
| luci-app-attendedsysupgrade | 26.288.56989~75a306d | 26.339.72443~397a3fe | f50pro, u30pro |
| luci-app-firewall | 26.288.56989~75a306d | 26.339.72443~397a3fe | all |
| luci-app-package-manager | 26.288.56989~75a306d | 26.339.72443~397a3fe | all |
| luci-base | 26.288.56989~75a306d | 26.339.72443~397a3fe | all |
| luci-lib-uqr | 26.288.56989~75a306d | 26.339.72443~397a3fe | all |
| luci-light | 26.288.56989~75a306d | 26.339.72443~397a3fe | all |
| luci-mod-admin-full | 26.288.56989~75a306d | 26.339.72443~397a3fe | all |
| luci-mod-network | 26.288.56989~75a306d | 26.339.72443~397a3fe | all |
| luci-mod-status | 26.288.56989~75a306d | 26.339.72443~397a3fe | all |
| luci-mod-system | 26.288.56989~75a306d | 26.339.72443~397a3fe | all |
| luci-proto-ipv6 | 26.288.56989~75a306d | 26.339.72443~397a3fe | all |
| luci-proto-ppp | 26.288.56989~75a306d | 26.339.72443~397a3fe | all |
| luci-ssl | 26.288.56989~75a306d | 26.339.72443~397a3fe | all |
| luci-theme-bootstrap | 26.288.56989~75a306d | 26.339.72443~397a3fe | all |
| owut | 2026.08.30~9b51eeec-r1 | 2026.11.26~66b7fee4-r1 | f50pro, u30pro |
| ppp | 2.5.2-r4 | 2.5.2-r5 | all |
| ppp-mod-pppoe | 2.5.2-r4 | 2.5.2-r5 | all |
| px5g-mbedtls | 11 | 13 | all |
| uhttpd | 2026.08.24~373145f7-r1 | 2026.11.05~93b05e0b-r1 | all |
| uhttpd-mod-ubus | 2026.08.24~373145f7-r1 | 2026.11.05~93b05e0b-r1 | all |

Held back (reasons in openwrt/package-upgrades.json): iwinfo, libiwinfo-data, libiwinfo20230701, libmbedtls21, zlib, libucode20230711, ucode, ucode-mod-digest, ucode-mod-fs, ucode-mod-html, ucode-mod-log, ucode-mod-math, ucode-mod-nl80211, ucode-mod-rtnl, ucode-mod-socket, ucode-mod-ubus, ucode-mod-uci, ucode-mod-uclient, ucode-mod-uloop.

This release differs from the candidate rc3 verified on the U30 Air only by two desktop installer fixes (the input method is off where the plan asks for yes or ERASE; a short retry when Windows refuses the cache rename while composing an image), its version, and the official feeds of the build day (December 7): iwinfo, liblzma and r8152-firmware are newer, and the feed rebuilt curl, OpenSSL, ttyd and others against zlib 1.3.2 (same versions); libmbedtls21, zlib and libiwinfo stay at rc3's versions (held back, below). These programs and libraries load normally in the images of all three models. Checked on a U30 Air: update and rollback over SSH from the graphical and command-line installers, the device's web update, switching extensions from the online catalog and an uploaded bundle, the Windows and Linux installers over wireless ADB, reinstallation, removal, a new installation that shrinks Android's data partition online, and IPv6 on the hotspot (#511). Also checked on rc3: the upload of a release on the device page and the update from it, the Chinese messages of the update page and the Chinese DFS option; the new extension builds, the rollback on the page and the two installer fixes are not yet verified on hardware (the extensions were installed with real apk on the rc3 images). V50, F50, M3, U30 Pro, M3 Pro, F50 Pro and the macOS installer are checked offline only, as are moving from other installations and emoji in SMS (#507).

Disclaimer

MU300 Fusion is released free of charge, only on this repository's Releases page. There is no paid edition, and no paid activation, licence, membership or flashing service; anyone charging in the name of MU300 Fusion has nothing to do with this project. The project is provided "as is", without warranty of any kind. Installing, updating, rolling back, removing or using it can leave a device unable to boot, lose data, void the warranty or damage modem parameters; the authors and contributors accept no liability for any of this, and you use it at your own risk.
