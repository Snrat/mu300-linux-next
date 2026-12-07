MU300 Fusion 1.2.0

Desktop installer

- The desktop installer is now a native program; the computer no longer needs Python. There is one package per system: Windows x64, macOS (Apple silicon) and Linux x64, each with the graphical Fusion-Installer, the command-line fusion-install and a pinned ADB.
- The graphical installer is divided by function: install, uninstall, other methods (TF card, own partition, reinstall, temporary boot), update, roll back, resume and records. It names the models (U30 Air, V50, U30 Pro, F50 Pro).
- Fields that take only ASCII (passwords, addresses, confirmation words, partition size, hotspot password, APN) switch the input method off on Windows; full-width letters and digits become half-width.
- The device's host key is checked by its ed25519 key first, and the command the instructions give matches the key shown.
- An uninstallation recognizes systems other installers put on the device, and back in Android removes the Magisk modules and installer files they left.
- A device update package without desktop programs (-device-update.zip) is what the device's web update downloads.

Extension packages

- Extension bundle: one file with the signed extension catalog and every package it lists. The desktop installer can import a bundle when it installs or reinstalls and offers its extensions to tick (none by default); the new system installs them at its first boot. The device's page System → Extensions can also upload a bundle and install from it offline.
- Another extension of the same mutually exclusive group can replace the installed one: after confirmation the old one is removed and its configuration deleted (no backup), then the new one is installed; a failure puts the old one and its configuration back. The configuration includes files the packages' conffiles lists declare and the packages make themselves (such as PassWall2's /etc/config/passwall2), and the copies their removal scripts leave in /tmp (such as OpenClash's /tmp/openclash). A plain removal clears /tmp the same way.

System

- The image's packages are updated to the reviewed versions of the OpenWrt 25.12.6 feeds, with fixes such as libubox's blobmsg_json out-of-bounds read, uhttpd's unauthenticated denial of service (GHSA-p2hf-3hpj-hfpc), px5g, ca-bundle and LuCI 26.339; see the table below.
- The ucode packages stay as they were: libucode 2026.07.09 in the feed makes anchored validations accept a multi-line value whose first line matches, fixed upstream only on 2026-11-27. Please do not upgrade ucode on its own on the Software page.
- The device's scripts validate input against the whole value, unaffected by that ucode behaviour.
- Aurora theme 1.4.3.
- Hotspot fix (#511): clients that never made an IPv4 DHCP exchange (static IPv4, IPv6 only) now receive unicast IPv6; neighbour discovery and ping6 work.
- Emoji in SMS and USSD text are no longer garbled (#507).

System updates

- An update keeps the package feeds the user added with the keys they use, edited package configuration files and the files /etc/sysupgrade.conf lists, by the rules of OpenWrt's own sysupgrade.
- Note: the device's web update runs the updater of the system that is running. Updating from 1.1.0 to 1.2.0 on the web page still loses added feeds, their keys and edited package configuration files by 1.1.0's rules; add them again afterwards, or update with the desktop installer, which keeps them. Web updates from 1.2.0 on are not affected.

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

Held back (reasons in openwrt/package-upgrades.json): libucode20230711, ucode, ucode-mod-digest, ucode-mod-fs, ucode-mod-html, ucode-mod-log, ucode-mod-math, ucode-mod-nl80211, ucode-mod-rtnl, ucode-mod-socket, ucode-mod-ubus, ucode-mod-uci, ucode-mod-uclient, ucode-mod-uloop.

<!-- verification: filled in after the rc2 hardware check -->
