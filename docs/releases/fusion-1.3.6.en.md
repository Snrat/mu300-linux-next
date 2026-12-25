MU300 Fusion 1.3.6

This release makes standby on the U30 Air and M3 use less power, switches them off when nobody has used them for a long time, and fixes USB networking that hung after a network restart. All models move to Linux 6.18.71.

**Please read this first: the U30 Air and M3 switch themselves off.** Without input power, two hours after the hotspot went to sleep because nobody was connected, the device switches off; below 15% battery it does so ten minutes after the hotspot went to sleep. This is on by default, also on devices that are updated. Press the power key to start the device. If you do not want this, open the "Wi-Fi auto sleep" card under "Cellular → Device management", switch off both "Power off in standby" and "In standby, power off early below 15% battery", and save; with only the first one off, the device still switches itself off below 15%. The wait can also be set to 30 minutes to 8 hours.

Upgrading: 1.3.2 to 1.3.5 can update on the device's web page, "System → System update", with "Download and update". From 1.2.0 Beta to 1.3.1, upload MU300-fusion-1.3.6-device-update.zip with "Upload a release" on the same page, or use the desktop installer; from 1.0.0 and 1.1.0, use the desktop installer. Settings and installed extensions are kept. If you come from 1.3.3 or earlier, first read "Upgrading" in the notes of 1.3.5: an update on the web page loses a few settings once, and if a network saved with `wifi-client` is in range, the device joins it at the start and switches the hotspot off (U30 Air, M3, F50, V50); if you do not want that, log in over SSH and run `wifi-client forget` before updating. On the U30 Pro, M3 Pro and F50 Pro, wait until the device has been on for 8 minutes before you update on the web page: older versions can refuse before that. If the update reports an error on any model, restart the device and try again (on the Pro models after the same 8 minutes); a refused update leaves the installed system unchanged. The kernel changes in this release, so back up your settings first ("Generate archive" under "System → Backup"); if something is wrong afterwards, go back on the "System update" page; if the new system does not start at all, the device returns to Android by itself after several failed starts, and you can then reinstall with the previous version's desktop installer (this erases the OpenWrt settings) and restore the backup.

Standby (U30 Air, M3)

- Automatic power-off: see above. The device stays on for another whole wait while it has input power, a USB device is plugged in, a Bluetooth device is connected, the Bluetooth gateway is on, a system update or an installation is running, or SMS forwarding is on. A hotspot that you switched off by hand is not standby. The same card shows when, why and at which battery level the device last switched itself off.
- Connections that departed devices leave behind are closed. After a phone or computer has left, other programs on the device and servers far away go on with its connections. They carry no data, but dozens of keep-alive packets a minute never let the modem sleep. They are now closed when the hotspot goes to sleep, at the latest after ten minutes without anybody. Measured on an M3 unplugged from a computer, with the hotspot asleep: 89 mA on average, 187 to 250 mA before.
- The time service pauses while the hotspot sleeps. It asks eight servers one by one and woke the modem for each. It goes on when a device connects, a key is pressed or power is plugged in.
- Not affected: downloads in progress (8 KB a second or more on average), new connections that carry data, connections from outside to the device, and a device on input power. The device's own long-lived connections (remote access software, for example) are closed once each time nobody is there, and the software connects again; its heartbeats still use power. A connection without heartbeats of its own, held only by TCP keep-alives (an SSH reverse tunnel without them, for example), is closed again after five idle minutes. With SMS forwarding on, or with two ways to the internet at once, tunnels over UDP are not closed.

USB networking

- When the device restarted its network (after a change of the network settings on the web page, for example) while a Windows computer was connected by USB, the computer lost the connection until the cable was plugged in again. It now comes back by itself within seconds, with NCM and with RNDIS. All models' kernels have this fix, but it was only tried on an M3.
- With RNDIS chosen, the computer gets an address early in the device's start, as with NCM (U30 Air, M3, F50, V50).

Wi-Fi and mobile data (U30 Pro, M3 Pro, F50 Pro)

