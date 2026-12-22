MU300 Fusion 1.3.5

This release fixes several problems that cut devices off the network: scanning for nearby Wi-Fi while devices are connected to the hotspot, the hotspot stalling during large downloads, and a LAN without addresses after a power cut during the first start. The U30 Air now charges by the battery's temperature, as the stock firmware does. All models move to Linux 6.18.70 and get OpenWrt's December Wi-Fi security fixes.

Upgrading: 1.3.2 to 1.3.4 can update on the device's web page, "System → System update", with "Download and update". Online downloads are faulty in 1.3.1 and earlier: from 1.2.0 Beta to 1.3.1, upload MU300-fusion-1.3.5-device-update.zip with "Upload a release" on the same page, or use the desktop installer; from 1.0.0 and 1.1.0, use the desktop installer. Uploading and the desktop installer also work when the device has no mobile data. Settings and installed extensions are kept, but updating on the web page from 1.3.3 or earlier generates a new HTTPS certificate for the web page and loses the CPU and network performance settings saved there, once; use the desktop installer to keep them. If you saved a network with `wifi-client` on 1.3.3 or earlier (U30 Air, M3, F50, V50), the device joins it at startup after the update and switches the hotspot off; if you do not want that, choose "Forget the saved network" in the Wi-Fi menu first. This release has a new kernel, so a backup of the settings beforehand is advisable ("System → Backup", "Generate archive"); if something is wrong afterwards, the "System update" page can go back to the previous version. For the UFS version of the U30 Air, please read "Kernel" below first.

Wi-Fi and hotspot (U30 Air, M3, F50, V50)

- Scanning for nearby Wi-Fi no longer cuts off connected devices. After "Scan" on LuCI's wireless page or `iwinfo wlan0 scan` in a terminal, devices on the hotspot still looked connected but had no internet until they reconnected. 1.3.4 and earlier all did this: once a scan was started from the hotspot or an ordinary client interface, the Wi-Fi chip no longer handed those devices' data to the system. Scans now use another kind of interface and connected devices stay online; speed drops for the second or two a scan takes. With the hotspot on, `iwinfo wlan0 scan` never listed a network before; now it does, and it says when a scan failed. The new scan does not list networks that hide their name, and lists fewer very weak ones.
- If the chip did not answer a scan, the web page's background service waited for ever and the page stopped responding; it now waits 10 seconds at most.
- Hotspot stalling during large downloads: a transmission occasionally fails to be submitted, but the driver believed it was still under way and queued everything after it, so the hotspot had no network until Wi-Fi was started again. Sending now goes on after such a failure. This fix comes from the upstream projects (see "Credits").
- `wifi-client` now refuses at once a network name over 32 bytes, a password that is not 8 to 63 bytes (or a 64-digit hexadecimal key), and control characters such as line breaks, and leaves the hotspot alone. Before, the hotspot was switched off first and came back after the join had failed.
- If saving the hotspot's first configuration fails (for example because storage is full; all models), the next start tries again instead of treating it as done.

Charging (U30 Air; also active on the M3, which has the same charger chip and image)

- Charging follows the battery's temperature. Before, the system ignored it and allowed up to 3 A even below 0 °C and above 50 °C. As in the stock firmware, charging now stops below 0 °C and from 50 °C; the limit is 0.4 A below 6 °C and 1.2 A below 11 °C; from 41 °C the current is lowered in steps, and from 44 °C the battery is charged to 4.1 V only. Between 11 and 41 °C the limit stays at 3 A as before. Your own pause and limits still apply, whichever is stricter. Without a temperature reading the limit is 0.4 A.
- When charging has stopped because the battery is too cold or too hot, the "Charging controls" card on the web page and forwarded power messages say so. From 44 to 50 °C charging ends at 4.1 V and the page shows "Stopped early: the battery is warm".
- The battery temperature is now calculated as in the stock firmware (corrected for the current, and averaged). It used to read low while charging, so the values can differ from before by a few degrees.
- This was not tested on an M3. If it keeps reporting a hot battery at room temperature and does not charge after the update, go back to the previous version and tell us.

First start and LAN

- No addresses after a power cut during the first start (all models): if power was lost before the first start after a new installation had finished (the F50, V50 and F50 Pro have no battery, so unplugging them is a power cut), the LAN gave out no IPv4 addresses at any later start, computers and phones connected but had no internet, and the device name and time zone could be lost too. The next start now repairs this. A device that already has the problem is not repaired by the update, because the system cannot tell it from DHCP you switched off yourself. Give the computer the address 192.168.77.10 with the mask 255.255.255.0, log in with `ssh root@192.168.77.1` and run: `uci set dhcp.lan.dhcpv4=server; uci commit dhcp; /etc/init.d/odhcpd restart; /etc/init.d/dnsmasq restart`. Then set the computer back to automatic addressing; if the device name or time zone is wrong, set it again under "System → System".
- When updating with settings kept, a fixed lease of yours at the address meant for the USB computer (usually 192.168.77.200) stopped DHCP and DNS for the whole LAN; your lease now wins.
- When the carrier gives several DNS servers, IPv6 ones among the first two were not announced to the LAN, so devices there could miss some or all of them; all are announced now (on devices newly installed with 1.3.0 or later).

