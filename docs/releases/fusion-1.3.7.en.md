MU300 Fusion 1.3.7

This release fixes Bluetooth that stopped working and a hotspot without data after a reset of the Wi-Fi chip. Long text messages are no longer lost, and a whole conversation can be deleted. The U30 Pro and M3 Pro can try out the hotspot's auto sleep (off by default). The kernel is still Linux 6.18.71.

Upgrading: 1.3.2 to 1.3.6 can update on the device's web page, "System → System update", with "Download and update". From 1.2.0 Beta to 1.3.1, upload MU300-fusion-1.3.7-device-update.zip with "Upload a release" on the same page, or use the desktop installer; from 1.0.0 and 1.1.0, use the desktop installer. Settings and installed extensions are kept (with a few exceptions from 1.3.3 and earlier, see below). If something is wrong afterwards, choose "Roll back to the previous version" on the "System update" page.

- From 1.3.5 and earlier: the kernel changes to 6.18.71, so back up your settings first ("Generate archive" under "System → Backup"). If the new system does not start at all, the device returns to Android by itself after several failed starts; you can then reinstall with the previous version's desktop installer (this erases the OpenWrt settings) and restore the backup. If the update reports an error, restart the device and try again. On the U30 Pro, M3 Pro and F50 Pro, wait until the device has been on for 8 minutes before you update on the web page, also when you try again.
- Also from 1.3.5 and earlier: without input power, the U30 Air and M3 switch themselves off two hours after the hotspot went to sleep; if the battery is below 15%, ten minutes after it went to sleep. This is on by default; the power key starts the device again. If you do not want it, open the "Wi-Fi auto sleep" card under "Cellular → Device management" after the update, switch off both "Power off in standby" and "In standby, power off early below 15% battery", and save.
- From 1.3.3 and earlier, also read "Upgrading" in the notes of 1.3.5 first (the file to upload is still the one of 1.3.7). An update on the web page loses a few settings once: it makes a new HTTPS certificate for the page, and the CPU and network performance settings you saved and your own files in directories such as `/etc/nftables.d` are lost; use the desktop installer to keep them. If a network saved with `wifi-client` is in range, the device joins it at the start and switches the hotspot off (U30 Air, M3, F50, V50); if you do not want that, log in over SSH and run `wifi-client forget` before updating.
- If you installed driver modules of your own for another kernel version: the updater now keeps only the modules of the new system's kernel and of the running one. Directories of other kernel versions are no longer carried over; every kernel a device had ever used left 16 to 25 MB behind. With the desktop installer this applies to this update already, on the web page from the next one on.

Wi-Fi and Bluetooth (U30 Air, M3, F50, V50)

- Wi-Fi and Bluetooth share one chip. After the chip had failed and was reset, Bluetooth stopped working, and the page showed it on but could not switch it off until the device was restarted. It now comes back by itself after the hotspot; if it was off, it stays off. The device resets a failed chip by itself only once after each start; if it fails again, restart the device.
- When the chip lost its power or was reset during a transfer, clients could sometimes connect to the hotspot but got no data until the device was restarted. The data that was stuck is now taken back, and the hotspot works again.
- Switching Bluetooth off and saving its settings no longer hang while a client is connected to the Bluetooth proxy or to the network port of a Bluetooth serial link (all models).
- Somebody using dikeckaan's original MU300 project reported that a U30 Air's hotspot stops sending after long heavy traffic. The cause is not known, and this release cannot promise to fix it, but it writes an extra log entry when it happens. Please do not restart the device then, because a restart erases the log: connect a computer by USB, open "Status → System Log" on the web page, save everything under "Kernel Log" and post it in GitHub Issues. It may contain MAC addresses of devices; remove them before you post it.

Joining another Wi-Fi network with the device (terminal command `wifi-client`; U30 Air, M3, F50, V50)

- A network that went away for a while and came back might never be joined again. The device now keeps looking, with a scan about every 20 seconds, and joins it again by itself.
- After joining a network a second time without a restart, the device sometimes did not notice that the connection was lost and did not change to mobile data. Fixed.
- After a restart with the hotspot switched off, `wifi-client` did not work at all. It does now.
- When the chip is reset while the device is on a network, it joins the network again by itself.

Text messages (all models)

- When the parts of a long message came through different service centres, they were never put together: nothing in the inbox, nothing forwarded. They now become one message. Those still on the device from before are added to the inbox after the update, but not forwarded.
- A whole conversation can be deleted: open it, choose "Delete conversation" beside its title, and delete it on the device only or on the SIM card as well.
- The recipient is no longer changed. A number typed by hand was replaced by the open conversation's when a new message arrived, and a number longer than 18 characters was cut, so a reply could go to somebody else.
- With two SIM cards, after the data SIM was switched, the page could show the text of the other card's message or delete the wrong one. Fixed.
- A part of a long message that cannot be assigned no longer holds up other messages.

Traffic and web pages (all models)

- When the accounting service gives no answer for a moment, the page keeps the last figures and says so, instead of showing "unlimited".
- Below "View SIM slot" there is now a link, "Switch data SIM". Missing English and Turkish translations were added.
- The VoNR switch (calls over 5G; "Cellular → Network locks") now chooses its parameter by the modem firmware. It did not work on the F50, which now gets the parameter that somebody else measured to work there; we have not tested it ourselves. With modem firmware 23A W26.25.1 (seen on an M3) it still cannot be set; the page says that nothing was saved, as before.