- Several memory errors in the Wi-Fi driver are fixed: when a device left, or malformed fragments or aggregated frames arrived, the system could crash or Wi-Fi could hang.
- When the Wi-Fi chip did not answer, the hotspot showed as on without sending anything. This is now an error, and the chip is powered off so that the next start is clean. While Bluetooth is on the chip keeps its power: switch Bluetooth off or restart the device, then start the hotspot again.
- Traffic of connected devices is counted for each device; every device used to show the whole hotspot's numbers.
- After mobile data had been suspended, an old receive buffer could be used twice; the order is now right.
- Going back was refused once the new system had started for the first time, and updating could be refused in the first minutes after a start. Both are fixed once this release is installed.

Other fixes

- The boot recorder could make system updates and rollbacks fail until the device was restarted (all models). It no longer does.
- If CPU0's power saving states cannot be restored completely, the lightest one now stays on, and the page says so (U30 Air, M3, F50, V50).
- The LAN's IPv6 route is written only when it is missing, not every ten seconds.

Kernel and packages (all models)

- The kernel moves from 6.18.70 to 6.18.71. The U30 Air with UFS storage (as far as we know, the 1 TB version) is still untested on a device: stay on your version if that worries you, and back up first if you update.
- The C library has the security fix of OpenWrt 25.12.7 (CVE-2026-107891, a memory error with regular expressions).
- LuCI 26.358: removing a package no longer removes the packages that depend on it, and a web account that may change mount points can no longer change scheduled tasks.
- The new dropbear (SSH server) is not included: it refuses an `authorized_keys` file with wide permissions, which could lock people out.

Feature extension pack

The sign-in extension moves to 1.0.0-6, for the new counters of the Pro models; the other models can stay on 1.0.0-5. The other extensions have no new version. After a system update, installed extensions come back in the version you had, so on a Pro model with the sign-in extension, update it to 1.0.0-6 under "System → Extensions" afterwards; otherwise the usage of a device may be missing or too high.

Verification: every change was tested offline. The core programs of the four extensions in the pack other than the sign-in extension were tried by themselves in an isolated network on a computer (without the extensions' own firewall rules): once the clean-up had started, the connections left behind by a departed device were all closed within 40 seconds, and new ones worked afterwards. Two test packages ran on an M3 (eMMC): updating from 1.3.5, going back and updating again left settings, accounts and extensions unchanged; repeated restarts were fine; the automatic power-off came at the set time and the power key started the device; with NCM and RNDIS, a Windows computer came back by itself after network restarts and after the port had been switched off and on repeatedly; standby current as above. Two small changes came later: new connections are also closed after five minutes without data, and the time service pauses. The first was tried on the M3 by loading it temporarily; for the second, the time service was only stopped by hand on the M3 to measure the current, and pausing and resuming it automatically was tested offline only. The release itself was also installed on this M3: settings, accounts and extensions are there, and the hotspot, mobile data and USB networking work, but standby was not measured again.

Not tested on a device: this release on the U30 Air, F50, V50, U30 Pro, M3 Pro and F50 Pro; Bluetooth, sharing a Wi-Fi uplink and speed with the new kernel; the early power-off below 15% battery; a key interrupting the wait; the battery drain of a device that is off; staying on because of SMS forwarding, a USB device, Bluetooth or a running update.

Credits: Wi-Fi auto sleep, early RNDIS networking and CPU0's power saving states come from kanoqwq/mu300-linux; the Pro models' counters, temperature log and boot recorder follow findings and changes by HLenu; the IPv6 route follows a change by oswaldxdd. See CONTRIBUTORS.md.

Disclaimer

MU300 Fusion is released free of charge, only on this repository's Releases page. There is no paid edition, and no paid activation, licence, membership or flashing service; anyone charging in the name of MU300 Fusion has nothing to do with this project. The project is provided "as is", without warranty of any kind. Installing, updating, rolling back, removing or using it can leave a device unable to boot, lose data, void the warranty or damage modem parameters; the authors and contributors accept no liability for any of this, and you use it at your own risk.
