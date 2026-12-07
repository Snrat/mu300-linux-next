MU300 Fusion 1.2.1

This release fixes two problems of 1.2.0. A device with 1.2.0 or 1.2.0 Beta updates to it directly, from the device's page System → System update or with the desktop installer; its settings and installed extensions are kept.

Fixes

- WPA3 hotspot: on the F50, V50, U30 Air and M3 (Unisoc SC2355 Wi-Fi), WPA3 or mixed WPA2/WPA3 encryption left the hotspot down; with an automatic channel the log showed a failed channel selection. OpenWrt 25.12.6 sets three elliptic-curve groups (19, 20, 21) for WPA3 by default, while this chip's firmware does the WPA3 handshake itself in group 19 only, so Fusion's check refused to start the hotspot; the check also took a configuration with group 19 alone for several groups. Group 19, which every WPA3 device must support, is now the default; other groups written explicitly in the settings are still refused with the reason, and the check is fixed. The U30 Pro, M3 Pro and F50 Pro use the AIC8800 chip, where hostapd does the WPA3 handshake, and are not affected.
- Extensions page: after an extension is installed, removed or switched, its menu entries show when another page is opened, without logging in again. The browser used to keep the menu of the login, so an installed extension such as Nikki had no entry.

Other

- The licence names kanoqwq and Enceka as well, and the README is rewritten for the state of 1.2.0.

Packages: the same as in 1.2.0 (names and versions unchanged); wpad-basic-mbedtls, hostapd-common and wifi-scripts are rebuilt with the fix above and the device panel's Extensions page is updated. The ucode packages stay held back; see openwrt/package-upgrades.json.

Checked: both fixes were first tried on hardware as components. With the fixed hostapd on two SC2355 devices (a U30 Air and another device of the same system package), the WPA3-only hotspot started (also on an automatic channel) and a phone joined with SAE and PMF and reached the internet; the Extensions page was checked on the U30 Air in a browser tab with the old menu, which showed the new extension after the Extensions page and another page were opened. This release as a whole is checked offline only (the full test rounds, the comparison of the images); it was not installed on hardware. Mixed WPA2/WPA3, reconnecting after a password change and WPA3 on the U30 Pro, M3 Pro and F50 Pro are not yet checked on hardware.

Disclaimer

MU300 Fusion is released free of charge, only on this repository's Releases page. There is no paid edition, and no paid activation, licence, membership or flashing service; anyone charging in the name of MU300 Fusion has nothing to do with this project. The project is provided "as is", without warranty of any kind. Installing, updating, rolling back, removing or using it can leave a device unable to boot, lose data, void the warranty or damage modem parameters; the authors and contributors accept no liability for any of this, and you use it at your own risk.