U30 Pro, M3 Pro and F50 Pro

- To try out: on battery, the hotspot of the U30 Pro and M3 Pro goes to sleep after ten minutes without anybody connected. It is off by default, because it was never tested on these models. If you want to try it, open "Cellular → Device management → Wi-Fi auto sleep (test)" and choose "Start the test"; on the M3 Pro, then press any key once. Any key or a charger brings the hotspot back; on the U30 Pro also unlocking the screen or the Wi-Fi switch on it. If it does not come back, wait a minute and a half and press a key again, or restart the device. The same card offers a test report, which you are welcome to post in GitHub Issues; it contains no hotspot name, password or phone number and is never sent by itself. Switching the device off automatically after the hotspot has slept for a while is a separate choice; the power key should then start the device again and a charger only charge it, but that was not tested on these models either.
- More fixes in the Wi-Fi driver: data was sent before the chip was awake; after a failed scan no further scan was possible; after the chip had not answered, Wi-Fi did not come back until the device was restarted (now switch the hotspot off and on again; if Bluetooth has been used since the device started, restart the device). All Pro models get the new driver, and it was not tested on a device. If a chip never confirms that it is awake, the driver sends all the same, as before. If Wi-Fi does not work properly after the update, connect a computer by USB, open the device's web page, roll back on the "System update" page, and tell us.
- The U30 Pro no longer asks the modem every 15 seconds while its screen is off.

Installer and updates

- After Android has switched its USB mode, the installer waits until the connection is stable before it goes on, so that the backup is not cut off.
- On macOS 15 and later, the first start of the installer has to be allowed under "System Settings → Privacy & Security". The guide now says so.

Packages (all models): LuCI 26.363. Login sessions use a safer random number, and an old cookie of the same name in the browser no longer prevents logging in.

The feature extension pack is the same as in 1.3.6. After a system update, installed extensions come back in the version you had; if you come from 1.3.2 or earlier, update them under "System → Extensions" afterwards, and if you listed files of an extension in `/etc/sysupgrade.conf`, use the desktop installer, otherwise the other settings in the same directory are lost. If the sign-in extension (listed as "Fusion Portal") on a Pro model is still 1.0.0-5 or older, update it to 1.0.0-6 under "System → Extensions".

Verification: every change was tested offline, and the full test suite passed on the code of the last test package. The release differs from it only in the version number and the documents.

- U30 Air (eMMC, modem firmware 23A W25.24.1): updating from 1.3.5, going back and updating again kept settings, packages and extensions. The chip was reset with a command three times during a download, and the hotspot was back after 9 to 16 seconds; it was reset the same way 17 times with Bluetooth on, and Bluetooth came back every time. `wifi-client` was tried with a home network: joining when the device starts, a lost and regained connection, and joining again after a chip reset; that the network went away was simulated on the device, the router stayed on. Standby took 48 mA on average, and a key woke the hotspot. Switching VoNR on and off worked, and so did setting it automatically when the device starts. Most of this was done with the second test package, with the corrected Bluetooth, `wifi-client` and VoNR files copied to the device separately. With the last test package, updating, three chip resets, a restart with the hotspot off and VoNR were tried again, but not the home network or standby.
- M3 (eMMC): only the first test package was installed. Of the changes above it has those for text messages and traffic, but not those for chip resets, Bluetooth, `wifi-client` and VoNR. After updating from 1.3.6, settings, accounts and extensions were there, and the traffic page, putting a long message together and deleting a conversation worked (with made-up messages).

Not tested on a device: F50, V50, U30 Pro, M3 Pro, F50 Pro and the U30 Air with UFS storage; receiving and sending real text messages and deleting them from the SIM card (the test cards have no SMS service); the automatic reset after a real failure of the chip; switching Bluetooth off or saving its settings while a client of the Bluetooth proxy or of a Bluetooth serial link is connected; a chip reset with a Bluetooth device or such a client connected; moving to another network with `wifi-client`; on the U30 Air, switching off automatically after standby, and power plugged in during standby bringing the hotspot back; a call with VoNR on; an hour or more of continuous heavy traffic (two runs of 14 and 8 minutes were tried, without a stop); installing from Android with the desktop installer.

Credits: deleting conversations, keeping the traffic page's figures, waking by the U30 Pro's screen and part of the Pro models' Wi-Fi driver come from kanoqwq; RayWang found the fault with long messages; the VoNR parameter follows BackZhao's measurement; kzaoaai reported two of the `wifi-client` faults; VORYTAB reported the hotspot that stops sending; some translations are by xietianzheng. See CONTRIBUTORS.md.

Disclaimer

MU300 Fusion is released free of charge, only on this repository's Releases page. There is no paid edition, and no paid activation, licence, membership or flashing service; anyone charging in the name of MU300 Fusion has nothing to do with this project. The project is provided "as is", without warranty of any kind. Installing, updating, rolling back, removing or using it can leave a device unable to boot, lose data, void the warranty or damage modem parameters; the authors and contributors accept no liability for any of this, and you use it at your own risk.