Your own packages after a system update (all models)

- Once all of them are back, their services are restarted once, in boot order. Before, a program whose plugins came back later than itself used them only after the device's next restart.
- A dead package feed that you added no longer counts as being offline. Before, every start waited an hour and gave up after five starts, and none of the packages came back. The others are now installed at once and you are told which feed did not answer; packages only that feed has are tried again at the next few starts.

Other fixes

- Running `mu300-sms` in a terminal failed with a missing file (all models); fixed. An empty SIM no longer adds a line to the system log every 5 minutes.
- After the modem restarted by itself, mobile data could stay down because the program that restores it was not allowed to write a control file (U30 Air, M3, F50, V50); fixed.
- Startup no longer asks for seven modules the kernel does not have, so their failures are gone from the log (U30 Air, M3, F50, V50).

Kernel (all models)

- From 6.18.67 to 6.18.70, about 1,600 upstream fixes, plus one already queued for the next release: closing a TUN interface, as VPNs use, could crash the system.
- The UFS version of the U30 Air (the one known has 1 TB) was not tested on a device, because we have none. The new kernel changed an interface that our UFS driver uses; the adapted driver was tested only in an emulator, repeated power cuts included. On a UFS version, back up first, or stay on 1.3.4 if you would rather not risk it. eMMC versions are not affected.
- When flushing a disk's write cache fails, the file system now becomes read-only; before, the error was ignored although data might already have been lost.

Feature extension packs

The four extension packs have no new versions; keep using the present ones. Each was installed, run and removed on a U30 Air with the new kernel and worked; removing one leaves some settings behind, as in earlier versions.

Packages: hostapd and wpa_supplicant with the security fixes of w1.fi advisories 2026-2 to 2026-5; iwinfo 2026.12.16 (a malicious nearby hotspot could cause out-of-bounds reads and writes); dnsmasq 2.93 r6 (nine fixes, among them heap out-of-bounds writes); libustream-mbedtls r2 (`wget` no longer sends its request to a site whose certificate does not match); odhcpd 2026.12.14 (held back in 1.3.4 by a build problem, now solved); CA certificates of 2026-11-30; LuCI 26.354, translations only; dbus r5. All other packages are as in 1.3.4.

Verification: all changes were tested offline. On a U30 Air (eMMC, modem W25.24.1), two test packages were used in turn. The first did not have the scan fix yet (its Wi-Fi driver and scan programs differ from this release). With it, updating from 1.3.4, going back and updating again left the settings unchanged and brought the user's own packages back; after five restarts in a row mobile data, IPv4, IPv6, DNS and the hotspot worked each time, and the kernel log had no faults; a 45-second download averaged 553 Mbps, 2,469 submissions were not accepted meanwhile (including normal retries when the queue is full), and traffic never stopped; WPA3, group key renewal, automatic sleep and waking (by a simulated key press), Bluetooth, USB networking (NCM and RNDIS) and USB host mode switching worked. The second differs from this release only in the version number. With it, the update worked; with a computer on the hotspot, repeated scans, ten scans during a full-speed download and restarting the hotspot in the middle of a scan did not disconnect it (other than the hotspot's own restart); changing the hotspot's password worked. A 5 GHz Wi-Fi network was joined automatically after a restart; traffic moved to mobile data when it dropped and back when it returned. From 7% to 66% on a PD charger the current was the same as with 1.3.4; the battery was then filled from a computer's USB port and the page showed "Fully charged"; when the supply was changed, the battery reading reached 41.1 °C, the limit fell to 2 A at once and rose again afterwards. The first start was tested with a new system, and with forced restarts at six moments between 2.6 and 10 seconds in place of power cuts: the settings were right at the next start each time.

Not tested on a device: the UFS version of the U30 Air, and the M3, F50, V50, U30 Pro, M3 Pro and F50 Pro, which we do not have; charging below 11 °C and above 42 °C, as the battery was not cooled or heated for the test, so the too-cold and too-hot messages were tested offline only; recovery after the modem restarts by itself; a network with several IPv6 DNS servers; a dead package feed, a fixed lease at .200 and a failed save of the first hotspot configuration; an hour or more of full load; and a complete installation with the desktop installer, which has not changed in this release.

Credits: the fix for the stalling hotspot comes from kanoqwq/mu300-linux and dikeckaan/mu300-linux, with the analysis by cyjx007. The battery temperature calculation comes from LittleNineTails. Other changes draw on work by h2ch, phobbi, tx1ee, kanoqwq and dikeckaan; see CONTRIBUTORS.md.

Disclaimer

MU300 Fusion is released free of charge, only on this repository's Releases page. There is no paid edition, and no paid activation, licence, membership or flashing service; anyone charging in the name of MU300 Fusion has nothing to do with this project. The project is provided "as is", without warranty of any kind. Installing, updating, rolling back, removing or using it can leave a device unable to boot, lose data, void the warranty or damage modem parameters; the authors and contributors accept no liability for any of this, and you use it at your own risk.
