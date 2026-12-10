MU300 Fusion 1.3.0

This release adds several data-usage and SIM features, moves the kernel to Linux 6.18.67 and fixes a few problems. A device with 1.2.1, 1.2.0 or 1.2.0 Beta updates to it directly, from the device's page System → System update or with the desktop installer; its settings and installed extensions are kept.

New

- Global data alert: when the active data SIM reaches its plan, its daily allowance or its cutoff limit, an alert shows on any page of the device's web interface; once closed it does not come back in the same login, and closing it does not lift a cutoff. (From kanoqwq/mu300-linux)
- Billing year: Data usage takes a yearly allowance and the day the billing year starts; the year's use is summed from the daily records, which are now kept for 400 days. The cycle and the billing year can each be corrected with the operator's figure, as used or as remaining. The page and the dashboard first show what is left of the period closer to its cap; the yearly cap raises an alert, and the cutoff protection has a separate "also cut off at the yearly allowance" (off by default). (From dikeckaan/mu300-linux#519, MichaelJiangg's #457)
- SIM PIN/PUK unlock: when a card asks for its PIN or PUK, the SIM page shows an unlock box. The PIN and the PUK go to the modem through their own interface only, never into the AT history, a log or a reply; the page reads the card's state when it opens and after an unlock. (From kanoqwq/u30pro_openwrt#7, tinyc-z)
- Call forwarding: "also alert on missed and ended calls" can be turned on (off by default; it needs incoming call alerts on). A forwarded call that is not answered sends a missed-call alert, an answered one an ended alert when it ends; a call declined on the U30 Pro screen sends none. The modem is asked only when it reports a call event, never on a timer. (From dikeckaan/mu300-linux#551, shangjie1998's call notifications)
- Dashboard: on LTE, the Timing Advance and the rough distance to the cell; on 5G SA the modem gives no such value and none is shown. (From dikeckaan/mu300-linux#547, Eliott PXL)
- Wi-Fi auto sleep (U30 Air): on battery, with no device on the hotspot, the hotspot turns off after 10 minutes by default and a short press of the power key wakes it; it does not sleep on external power. (From kanoqwq/mu300-linux)
- The LTE band table is picked by model and modem firmware, and the modem is asked for its bands once at boot; the U30 Air's band page now shows its 8 LTE bands.
- IPv6-only operators: the modem dials and keeps the connection when it gets an IPv6 address only.
- IPv6 DNS for the LAN: a relayed IPv6 bearer can announce the modem's IPv6 DNS servers to the LAN (turned on as documented).
- U30 Pro screen: a data card and data details page, a full-screen data alert, a "Data" switch in the control centre (it asks first when a cutoff holds), a certification page, the live LAN address and a Wi-Fi sleep menu, with the billing year. (From kanoqwq/u30pro_openwrt)

Fixes

- Data usage: once more than 93 days had traffic, every sample of the data usage service failed. Fixed, and reported upstream (kanoqwq/mu300-linux#15).
- Bluetooth events: after a page left and came back, the Bluetooth page got no more updates. Fixed.
- The Wi-Fi driver no longer writes the hotspot password and key-bearing firmware commands to the kernel log.
- After a data SIM switch that left the network interface unavailable, the WAN comes back by itself (V50, U30 Pro, F50 Pro).
- The login page's "format is not a function" error is gone with the Aurora theme 1.4.4.
- Only a complete SIM identity is cached; stopping the modem log service also ends its readers.

Hardware

- Kernel Linux 6.18.67 (was 6.18.54).
- U30 Air: the stock long-charge protection: after 16 hours on power, charging stops at 80% and resumes at 70%, and the count restarts when power is removed; when the charging settings pause or limit charging, those settings control the charger.
- MU300 family (Unisoc UMS9620): the unused camera and display power domains are switched off.
- Marlin3 Bluetooth: LE address resolution is left to the host (from dikeckaan/mu300-linux#515).

Other

- The build checks the signature of the OpenWrt download list and refuses root filesystem archives whose files keep a build host's owner.
- U30 Pro packaging retires the module directory of the earlier kernel.

Packages: LuCI moves from 26.339.72443~397a3fe to 26.342.43300~beae246 (between them only luci-app-mwan3 changed, which the images do not carry; the images' LuCI packages have the same sources), the Aurora theme from 1.4.3 to 1.4.4; everything else is as in 1.2.1. The ucode packages stay held, see openwrt/package-upgrades.json.

Verification: every batch was tested as a full update on a U30 Air: from 1.2.0 Beta through three test builds, with the settings and extensions kept and the 27-section check as in the 1.2.0 round; the last test build is this release's code with another version name. Tested on the device: Wi-Fi auto sleep and its key wake, the global data alert on every page, the LTE band table, the long-charge protection taking and handing back the charger (with the 16 hours shortened for the test), the switched-off power domains, the Bluetooth event bridge, and the new data usage, SIM, SMS forwarding and dashboard pages. The release itself went through the full offline regression. Not yet verified on a device: the Timing Advance on LTE, a real PIN/PUK unlock, a real missed or ended call, an alert and a cutoff at the yearly allowance, an IPv6-only operator, a Bluetooth LE connection, the power saved by the switched-off domains, and every change on the U30 Pro, M3 Pro and F50 Pro (the screen included); nor was 1.2.1 updated to this release directly on a device, which uses the same update path as the test builds.

Disclaimer

MU300 Fusion is released free of charge, only on this repository's Releases page. There is no paid edition, and no paid activation, licence, membership or flashing service; anyone charging in the name of MU300 Fusion has nothing to do with this project. The project is provided "as is", without warranty of any kind. Installing, updating, rolling back, removing or using it can leave a device unable to boot, lose data, void the warranty or damage modem parameters; the authors and contributors accept no liability for any of this, and you use it at your own risk.
