# Findings: running Linux on the ZTE F50 / MU300 (Unisoc T760)

Everything below was verified on a ZTE F50 (hardware MU300, firmware `MU300_ZYV1.0.0B09`,
Android 13, stock kernel `5.4.254-android12-9-g9c6342244991`) during September 2026.
Each item lists the symptom, the root cause and the fix, so it can be reused for other
UMS9620 devices (for example the ZTE U30 Air).

## Hardware and firmware facts

| Item | Value |
|---|---|
| SoC | Unisoc T760 (UMS9620, "qogirn6pro"), board `ums9620_2h10_feimao` |
| RAM | 2 GiB (about 1.4 GiB visible to Linux, the rest is reserved for modem/TEE) |
| Storage | eMMC, about 58.25 GiB (122159104 sectors) |
| PMIC | UMP9620 (+ UMP9621), charger IC bq2560x/sgm41513, fuel gauge sc27xx-fgu |
| Wi-Fi/BT | SC2355 "Marlin3" on PCIe, firmware `MARLIN3_20A_RLS2_W24.45.4` |
| USB | DWC3 (`25100000.dwc3`) + MUSB (`musb-hdrc.1.auto`), Type-C on the PMIC |
| Bootloader | Unisoc LK ("sprdlk"), Trusty TEE, A/B slots |
| Boot images | boot and vendor_boot are Android header v4, page 4096, LZ4 legacy ramdisks |

## Boot chain and safe testing

### 1. Slot b one-shot trial (never touch boot_a)
* Linux is written to **boot_b** only, and the 32-byte AOSP `bootloader_control` block at
  offset `0x800` of `misc` is set so that slot b has the highest priority.
* **Unisoc LK treats `tries_remaining == 1 && successful_boot == 0` as an already failed boot**
  (`ANDROID: slot 1 booted fail, rolling back spl and reboot into normal`). A one-shot trial therefore
  needs `tries_remaining = 2`: LK decrements it to 1 and boots slot b; if that boot fails, the next boot
  rolls back to slot a.
* Linux `init` writes the original slot-a block back to `misc` as one of its first steps, so any later
  reboot returns to Android.
* The `uboot_log` partition contains LK's ring log. It is the best source for "which slot was chosen" and
  "why did it reset" (`rst_mode`, `charge first poweron reset`, watchdog flags).

### 2. Boot ramdisk must be LZ4 legacy
* Symptom: `RAMDISK: lz4 image found at block 0`, `RAMDISK: incomplete write (-28 != 8388608)`, then
  `VFS: Unable to mount root fs on unknown-block(1,0)`.
* Cause: vendor_boot's ramdisk is LZ4 legacy; a gzip boot ramdisk appended to it is not unpacked as an
  initramfs by this 5.4 kernel, which then falls back to the legacy `/dev/ram0` image path.
* Fix: compress the boot ramdisk with `lz4 -l`. Also add a `dev/console` node to the cpio.

### 3. Logs without a serial console
* The stock cmdline has `loglevel=1`, so nothing reaches `console-ramoops`.
* pstore only survives a warm reset. Most failures on this device end in a power cut, so init also
  persists its stage list and `dmesg` into unused space inside **boot_b at 48 MiB (8 MiB)**; it is read
  back from Android.
* A USB CDC-ACM function (`acm.GS0`) next to ECM gives a login console on the host
  (`/dev/cu.usbmodem*` on macOS) that works even when networking does not.

## Hardware bring-up with the vendor modules

### 4. USB gadget dependency chain
The UDC only appears when the whole chain probes, in this order:
`extcon-usb-gpio` (the PHY node references `extcon-gpio`) → PHYs → `sc27xx_adc` → `sprd_battery_info`
→ `sprd-charger-manager` → `sc27xx_fuel_gauge` → `bq2560x-charger` (provides the `otg-vbus` regulator used as
`vbus-supply` by DWC3 and MUSB) → `dwc3-sprd` / `musb_sprd`.
* **`sc27xx_adc` must be loaded before the fuel gauge.** The vendor `sc27xx-fgu` driver returns a hard error
  (not `-EPROBE_DEFER`) when its IIO channel is missing and is never probed again.
* The exact working order of the 86 modules is in `boot/module-order.txt`.

### 5. The ~290 s power cut (PM co-processor watchdog)
* Symptom: Linux runs normally, then the device loses power about 290 s after boot. LK shows
  `charge first poweron reset`, not a watchdog reset.
* Cause: the PM co-processor (CM4, `pm_sys`) runs its own watchdog. `sprd_pmic_wdt` disarms it by sending
  `watchdog rstoff` over an SIPC sbuf channel, but that channel only becomes ready after Android's
  `modem_control` reloads `pm_sys` (and the modem) through Trusty (`kernelbootcp` TA).
* Fix: run Android's own `/vendor/bin/modem_control` in a chroot with Android's bionic linker and
  libraries. Requirements that were each discovered by failure:
  1. Copy `/dev/__properties__` from a running Android so property reads work.
  2. Create `/dev/block/by-name` links and apply Android's node ownership (`ueventd.rc` plus `chown`/`chmod`
     from vendor `init*.rc`), because `modem_control` drops to uid `system` (1000).
  3. Bind-mount a copy of `/proc/cmdline` with `androidboot.slot_suffix=_a` so it loads the `_a` modem images
     (LK passes `_b` when booting the trial slot).
  4. **Exec the binary directly.** `sprd_modem_loader` rejects every ioctl/write unless `current->comm` is
     exactly `modem_control` (`drivers/unisoc_platform/modem_loader`); running it as
     `linker64 /vendor/bin/modem_control` makes the task name `linker64`.
  5. Provide a sink for liblog (`tools/logdw`, listens on `/dev/socket/logdw`), otherwise the daemon's logs vanish.
* Result: `kbc_verify_all_avb2() ret = 0`, `SEC_KBC_START_CP() ret = 0`,
  `sprd-pmic-wdt: sbuf ready for pmic wdt init!`, `Modem Alive`, and no more power cut.

### 6. Load average of about 12 is not CPU usage
Vendor kernel threads (`sprd-rotation/N`, `sipa-*`, `slog`) wait in `D` state; Linux counts them in the load
average. `top` shows about 98 % idle.

## Custom kernel

### 7. Matching source
* The ZTE U30 Air kernel (`github.com/Enceka/android_kernel_zte_ums9620_mifi_u30air`, "downloaded from ZTE
  opensource") is exactly 5.4.254, covers 137 of the 150 F50 vendor modules and all but one derived config
  symbol of the F50 stock config.
* Missing from that tree: camera/display/GPU/touch modules (not used on this device) and the Wi-Fi driver
  `sprd_wlan_combo`, which is taken from the realme C51/C53 AndroidT kernel_modules drop.
* An older Unisoc 5.4.147 tree lacks the whole qogirn6pro USB stack and is not usable.

### 8. Build notes
* Full LTO needs more than 8 GiB in the linker step; ThinLTO keeps CFI and links fine.
* Stock config + `kernel/mu300-linux.fragment` adds devtmpfs, fhandle, autofs, SysV IPC, namespaces, nftables,
  btrfs/xfs/squashfs, NFS/CIFS, USB serial/modem/audio host drivers, crypto user API, CDC-ACM gadget, and removes
  `STATIC_USERMODEHELPER` and forced module signatures.
* All vendor modules must be rebuilt from the same tree (symbol CRCs change).

## Root filesystem on free eMMC space

### 9. Unused space after userdata
* `userdata` is 20 GiB and ends at sector 54218752; the GPT's last usable LBA is 122155007 and the backup GPT
  is at the very end. About **32.4 GiB between them belongs to no partition** and read back as zeros.
* The rootfs is an ext4 filesystem (`mu300root`) at byte offset `27762098176` (sector 54222848), 32.39 GiB,
  accessed through a loop device with an offset. **The GPT, userdata and all Android partitions are unchanged.**
* `userdata` uses metadata encryption (`dm-default-key`, `inlinecrypt`), so it cannot be shrunk or shared.

### 9b. There is no second home for the rootfs
Asked for often, because a smaller eMMC variant leaves less free space behind `userdata`. Measured on the device:

* **An image file inside `userdata` cannot work.** Metadata encryption covers the whole partition, not just file
  contents: `mmcblk0p75` reads as ciphertext from Linux - 4079 of the first 4096 bytes are non-zero, no ext4 magic
  at `0x438` (`2d81`), no f2fs magic at `0x400` (`58931da1`). The same `dd` on our own region returns `53ef` and
  the label `mu300root`, so this is the partition and not the reader. The key lives in keymaster and `metadata`
  and Android unwraps it at boot, so a file created from Android is unreadable from Linux whatever we do to it.
* **`blackbox` (500 MiB) and `fulldumpdb` (2 GiB) are not spare.** They look unused, but sampling shows
  `fulldumpdb` non-zero in 16 of 16 samples (it starts with a `note` record) and `blackbox` in 1 of 16: the
  firmware writes crash dumps there.
* So the gap after `userdata` is all there is. The installer no longer demands 4 GiB of it: the installed systems
  measure ~320 MiB (OpenWrt) and ~580 MiB (Ubuntu) and an update keeps the previous one as `<os>.old`, so it asks
  for 800 MiB, 1.6 GiB or 2.4 GiB depending on the choice, and prints the eMMC size and the end of the last
  partition, which identifies the variant when it still does not fit.

* **On the 32 GB variant the space can be made, by shrinking `userdata` - EXPERIMENTAL.** Reported in issue #2
  on a unit whose eMMC is 29.12 GiB (61079552 sectors) with partitions ending at sector 40095744 and `userdata`
  filling the rest, so `--check` computed a negative free size and refused. Shrinking `userdata`'s GPT entry
  left 10 GiB behind it and the installer then ran unmodified.
  * Why only `userdata`: it is the **last** partition, so its end moves and nothing else does. Every other
    partition keeps its offset and the AVB descriptors and the boot chain stay valid. That is the entire
    safety argument, and it does not transfer to any other partition on these devices.
  * `install.sh` offers it when there is no room, asks how many GiB to give Linux and keeps at least 4 GiB for
    Android and 800 MiB for Linux, and requires ERASE to be typed. `uninstall.sh` offers to grow it back, off
    by default because on the 64 GB variant that would hand the factory gap to Android.
    `tools/resize-last-partition.py` does the edit: it validates both GPT copies and every CRC first, refuses
    if the named partition is not the last one, and re-reads what it produced before handing it over. The
    backup GPT is written before the primary, so a power cut between the two leaves the old table and a device
    that still boots.
  * **It rewrites the partition table and erases everything in Android.** Take a full backup first
    (`tools/backup-device.sh`), and treat the path as experimental: it has been done by hand on one device.

### 10. Mounting gotchas
* busybox `mount -o loop,offset=` only creates a loop for regular files; for a block device the options go to
  ext4 and fail with `EINVAL`. Use `losetup -o` and verify `/sys/block/loopN/loop/offset`.
* Android's `losetup -f` can return a loop index whose node does not exist yet; allocate, wait for the node and
  refuse to attach the same offset twice (two loops mounting one ext4 corrupted it once).
* Toybox `od` on 64 MiB is extremely slow; never interrupt a safety check, an interrupted pipeline "passed" once.

## Ubuntu on kernel 5.4

The root filesystem moved from Ubuntu 26.04 to 24.04 LTS: 26.04's userland starts to depend on syscalls newer than
5.4 (below), 24.04 is supported until 2029 and runs on 5.4 without workarounds.

### 11. systemd 259 works on 5.4
5.4 is systemd's minimum baseline; the system boots to `running` with the `old-kernel` taint.

### 12. USB Ethernet must be up before the host activates ECM
* Symptom: macOS shows the "MU300 Linux USB Ethernet" interface as `inactive` forever, no DHCP, although on the
  device `usb0` is UP with carrier.
* Cause: `usb0` was only brought up by a systemd unit a few seconds after the UDC was bound. f_ecm reports the link
  in its first CONNECT notification and macOS' `AppleUserECM` does not pick up a later "connected" notification.
* Fix: `ifconfig usb0 up` immediately after binding the UDC in the initramfs.

### 13. Userland needing newer syscalls
* Ubuntu 26.04's GNU `tar` (1.35+dfsg-4ubuntu0.4) fails with `Cannot stat: Function not implemented` for every
  path, creating and extracting: it resolves paths with `openat2` (Linux 5.6) and has no fallback. 24.04's tar does
  not use `openat2`.
* `ssh.service` is socket-activated (24.04 and 26.04); enable `ssh.socket`, not only `ssh.service`.
* Extracting an archive that contains a `lib/` directory over Ubuntu replaces the `/lib -> usr/lib` symlink with a
  directory (systemd then disappears). Always ship files under `usr/lib/...`.
* `docker export` leaves `/etc/hostname` empty.

### 13b. One reader at a time on the modem's AT tty, and reopen it after a modem restart
`/dev/stty_nr*` are SIPC channels, not real serial ports, and the data goes to **one** reader. While a process
holds the channel, a second one that opens the device reads nothing - it is not broken, it is simply not the owner.

Both of the things this section has claimed over time are true, of different situations, and telling the two apart
is the whole problem:

* A descriptor that was open **across a modem restart** (`AT+SFUN=4`, or a CP crash) refers to a channel that no
  longer exists, so it reads nothing - and because it still occupies the device, every other opener is shut out
  too, which is what made it look permanent. Closing it and opening the device again fixes *that* case
  immediately. Measured: with the daemon holding a stale descriptor, all six channels are silent; with the daemon
  stopped, all six answer `OK` at once.
* **Closing the descriptor while the modem is running does the opposite: the channel never answers again.**
  Measured on 5.4, with `AT+CGACT?` answering normally minutes earlier: `mu300-atd` was killed and started again -
  one close, one open, nothing else - and from then on `/dev/stty_nr1` accepted writes and returned nothing, for
  the remaining forty minutes of that boot. Everything tried against it failed: opening it raw with no daemon at
  all, opening `nr0`-`nr5` together, draining `nr0`, and `/etc/init.d/mu300-vendor restart` - `modem_control`
  re-attaches without reloading the modem (the kernel logs `modem_control has get lock 0`, and no boot follows).
  Only a reboot brings it back. The modem is fine throughout: `nr0` keeps delivering `+SIND` and `+ECIND`, and
  debugfs `modem` still reports `run_state: 1`.

A reopen is therefore the only cure for one case and the cause of the other, so the daemon needs evidence before
it decides, and `nr0` is that evidence: the modem's unsolicited output never stops while it is running, so a `nr0`
that is still producing lines means the modem is alive and this descriptor is fine - whatever else is wrong,
closing it can only make things worse.

Three rules follow, and `mu300-atd` implements all three:

* **Exactly one owner.** The daemon holds the tty and serves one command at a time through a pair of fifos in
  `/run/mu300-at`; `mu300-at "AT+CSQ"` asks it, and `mobile-data` uses it automatically when it is running. Nothing
  else may open the device - including `stty -F`, which is an open and a close of its own.
* **Drain `nr0`.** It is read continuously into a capped log under `/run/mu300-at/urc/`, the way Android's RIL
  holds all six channels open. It is not a cure for a silent channel - that was tried - but registration and PDP
  changes are announced there and nowhere else, and `stty_nr0.log` is what the reopen rule below is built on.
  `nr2`-`nr5` are left alone by default (`MU300_AT_URC_CHANNELS` takes them): a drainer owns its channel as
  completely as the daemon owns `nr1`, and measured, those four say nothing at all.
* **Reopen only when the modem is really gone.** Five unanswered commands, at most one reopen every five minutes,
  and only when `stty_nr0.log` has been quiet for 240 s as well. The earlier rule - reopen after two or three
  unanswered commands - traded a working modem for a dead one on any device busy enough to miss a few replies.

"Exactly one owner" has to be enforced, not assumed. On the mainline kernel the modem kept going quiet a few
minutes after every boot, and it was neither the channel nor the modem: **a second `mu300-atd` had been started**
(procd respawning it, a service started twice). Two daemons read the same `/dev/stty_nr1` and each gets part of
every reply, and the newcomer removes and recreates the command fifo under the one already running, so every
command returns empty. What follows looks exactly like a lost network - the watchdog sees no context, takes the
interface down, netifd tears `wan` down and rebuilds it for ever - while the modem is untouched: stopping every
daemon and starting a single one answered `+CSQ: 43,24` with `+CGACT:1,1` still active. `mu300-atd` now takes
`/run/mu300-at/lock` before it opens the tty or creates the fifo; a second instance waits there instead of
exiting, so a spare is always ready to take over if the owner is killed.

The lock alone was not enough, because `mobile-data` could still walk past it. Its `at()` asks the daemon when
`/run/mu300-at/cmd` exists and opens `/dev/stty_nr1` itself when it does not - and "no fifo" is not the same as
"no daemon". Remove `/run/mu300-at` under a running `mu300-atd` (a stale lock cleaned up by hand, a `tmpfiles`
sweep) and the daemon keeps its descriptor while the fifo is gone, so every `mobile-data` call takes the direct
path and becomes a second reader on a channel that hands each line to exactly one of them. Found on the device:
`mu300-at` reporting "the daemon is not reading commands" while `/proc/*/fd` showed `mu300-atd` *and*
`mobile-data watch` both holding `/dev/stty_nr1`. `mobile-data` now checks `/run/mu300-at/lock/pid` before it
opens anything: a live `mu300-atd` behind that pid means "refuse and say so", and otherwise it takes the same
lock for the length of the command. `tty_setup` obeys the same check, since `stty -F` is an open and a close.

Also make sure only one bring-up runs at a time: `mobile-data up` from the service and from the watchdog used to
run concurrently, and the two of them take the channel lock away from each other for every single AT command, so
neither finishes. `mobile-data` now holds `/run/mu300-mobile-data-up.lock` while it works, `down()` leaves the
context alone while a bring-up owns the channel, and only one watchdog runs.

Verified on 5.4 after these changes: a full `down`/`up` cycle followed by AT queries, and 12 queries over two
minutes with the watchdog polling at the same time - all answered, no reopen needed.

A lock for this has to avoid one trap: **ash and dash run an `EXIT` trap when a subshell exits**, and the daemon
runs a subshell per command (`reply=$(collect ...)`). A `trap 'rm -rf $LOCK' EXIT` therefore deleted the lock a
second after taking it, and the next daemon walked straight in - the very failure the lock was meant to stop, now
happening every few seconds. Clean up on `INT`/`TERM` only, and only when the pid in the lock is still ours.

### 13b-2. The modem stops answering on Linux - and it is not the mainline port (open)
**Measured on both kernels and on stock Android, in that order, and the answer is not what it looked like.** The
modem stops talking to the AP partway through every Linux boot and never comes back without a reboot:

| System | First AT reply | Then | `sipa_eth0` |
|---|---|---|---|
| mainline 6.18.52 | 67 s | silent 22 s later | address, `rx=0` |
| vendor 5.4.254 | 60 s | silent 17 s later | address, `rx=0` |
| stock Android 13 | - | keeps working | address, **`rx=104`** |

So this is **not a regression in the mainline port**: the vendor kernel the device shipped with fails the same way
on the same day, and Android on the same hardware, SIM and carrier passes traffic. What is missing is on our side
of userspace, and it is missing on both kernels. Android runs a full modem stack (RIL, `phoneserver`/`atcmdsrv`,
`slogmodem`, the IMS bridge); we run `modem_control`, `cp_diskserver` and `refnotify` and nothing else - and
`refnotify` cannot even open `/dev/stime_ch` (ENODEV, the time-sync channel), on both kernels. The 5.4 module list
also loads `sipa_usb`, `sprd_pamu3` and `sfp_core`, none of which the mainline build has, though 5.4 shows `rx=0`
with them, so they are not sufficient by themselves.

The rest of this section is what was measured while the failure was still thought to be mainline's. Typical run: `+CSQ: 44,26` at 67 s, nothing at 89 s. What dies is the CP's side of SIPC - the outbox
(CP -> AP) mailbox interrupt stops counting, the modem's own log stops at the same moment, and after the mailbox
fix (13e) the AP's messages still go out and are simply never answered. Restarting the vendor daemons does not
recover it; `modem_control` reloading the modem does not either.

The timing is not fixed: measured deaths 24 s to 60 s after the first successful command (53 s, 87 s, 90 s, 91 s,
109 s of uptime), and not a fixed number of commands either - ten in a fast loop, four at one command every ten
seconds.

Ruled out by measurement, so that nobody spends another evening on them:

* **Our own boot recorder.** It did write 8 MiB to the eMMC every five seconds and that is worth fixing on its own
  (§ below), but with it disabled the channel still died.
* **A cached alias of the modem's shared memory.** The vendor device tree marks these reservations without
  `no-map` (only `rebootescrow` has it), so the 5.4 kernel maps them exactly the same way.
* **The modem power manager.** `sprd_mpm_init_resource_ops()` is never called in the 5.4 tree either, so the NULL
  request/release callbacks are normal for this SoC.
* **The data attach.** With `wan` disabled and no `AT+CGDATA` at all, the channel dies just the same.
* **Two daemons on the channel** (real bug, fixed in 13b) and **the modem log ring filling** (real, 257 KB were
  sitting unread, drained now) - neither stops the failure.
* **A full software mailbox queue** (real bug, fixed in 13e) - the AP can send again, and the modem still goes
  quiet.

Also ruled out by the same differential: **our own services**. With `mu300-atd` and `mobile-data` killed and a
single shell holding the tty, the channel still went silent (132 s instead of ~90 s).

The next step is therefore not a kernel one: find what the CP expects from the AP that Android provides and we do
not - the time-sync channel `refnotify` cannot open is the most concrete lead, followed by running more of the
vendor modem userspace in the chroot the way `modem_control` already is.

### 13f. The data call completes and still nothing arrives - fixed: the delegate has to come after the modem
**Fixed.** The downlink works: DNS resolves through the carrier's own resolvers and a TCP handshake to
1.1.1.1:443 completes, with `rx_packets` and the IPA receive interrupt climbing for the first time. What it
took was loading `sipa-dele.ko` after the modem is up instead of with the rest of the modem stack. The
measurements that led there are kept below, because most of them are about what the *wrong* answers look like.

Before and after, on the same device and SIM, one boot apart:

| | before | after |
|---|---|---|
| `sipa_eth0` rx_packets | 0, always | climbs with every request |
| irq 64 `sprd,multi-sipa-0` | 0 | 67 and rising |
| `SIPA_RM_RES_PROD_CP` | released, ref 0 | granted, ref 1 |
| `nic`: `rc` / `nrt` | 0 / 1 | 4 / 0 |
| channel 5-120 | no trace of it | `send open msg` at 50.9 s, `receive open msg` and `success` at 60.8 s |
| `sipa_dele` conversation | silent | `type=5 flag=1` -> `CONS_WWAN_DL 0->2` -> `type=6 flag=1`, cycling |

The modem answers the channel open the moment it is up - `smsg_ch_open(dst, chan, -1)` waits, and 60.8 s is
exactly when `modem_control` has the CP talking. So the old early load did not fail because the call was made
too early in itself; it failed because the CP was *reset* underneath it afterwards, which is the path where
`smsg_recv` errors out and `conn_thread` exits for good.

Two things that are not this bug, and cost time looking like it:

* **A stopped VPN leaves its policy routing behind.** `/etc/init.d/mu300-vpn stop` removes neither the
  `sbtun` rules (prefs 9000-9010, table 2022) nor sing-box itself, so every packet still goes into a tunnel
  with nothing at the other end and every test reads `Operation not permitted`. That is an EPERM from routing,
  not from the modem, and it made a working data path look dead.
* **A resolv.conf left behind by Docker.** Images built before the build fix carry the container's
  `nameserver 192.168.65.7` as a regular file rather than the symlink to `/tmp/resolv.conf`, so every name
  lookup fails while addresses work fine.

What is left is not ours: with the tunnel down, DNS and 1.1.1.1:443 are reachable over the bearer and other
destinations time out, which is the carrier restricting where this SIM may go.

### 13f-1. How it looked while it was open
Measured step by step on 5.4 with the release userspace, so none of it is a mainline or a script regression:

* `AT+CFUN?` is **0 at boot** - the radio is off until `mobile-data` turns it on. Any experiment that stubs
  `mobile-data` out is testing a device with no radio, which is why "the AT channel survives when nothing
  attaches" proved less than it looked.
* With the radio on, the bring-up is textbook: `+CEREG: 2,1` (registered), `AT+CGACT=1,1` returns `^ORIG: 1,2 OK`,
  `AT+CGACT?` reports `+CGACT:1,1`, `AT+CGCONTRDP=1` hands back an address, a netmask and both DNS servers, and
  `AT+CGDATA="M-ETHER",1` answers `^ORIG: 1,2` and then `CONNECT`.
* Configure `sipa_eth0` with exactly that address and route, and **`rx_packets` stays at 0**. Not one downlink
  packet, on either kernel, while stock Android on the same device, SIM and carrier shows `rx=104`.
* `cid 11` is the IMS context (`ims.MNC002.MCC286.GPRS`), not a second internet bearer, and no other `sipa_ethN`
  receives anything either.

**`AT+CGDATA` needs a long timeout.** It answers `^ORIG` first and `CONNECT` ten to twenty seconds later. The
eight-second budget `mobile-data` used meant the reply landed after we had given up, so the next command read
*that* instead of its own answer - which is most of what "the AT channel dies after the attach" really was.
Raised to 45 s.

What is left is the IPA receive path itself. Two differences from Android are recorded but neither is proven:
its RIL defines the context as `AT+CGDCONT=<cid>,"IP",<apn>,"",0,0,0,0,1` (IPv4 only, with the vendor's extra
parameters) where we ask for `IPV4V6`; and its `SIPA_RM_RES_CONS_WWAN_DL` is granted while ours is never
requested - though in `sipa_nic.c` that consumer belongs to PCIe-source nics, and this modem is on-chip.

**The Android reference, taken on the same device with data working** (`sipa_eth0 rx=419 tx=1440`), so that the
Linux dump has something to be compared against rather than reasoned about. Mount debugfs first - Android does
not (`mount -t debugfs debugfs /sys/kernel/debug`):

```
suspend_stage = 0x0 rc = 80 sc = 79 pf = 1          # and 0x3f / 80 / 80 / 0 a second later: it sleeps when idle
mode_state = 0x0 is_bypass = 0x1
open = 0 src_mask = 0x7070 netid = 0 fcs = 0 rm_flow_ctrl = 0 rr = 0 rw = 1 release_in_progress = 1 nrt = 0 rip = 0
DEVICE: sipa_eth0, src_id 6, netid 0, state UP      # rx_errors = 81, tx_errors = 81
SIPA_RM_RES_PROD_IPA      ref_count = 1 state = 2 (granted)
SIPA_RM_RES_PROD_CP       ref_count = 1 state = 2 (granted)
SIPA_RM_RES_CONS_WWAN_UL  ref_count = 1 state = 2 (granted)
SIPA_RM_RES_CONS_WWAN_DL  ref_count = 0 state = 0 (released)   # never granted, even with data flowing
sipa_dummy0: all 419 packets on CPU0, last_irq_trigger set, last_read_empty 0
```

**The configuration is identical to ours.** Same interface name, same `src_id 6`, same `netid 0`, same
`src_mask 0x7070`, same `is_bypass = 0x1`. So the netid/src_id mapping is not the problem, bypass mode is not the
problem, and `CONS_WWAN_DL` being released is not the problem either - Android passes downlink with it released.
What differs is only the history: `rc = 80` against our `rc = 0`, `nrt = 0` against our `nrt = 1`. Ours has never
been woken, because nothing has ever transmitted through it in the boot that was dumped. **The comparison that
matters has therefore still not been made**: the Linux dump has to be taken while packets are actually being
pushed at `sipa_eth0`, and then read field by field against the block above.

**The downlink is the modem's decision, and it asks first.** This is the part the Android log settles, and it
reframes everything above. With data flowing, `dmesg` on Android is a conversation on SIPC channel 120
(`SMSG_CH_COMM_SIPA`, dst 5 = `SIPC_ID_PSCP`), repeating every few seconds:

```
sipa_dele: smsg_recv, smsg_cnt=295, dst=5, chan=120, type=5, flag=0x1   <- the modem asks
sipa_dele: prod_id:4, on_cmd, flag = 1
sipa_dele: sipa_dele get pd success ret = 0
sipa_rm:   SIPA_RM_RES_CONS_WWAN_DL state changed 0->2                  <- the AP grants
sipa_dele: smsg_send, dst=5 chan=120 type=6 flag=1                      <- and acks
...three seconds later...
sipa_dele: smsg_recv, ... type=5, flag=0x2                              <- the modem lets it go
sipa_rm:   SIPA_RM_RES_CONS_WWAN_DL state changed 2->0
```

So `CONS_WWAN_DL` is not released on a working system, as a single sample suggested - it cycles, granted for as
long as the modem has something to deliver. And nothing arrives until the AP answers that request. **A
`sipa_dele` that is not holding up its end is therefore a complete explanation of our symptom**: the modem is
never given permission, so it never sends, so `sipa_receiver_notify_cb` is never called and `rx_packets` stays
at zero while everything else looks correct.

Checking it costs one command, because both halves of the exchange are `pr_info`:

    dmesg | grep -E 'sipa_dele|sipa_rm'

Nothing at all is the interesting answer. Two ways that happens, both visible:

* `sipa_delegator failed to open dst 5 channel 120` - `smsg_ch_open` refused.
* No message of any kind, including that one. `conn_thread` calls `smsg_ch_open(dst, chan, -1)`, and the `-1`
  waits for ever by design ("the channel open may hang, we call it in the thread context"). If the modem side
  never opens channel 120, the kthread simply sits there and says nothing.

Worth knowing while reading the probe: `dts parsing failed` and `get resource failed for remote-base!` are
**not** the failure. `sipa_dele_plat_drv_probe` logs them and carries on, and Android prints them too.

**The delegate gets exactly one attempt, and ours has been taking it too early** (not yet confirmed on the
device, but it follows from the source and from our boot order). `conn_thread`'s first act is
`smsg_ch_open(dst, chan, -1)`, and with the modem not up that ends one of two ways: it waits for ever for an
OPEN that never comes, or `smsg_recv` returns an error, `smsg_ch_open` frees the channel, and the thread logs
`sipa_delegator failed to open dst 5 channel 120` and **returns**. The reopen handling further down
(`case SMSG_TYPE_OPEN: smsg_open_ack(...)`) only ever runs *after* that first open succeeds, so a modem restart
is survivable and a modem that was never there is not. There is no second chance either: `sipa_dele` is
`[permanent]` in `/proc/modules`, so it cannot be removed and inserted again.

Our order made that likely. The initramfs loaded `sipa-dele.ko` with the rest of the modem stack at about
twenty seconds, while `modem_control` does not have the CP talking until about sixty - measured on this device,
`sprd-sbuf: channel 5-*` and `sbuf ready for pmic wdt init` both land at 60.8 s. Android loads it the other way
round. `sipa-dele-start` now waits for one of those two lines before inserting the module, and
`boot/module-order.txt` and `upstream/module-order.txt` no longer carry it. Nothing regresses if the theory is
wrong: `sipa_core` creates every consumer resource itself, and the delegator only adds `PROD_CP` and the
`CONS_WWAN_UL -> PROD_CP` edge, so `sipa_eth0` still opens exactly as before.

Note that this needs a **rebuilt boot image** to take effect - an image that still loads the delegate early
leaves nothing for `sipa-dele-start` to do, by design.

**Do not test this with ping.** On this network ICMP does not come back even over a link that works: on stock
Android, with data flowing, `ping -I sipa_eth0 8.8.8.8` reports 100 % loss, and that form binds to the device,
so it is the cellular path rather than a VPN swallowing the echo. A TCP connect on the same interface completes
and `rx_packets` climbs. The signal to read is that counter, not whether a connect succeeded - the connect may
be carried by a VPN, and on Android it was (`ip route get 1.1.1.1` goes to `tun0`), but the VPN's own packets
still leave and arrive over `sipa_eth0`, which is the only WAN this device has. `mu300-ipa-dump` does it this
way; several earlier "nothing arrives" measurements here were ping-based and proved less than they looked.

Two smaller differences from the same reference, both cheap to copy and neither yet tested:

* Android keeps **IPv6 switched off on that interface** (`/proc/sys/net/ipv6/conf/sipa_eth0/disable_ipv6` is 1);
  ours carries a link-local address. This fits its RIL defining the context as `"IP"` rather than our `"IPV4V6"`.
* Its `rx_errors` and `tx_errors` are equal and non-zero (81 each) on a link that works, so those counters are
  not by themselves a sign of trouble.

**Read the IPA state before theorising - `/sys/kernel/debug/sipa/` answers most of it**, and two of its fields
are easy to misread:

* `nic`: `suspend_stage`, `rc` (resumes), `sc` (suspends), `is_bypass`, then one line per allocated nic. A fresh
  boot that has sent nothing shows `suspend_stage = 0x3f rc = 0` and that is **correct, not a fault**: the driver
  sets `suspend_stage = SIPA_SUSPEND_MASK` in probe (`sipa_core.c`) and the hardware is woken lazily, by the
  first transmit, through `sipa_nic_rm_res_request()`. Likewise `open = 0` on a nic line means `NIC_OPEN`, since
  that enum starts at 0 (`sipa_priv.h`) - an open nic, not a closed one. Any conclusion drawn from these two has
  to come from a dump taken *while traffic is being pushed at `sipa_eth0`*.
* `rm_res` prints the whole producer/consumer graph with its states, `fifo_cfg` the seventeen common FIFOs,
  `flow_ctrl` the per-FIFO enter/exit counts, and `sipa_eth/sipa_eth0/stats` the driver's own packet counters -
  which are the ones to trust, since a route pointing at the interface is not the same as packets reaching it.

### 13g. The same dead downlink, a different cause: the PDP context, not the IPA
The downlink stopped again, and every counter read exactly like 13f's "before" column: `rx_packets` 0 since
boot, `SIPA_RM_RES_PROD_CP` released with ref 0, `suspend_stage = 0x3f`, `nic`'s `nrt = 1`. That invites the
13f diagnosis a second time. It was wrong. `AT+CGACT?` answered:

    +CGACT:1,0
    +CGACT:11,1

The internet context was gone while the IMS context stayed up, and `sipa_eth0` still carried the address from
the previous call - so `ip addr` and every check built on it kept passing. `mobile-data up` brought cid 1 back,
the interface took a new address, and `rx_packets` moved on the first DNS query. Nothing about the IPA, the
delegate or the kernel was involved.

**An idle link reads as a broken one.** SIPA runtime-suspends a few seconds after the last packet. Suspended,
`suspend_stage` is `0x3f` (`SIPA_SUSPEND_MASK`, the value `sipa_probe` starts from), every resource is
Released and `alloc_skb_cnt` is 0, because the receive buffers are posted on resume and handed back on
suspend. That is the normal idle state, not a fault: `docs/reference/android-ipa-state.txt` section 15 shows
Android cycling through it every few seconds. In `sipa/nic`, `rc` and `sc` count resumes and suspends - awake
is `rc == sc + 1`, and `rc == sc` only means nothing has been sent lately. **None of these counters mean
anything unless traffic is actually leaving while you read them.** Drive the link first, then look.

Two things make "traffic is leaving" much harder to establish than it sounds, and both produced false
positives here before the real cause turned up:

* **sing-box's tun answers ICMP itself.** Its `ip rule` set sends locally generated packets into table 2022
  as well (pref 9001 `lookup 2022 suppress_prefixlength 0`, and the tunnel routes are `0.0.0.0/1` and
  `128.0.0.0/2`, which a prefix-length-0 suppression does not catch), so binding the source with
  `ping -I <cellular address>` does not escape it either. Every ping then succeeds in well under a
  millisecond while `sipa_eth0`'s `tx_packets` never moves. A sub-millisecond reply from a public address is
  the tell. Stop sing-box before believing any ping, and check `tx_packets` alongside it.
* **The kill-switch turns the next attempt into a different lie.** With sing-box stopped but the firewall up,
  the same ping returns `sendto: Operation not permitted` - an EPERM from `table inet mu300_vpn`, which reads
  like the modem refusing traffic. Both have to be down, or the test has to be a hole punched in
  `accept_to_wan` and taken straight back out.

The carrier answers DNS but drops ICMP to 8.8.8.8, so a failed ping is not evidence either way on this SIM.
Resolve a name against the address `AT+CGCONTRDP` hands back and watch `rx_packets`; that is the cheap test
that does not lie.

**A cosmetic write could take the data call down with it.** `mobile-data`'s `up()` ends by putting the blue
LED on. The PMIC rejected that write once (`echo: write error: Invalid argument`), and under `set -euo
pipefail` the `&&` list failing ended the function one line before it reported success - after the context was
already up. So the call was live and the caller saw a failure. The LED writes go through a `led()` helper now
that cannot fail. Worth remembering for any other cosmetic side effect in a path that matters.

Still open: `mobile-data watch` was running and its check does look at `AT+CGACT?`, so it should have caught
the dropped context and reconnected. It did not, and this round did not establish why.

The cosmetic step came back as the lamp's status read (the 1.3.4 pre-release review; reproduced with the dial path's
own functions, not seen on a device): once the context is up, `up()` asked `AT+CEREG?` for the 4G/5G colour with a
bare assignment on every board but the U30 Air (F50, V50 and the UMS9632 boards), so a read that failed, timed out or
had no `+CEREG:` line ended it with status 1 before the lines netifd reads, and netifd tore the live bearer down and
dialled again. It goes through `led_up` now, as the watch's rounds do, which leaves the lamp as it is without an
answer (the same query and lamps, on the same channel at the same point, with 4 s to answer instead of 5). `down()`
turned the lamp to `offline` the same bare way, so a failed `led-status` ended the teardown before the routes, the
address and `AT+CGACT=0`; it cannot any more. `tests/test_pdp_ipv6.py` checks both.

### 13h. Ubuntu never started the delegate at all
The fix in 13f moved `sipa-dele.ko` out of the module list into `extra-modules`, which starts `sipa-dele-start` when
it finds `$M/sipa-dele.ko` with `M=/lib/modules/$(uname -r)`. OpenWrt keeps its modules flat in that directory; the
Ubuntu image keeps them under `extra/`. The test was false on Ubuntu, nothing was started and nothing was logged
(not even the log file the redirection would have created), and every Ubuntu image since then came up with an
address on `sipa_eth0`, a finished `mobile-data` and no downlink. What made it look like working on the test unit
was a VPN still pointed at an HTTP proxy on the computer at the other end of the USB cable: `wget` succeeded with
`sipa_eth0` at rx 0 **and tx 0**. Both scripts now look in both places. Measured on Ubuntu afterwards: the delegate
loads at boot, `rx_packets` climbs, and the Xray tunnel reaches its server over the bearer.

### 13e. The mailbox stops sending after one slow delivery (mainline)
On the mainline kernel the modem went quiet about ninety seconds into every boot - `+CSQ: 44,26` at 67 s, nothing
at 89 s - and stayed quiet until a reboot. It was neither the modem nor the channel: writing an AT command left
the mailbox registers untouched (`/dev/mbox`: INBOX `msg_low` identical before and after), so **the AP was not
sending anything at all**. `mbox-deliver-th` was asleep in `sprd_mbox_deliver_thread`, and the inbox interrupt had
fired **zero** times since boot.

`sprd_mbox_send_data()` queues a message in a software fifo when `phy_ops->send()` fails, and only the inbox
interrupt - raised when a delivery completes or a channel blocks - wakes the thread that drains it. But
`check_mbox_chan_state()` also fails with `-ETIMEDOUT` when the remote core is merely slow to take the previous
message, and that raises no interrupt at all. One such timeout leaves the fifo non-empty for ever, and from then
on every message takes the "fifo is not empty, queue it" path: the AP never speaks to the modem again.

The fix is in the driver, not in the timeout: queueing now wakes the deliver thread itself, and the thread retries
what is still queued (1 ms apart) instead of waiting for an interrupt that may never come.

### 13c. Reading this tty needs `read -t`, and only bash or busybox ash have it
Two ways of timing out a read do **not** work here, and both fail silently:

* **dash has no `read -t`.** It is `/bin/sh` on Ubuntu and Debian, so a `#!/bin/sh` script using `read -t` fails on
  every read with "Illegal option", spins through its timeout and returns an empty reply. The symptom is a daemon
  that answers nothing while burning exactly one timeout of CPU per command (measured: 17.9 s for three 6 s
  commands).
* **The termios timer is ignored.** `stty min 0 time 5` changes nothing: the driver blocks in `sbuf_read` until the
  modem says something, possibly for ever. Visible as `wchan = sbuf_read` with zero CPU time.

`read -t` in bash and in busybox ash uses `poll()`, which this driver does implement, so both work. `mu300-atd` and
`mu300-at` re-exec themselves under bash (or busybox ash) when the shell running them has no `-t`.

Apply `stty` to the already-open descriptor (`stty raw -echo <&3`), never `stty -F /dev/stty_nr1`: the `-F` form is
an extra open and close of the device, which takes the channel away from whoever owns it (13b).

### 13d. Memory shared with the modem must not be mapped write-back (mainline)
The modem and the AP share regions that are reserved **inside** System RAM (no `no-map` in the device tree), and
the modem does not snoop the AP's caches. The vendor 5.4 driver maps them with
`vm_map_ram(pages, count, -1, pgprot_noncached(PAGE_KERNEL))`. Newer kernels removed the `prot` argument from
`vm_map_ram()`, and a port that reaches for `memremap(..., MEMREMAP_WC | MEMREMAP_WB)` instead gets **write-back**,
because write-combine is never available for a linear-mapped region.

The modem then starts, asks for its NV data and never finishes: the NV server reads one good packet and logs
`fail SIZE` on the next, writes three chunks, stalls, and `modem_control` gives up with `wait modem alive timeout`
(`g_modem_state = 8`). `ioremap_wc()` cannot fix it either - the kernel refuses ioremap for System RAM addresses
(`WARNING at arch/arm64/mm/ioremap.c:27`) and the code silently falls back to the cached mapping.

`vmap(pages, count, VM_MAP, prot)` still takes a pgprot, so building the page array and mapping non-cached, the way
the vendor driver did, brings the modem up: `fail SIZE` goes to 0 and "Modem Alive" arrives.

## Wi-Fi (SC2355 / Marlin3)

### 14. Bring-up
* Modules: `pcie-sprd-misc`, `pcie-sprd`, `wcn_bsp`, `sprd_wlan_combo`.
* Firmware and board config come from Android's `/odm/firmware`: `wcnmodem.bin`, `gnssmodem.bin`,
  `wifi_board_config.ini`, `wifi_board_config_ab.ini`. Place them in `/usr/lib/firmware`.
* The realme `wlan_combo` driver falls back to `wifi_board_config_hulk.ini` for unknown projects; the firmware then
  asserts with `CMD_DOWNLOAD_INI / LOAD_INI_DATA_FAILED` and the chip stays in "card dump" state, so `wlan0` cannot
  be brought up (`RTNETLINK answers: No such device`). `kernel/patches/wlan_combo-default-board-config.patch` fixes it.
* `rmmod wcn_bsp` crashes the kernel; reboot instead of reloading the Wi-Fi stack.
* The driver logs `API version not match` for a few command IDs (the realme driver is slightly older than the ZTE
  firmware) and a `WARNING` in `sc2355_free_cmd_buf` (spin_unlock_bh in IRQ context).
* Verified after the fix: the driver parses `wifi_board_config.ini`, `wlan0` comes up, `iw dev wlan0 scan` lists
  nearby networks and `hostapd` (nl80211, WPA2) reaches `AP-ENABLED`. The MAC address is randomized on each load.
* A crash right after installing a module can leave a 0-byte `.ko` on ext4; run `sync` after installing files.

## Mobile data without Android RIL

### 14b. Wi-Fi station mode: decided at boot, and one way only
The SC2355 can be an access point or a client of somebody else's network, but the switch only goes one way:

* The driver creates `wlan0` in **station** mode. hostapd turns it into an access point, and after that nothing
  turns it back. `iw dev wlan0 set type managed` is refused with `Invalid argument` even with the interface down
  and out of the bridge, although `iw phy phy0 info` lists `managed` among the supported modes.
* Deleting and recreating the interface **breaks the radio until the next reboot**: the driver powers the WCN
  chip down and up through an SDIO path (`WCN BASEstart_marlin SDIO card dump`), which is not how Marlin3 is
  attached on this board, and the result is `sprd-wlan: failed to power on WCN!` on every later open. A second
  interface does not help either - with the first one still present the firmware answers scans with
  `sc2355_scan_timeout`.

So the mode belongs to the boot: `mu300-wifi-client.service` runs before `mu300-hotspot.service`, joins the saved
network while `wlan0` is still a station, and holds `/run/mu300-wifi-client.active`, which the hotspot unit refuses
to start on (`ConditionPathExists=!`). Going back to the hotspot needs no reboot, because that is the direction
hostapd can do by itself.

On OpenWrt the same job is `/etc/init.d/mu300-wifi-client` (S15, before netifd at S20 and before the firewall's own
start at S19). There the Wi-Fi uplink is shared with the USB clients **for the internet only**, the policy of
dikeckaan/mu300-linux's `wifi-client`, done its way:

* `wlan0` joins fw4's **wan zone** while the client holds the radio (its `device` list in `/etc/config/firewall`, as
  the original does). So the LAN reaches the Wi-Fi exactly as far as it reaches mobile data: through the user's
  lan->wan forwarding, under the user's own rules (a forwarding switched off as a kill switch, a blocked host), NATed,
  with fw4's "ct state invalid drop" before the NAT and the zone's MSS clamping (`mtu_fix`). A guest zone that
  forwards to wan gets the internet through it the same way. The entry is made at the join and recorded
  (`/etc/mu300/wifi-client-wan-zone`, written and synced before the entry is committed, and removed only with the
  entry: an entry without its record would be taken for the user's; one the user made stays theirs), and taken out
  again once the radio has left, in the same fw4 reload as the rules: a hotspot in a network of its own, where `wlan0` is the device fw4 sees rather
  than a port of `br-lan`, would otherwise belong to the wan zone for good (found in the second review: its clients
  got no SSH, no DNS and no internet after one join). The U30 Pro images have their own `wifi-client`; their relay
  (netifd's STA on the network it names, `wwan` as the relay page makes it, in the wan zone by network) is shared the
  same way, IPv6 included, by the same code: [WIFI-RELAY](../platforms/ums9632/docs/WIFI-RELAY.zh-CN.md).
* On top, **denies of its own**, fw4 rules handed over as procd service data (`ubus call service list
  '{"name":"wifi-client"}'`), which exist only while the client holds the radio: forwarded IPv4 out of `wlan0` to
  private, link-local, CGNAT, multicast and other special-purpose ranges, to the joined network's own subnet and to
  its router is rejected, from every zone, and so is forwarded IPv6 to ULA, link-local, multicast, documentation,
  NAT64 and other special-purpose ranges and to what the network advertises (all forwarded IPv6 while the LAN's IPv6
  does not go through it, below); from that network nothing new is forwarded (dropped) and the device's services are
  closed to it (rejected) - ping included, so it does not answer ping there (the original let rate-limited ping and ND
  in). Let in is only what `wlan0` needs for its IPv6 there: router and neighbour discovery (ICMPv6 133 to 137) and MLD
  from link-local addresses (130 to 132, 143: fw4's own Allow-MLD is in the wan zone's chain, after these rules, and
  MLD is not tracked, so the rules rejected the network's queries - measured in the container: no report to a query
  before, reports after; a snooping access point would stop forwarding multicast neighbour solicitations to a device
  that never answers). DHCP is not affected: a renewal's answer is a reply, and udhcpc rebinds on a raw socket. Over
  IPv6, "what the network advertises" is all that can be told apart from the internet: the prefixes of `wlan0`'s
  addresses (an RA prefix without the on-link flag gives an address but no route) and every route the network gives
  `wlan0` but the default - its on-link prefixes, and the routes of Route Information Options where the kernel takes
  them (`accept_ra_rt_info_min_plen` 16 and `max_plen` 64 while joined: an RIO names the network's own sites, which can
  be large - a home's /56, a campus's /48, an organisation's /32 or wider - and is denied; one wider than a /16 -
  `::/0`, `2000::/3`, a registry's /12 - is the internet's, not taken, and no route that wide is denied, as it would
  deny the internet; the U30 Pro's odhcp6c installs every RIO's route, denied by the same rule; MU300's 6.18.67 was
  built without `CONFIG_IPV6_ROUTER_PREF` and `CONFIG_IPV6_ROUTE_INFO` and took none: the next MU300 kernel build has
  both, as the stock kernel and the U30 Pro's do). Other subnets of the same site that it does not advertise
  (a home's IoT or guest /64 of its /56) are public addresses like the internet's: they are not denied (no guessed /56
  or /48, which could block unrelated hosts),
  and the site's router sees the traffic NATed to `wlan0`'s address. For IPv4 the private ranges cover the equivalent.
  fw4 puts service rules ahead of the
  zones and the configured rules, and but for discovery these only deny: no zone policy or user rule opens `wlan0` to
  that network, and they let nothing through that the configuration denies. The IPv4 special-purpose list is the
  original's; the documentation ranges (TEST-NET-1 to -3) are not in it, as nothing on the internet uses them, and a
  network that uses one for its own LAN has it denied as its subnet. The well-known NAT64 prefix is denied: through
  the network's own NAT64 it would reach that network's private IPv4 hosts.
* A network on the LAN's own subnet (another of these devices' hotspots, say) is not joined at all.

The first version (769dc808b) accepted the LAN's traffic to `wlan0` in a service rule of its own, with its own NAT and
`wlan0` in no zone. fw4 parses service rules before the user's rules and forwardings, so that ACCEPT came first: a
lan->wan forwarding switched off or a blocked host still reached the internet over the Wi-Fi, a tunnel's kill switch
built that way leaked in the clear, packets conntrack calls invalid (SYN+FIN, a FIN after the flow expired) left
`wlan0` with the LAN client's own address (fw4's "Prevent NAT leakage" drop is in the wan zone's chain, and service
rules cannot match conntrack state), and a guest zone got nothing. Found in review, measured in the container; the
wan-zone design above fixes all of it (the same probes, `tests/test_wifi_client_sharing.py`).

Order: the zone entry and the rules are loaded before the supplicant starts (`wifi-client` starts the firewall itself
at the boot join), the subnet is in them before the address is on `wlan0`, and they go only once the radio has left -
until it has, `disconnect`, `forget` and another join refuse and give nothing else the radio (the hotspot included),
and so does the boot service's undoing of what a crash or a reboot left (the fourth review: a boot join that failed with
its supplicant still on the network kept the rules, and the boot then took them away and switched the hotspot on over
the station).
What fw4 loaded is checked each time (the six rules, the subnet in the set, `wlan0` in the wan zone's chains), and no
join (or no address) without it. The rules are fw4's as long as fw4 is loaded: `/etc/init.d/firewall stop` takes them
with all of fw4's table, mobile data's protection included, and `firewall restart` for a moment (the original's own
nft tables survive both). Accepted as the user's own action; `wifi-client status` then says "not shared", and only a
join starts the firewall again - a changed lease or the link coming back does not (no address then, and the log says
why).

Everything started under the lock that may leave something running gets its descriptor closed and its output away
from the caller: the daemons, fw4 (inside `mu300-uplink-share`, with `>/dev/null`), the dnsmasq restart and `wifi up`.
fw4 runs extensions' includes, and OpenClash's leaves `check_core_status &` behind; with the lock inherited, that job
held it after `wifi-client` had gone, and the next command and the link events (the address of a dead link kept)
waited for it; with the caller's output inherited (fw4's run_includes closes only fd 1000), a piped
`wifi-client connect | sed` or an ssh session waited for it too. A changed lease waits for the lock rather than
being dropped: the third review found that the IPv6 watcher's runs held it while a reconnect's `bound` arrived, and
`flock -n` then threw the lease away until udhcpc's next renewal, hours later; the holders are short now (the IPv6
daemon takes the lock without waiting and tries again), and the handler checks after the lock that the client is
still up and the calling udhcpc is this session's (its pid file). Leaving ends udhcpc with SIGKILL (it has nothing to
release, there is no `-R`): busybox's udhcpc acts on SIGTERM only once its script has returned, and deletes its pid file
then, so with its lease handler waiting for the lock a rejoin held, the old udhcpc lived through that join and its end
deleted the new udhcpc's pid file - the new session's leases were ignored, its link events reached no udhcpc and
`disconnect` left it running (the fourth review; measured with busybox 1.37's udhcpc). Only the process of the pid file
that still is that udhcpc (`/proc/PID/cmdline`) is killed; the packet test checks that each join leaves one udhcpc and
`disconnect` none, its stand-in started with udhcpc's own arguments (the fifth review: one started as `udhcpc PIDFILE
SCRIPT`, which that check does not recognise, outlived every leaving unnoticed). `wpa_cli -a` does the same in another
case: told to go by SIGTERM it first takes leave of the supplicant (`DETACH`), waits up to 10 s for a busy one to answer,
and then deletes its pid file, which is the next join's by that time - from there on `event()` ignored every lost and
regained link. Reported by kzaoaai in dikeckaan/mu300-linux#608 and measured with the image's own `wpa_cli` on 2026-12-31
(while its script waits for the lock it does end at once, as read from the code before). It goes with SIGKILL too now,
and by the same check of `/proc/PID/cmdline`.

A network that came back could stay unjoined for good (same report): after three scans without it wpa_supplicant leaves the
search to the driver's scheduled scan. Measured on a U30 Air (6.18.71, 2026-12-31) with a network in range that could not
be used: the SC2355's firmware reports it once, `sprd_report_sched_scan_done()` passes that on and drops the request
without `cfg80211_sched_scan_stopped()`, and wpa_supplicant, which takes the scan for still running, stays in SCANNING
with not one scan in the 74 s that followed. `disable_scan_offload=1` in the configuration keeps it scanning by itself,
every 5 s during the join and every 20 s after it (`wpa_cli scan_interval`): five scans in the same time.

With the hotspot switched off, a start deleted `wlan0`: netifd's radio is "failed" then (it tried before the driver made
phy0), and `mu300-hw` answered with `wifi down`, as it once did in scan mode. `wifi-client` found no interface and did not
even save the network. `owns-radio` now also says yes when nothing is configured on the radio (measured on a U30 Air: the
interface stays, the chip is powered off while nobody uses it, a scan lists the networks). A chip reset is the station's
own to undo for the same reason: `wcn-reopen` asks `wifi-client reopen` before it takes a radio down and up.

The Wi-Fi wins over mobile data (metric 50 against 100, below; IPv6 below), and the device falls back to mobile data
when the Wi-Fi's route goes: at `disconnect`; when the link is lost, from the supplicant's events (`wpa_cli -a`: the
address and its routes go at once, udhcpc gives the lease up, and asks again when the link is back); and when the
lease runs out - udhcpc stays to renew it (it used to run with `-q`, keeping the address past its lease), and a new
address is applied as a join's (old address off, new subnet in the rules, then the address). One `wifi-client` at a
time (`flock` on `/run/mu300-wifi-client.lock`, as the original): the boot's join, the toolkit's commands and the link
events no longer change the radio and the rules under each other. And the hotspot is given back only if it was on when
the client took the radio: on OpenWrt it used to count as on whatever its setting (`wpad`'s processes always run, and
the check ended in `is_openwrt ||`), so every `disconnect` and failed join switched on a hotspot the user had switched
off. Whether it was on is kept in `/etc/mu300/wifi-client-had-ap`, since the saved `disabled=1` that keeps netifd off
the radio makes the hotspot look off at the boot join after a reboot. The releases up to 1.3.3 kept that flag in `/run`,
and no migration gives back a hotspot one of them switched off, since nothing tells that from the user's own switch-off
(the fourth review asked for one; measured in the 1.3.3 image, its radio stubbed): their `wifi-client` changed the
setting only while the radio was a station with the hotspot enabled but not up - with the hotspot up it saved the
network and asked for a reboot, and it never joined (no `wpa_cli`, no `wpa_passphrase`, no boot link) - and what it
left, `disabled '1'` on the hotspot's section, is byte for byte what the dashboard's switch-off leaves. A network they
saved comes with the hotspot on, and the first boot join records that. What stays: a join of theirs that died at the
missing `wpa_passphrase` (a WPA network, the radio a station with the hotspot enabled but not up) left `disabled '1'`
with the flag only in `/run`, so after the update's reboot that hotspot stays off until it is switched on (the
dashboard). 1.3.3 itself kept it off across reboots too, but its next `disconnect` or `forget` switched it on, since
those switched the hotspot on whatever had switched it off - the dashboard's switch-off included (measured in its image,
the fifth review). Now they give it back only by the flag. And no migration could reach just those users: that join
died before it saved the network, so they have no saved network either (measured in the 1.3.3 image: no
`/etc/mu300/wifi-client.conf`), and the only state they share with others is `disabled '1'`, which every dashboard
switch-off leaves. A migration keyed on that would switch on every hotspot users had switched off, at the first boot
after the update (`leftovers`), and it would stay on until they switched it off again. A default route of another uplink
at the Wi-Fi's metric (a `wan` set to 50) is refused rather than replaced; mobile data's resolvers keep host routes
through the bearer for the device's own queries, in a table that only the device's own traffic looks in (forwarded LAN
traffic to those addresses follows the default route) ([CELLULAR-ROUTE-METRIC](CELLULAR-ROUTE-METRIC.zh-CN.md), also
for what does not work while joined). The device's own lookups for a public address look in that table too, so a carrier
resolver at the probed address answers them through the bearer. `mu300.uplink-share`'s IPv4 probe (1.0.0.1) already
took the default route of the table the lookup matched in, or the main table's, when the entry it matched was not a
default route; `ndp-learn`'s IPv6 probe (2606:4700:4700::1111), which decides whether a relayed LAN gets the bearer's
address on `br-lan`, did not: with a resolver at that address it read "dev sipa_eth0 table 530" and published or kept
the bearer's address while a joined Wi-Fi held the IPv6 default route (the 1.3.4 pre-release review, NET-1; reproduced
in a network namespace, not seen on a device). It decides as `uplink-share` does now (`ip -6 route get ... fibmatch`,
ip-full's; a default route only for some sources, netifd's source routing, does not count, as for the lookup, which
has no source), and takes the address from the lookup's own `src` as before (a forwarded lookup, `iif br-lan`, prints
none). `tests/test_ipv6_deprecate.py` checks it against ip-full's answers and in a network namespace with
`mu300cell`'s rules and table 530.

Scan mode (`wifi-client scan-mode on`, the toolkit's "Reboot with the hotspot off") did nothing on OpenWrt: only
Ubuntu's hotspot unit read its file, so netifd brought the hotspot up at the next boot all the same while `status` said
it would stay off, and `scan-mode off` switched the hotspot on whatever had switched it off, without the lock and over a
joined station too (in every release since 1.0.0; the fifth review). Now the boot service keeps it off as a join does:
with nothing joined, `leftovers` commits the hotspot's setting off before netifd starts (S15, netifd S20) and records it
as owed. Nothing starts the hotspot on OpenWrt while scan mode is armed, so a join that fails leaves the radio a station
to try again. `scan-mode off` takes the lock, refuses while a network has the radio, and gives back only an owed
hotspot. Scan mode lasts, at every boot, until `scan-mode off`, a join, `disconnect` or `forget` ends it, as on Ubuntu.
The sixth review found two ways that went wrong, both fixed. The file the releases up to 1.3.3 wrote was empty, and it
stayed with everyone who had tried scan mode on OpenWrt (no join could end it there, #594, and `mu300-update` carries
`/etc/mu300` over): taken for scan mode, it switched their hotspot off at the first boot after the update, and at every
boot after it. `scan-mode on` now writes a line of its own, and on OpenWrt only that counts: the boot service removes an
older file (said in the log) and leaves the hotspot as it is (measured by updating the 1.3.3 image). And the record of
an owed hotspot went stale when the user switched the hotspot on and off again in the dashboard or with the Wi-Fi key
during scan mode or a join, so leaving switched it on over that switch-off: `hotspot.uc`'s `set()`, which both go
through, now removes the record once the user's switch of that hotspot is saved. So a hotspot the user switched off
there stays off, through scan mode and after it. The seventh review found the same switch on and off in LuCI's own
wireless page still undone, and the reason given for leaving it, that nothing tells that switch from wifi-client's own,
wrong: rpcd's commit and apply send procd's `config.change` for the package, which is how netifd applies LuCI's
wireless edits. `mu300-post` now has a trigger for it (the procd service `mu300-wifi-client` cannot carry one: it is
the IPv6 daemon's while joined, set and deleted with it), which runs `wifi-client settle` under wifi-client's lock:
once the hotspot's saved setting is on, the record goes. A switch-off alone still cannot be told from wifi-client's own
(the same `disabled=1`; its `uci commit` sends no event, and a later `reload_config`'s finds the setting off), so after
a switch-on the switch-off is the user's, and a hotspot that is only held stays owed. procd runs its triggers' commands
one at a time, netifd's reload among them, so a lock a join holds is waited for in the background; `wifi-client scan`
now holds the hotspot under the lock too. `uci` by hand with `reload_config` sends the event as well; with `wifi` alone
it sends none, and such a hotspot is still given back when the network or scan mode is left. The eighth review found
the tests of LuCI's switch not sending what LuCI sends: the image's `wireless.js` (`network_updown`) has Enable delete
the `disabled` option of the network and of its radio, Disable set both to 1 (no other network on `radio0`), and it
applies at once, unchecked (rpcd's apply without rollback); a settle that took only `disabled=0` for on passed every
test. The tests now send that, the netifd stand-in follows the radio's setting too, and the option deleted is a case of
its own. It also found that a switch-on applied with rollback and never confirmed, which rpcd then rolls back, left the
hotspot off and no longer owed (87809f2dd still gave it back), and that the reason given, a switch-on LuCI never
confirms, was wrong: LuCI's wireless page cannot send one (the Enable/Disable in its list and the one in a network's
Edit dialog, `_toggle`, both go through `network_updown`, which applies unchecked; the eighth review said the dialog
had no such switch, and the ninth corrected that), so it takes an rpcd client of another kind (`ubus call uci apply`
with `rollback`). Now, while rpcd's snapshot of the wireless
configuration is there (`/var/run/rpcd/snapshot-files/wireless`, until the apply is confirmed or rolled back), a
switch-on only sets the record aside, with the file's inode and rpcd's copy. rpcd's rollback writes that copy back into
the same file and sends the event: the hotspot is owed again, and given back at once if nothing holds it any more (a
leave in between found nothing owed): no join, no scan mode, and the radio on no network (a leave whose supplicant
would not go leaves it on one). A confirm sends no event; the next one finds another file (every commit renames
a new one in) or other contents, and the switch-on stands, as it does after any other writer's commit in between
(measured with the image's rpcd: the rollback rewrites the file in place, a commit replaces it). After a confirm,
only a file at that inode back to rpcd's copy byte for byte (the same one edited in place, or a later one given the
same inode number) would pass for a rollback. The ninth review asked whether another package's `config.change` within
procd's one-second trigger delay (rpcd's apply and `reload_config` send one per package) could take the place of the
wireless one, so that settle never ran: it cannot. The image's procd (2026.03.13~58eb263d, `service/trigger.c`)
matches each event against every trigger's rule as it comes and delays only the command, keyed by the command itself:
a later event extends that wait or queues one more run, and never replaces an earlier event's data. Measured with the
image's ubusd, procd and rpcd: wireless then dhcp at once, dhcp then wireless, four packages in a row, one rpcd apply
of three packages, and `reload_config` after a commit of two each ran `wifi-client settle` and `mu300-nfc sync` (the
other wireless trigger in `mu300-post`) once. netifd's own reload trigger is OpenWrt's and goes through the same code.
On Ubuntu `scan-mode off` is now refused too while a network has the
radio (it used to remove the file, and the hotspot unit's condition on the client's `ACTIVE` file kept the hotspot
down); leaving the network ends scan mode. Checked in the OpenWrt image with its own uci, rc.common and the toolkit,
and LuCI's switch and an rpcd client's rollback with the image's ubusd, procd and rpcd; not on hardware: whether the
SC2355's `wlan0` stays a station that can scan and join when netifd sets up `radio0` with no interface enabled (the
state a dashboard switch-off also leaves at boot), or with `radio0` itself disabled (LuCI's Disable).

**IPv6** (the user's decision of 2026-12-17: the goal is to save mobile data; as the third review settled it). The
rules, the IPv6 and the LAN's pause are one ucode module for MU300 and the U30 Pro's relay, `mu300.uplink-share`
(`openwrt/overlay/usr/share/ucode/mu300/uplink-share.uc`; `wifi-client` calls it through `mu300-uplink-share` at the
steps of the join), with a daemon that runs as a procd instance of `mu300-wifi-client` while joined: it follows
`wlan0`'s addresses and routes, and every IPv4 default route, from rtnetlink's events (a burst coalesced into one
decision; what no event tells it compares itself, below), with uloop timers as deadlines. It replaced the first version's `ip -6 monitor | while read`
shell watcher, which ran a full locked `wifi-client` per line (6 for one RA, 2 for each refresh) and whose
`sleep`-and-deadline could end a later link's time for IPv6 early.

* **IPv6 follows IPv4.** While the Wi-Fi holds the IPv4 default route (the default route a lookup for a public address
  reaches: the kernel's choice with the user's metrics; nothing is sent; a carrier's resolver route that has the probed
  address does not count), a network that offers IPv6 gives `wlan0` an address and a default
  route from its RA (`accept_ra` 2, as the device forwards; the route at the Wi-Fi's metric through
  `ra_defrtr_metric`, ahead of the bearer's RA route at 1024 and `mu300cell-v6.sh`'s 4096 - `METRIC` kept between 1,
  the kernel's least, and 1023; the join sets it behind mobile data's, 8192, until the daemon has decided), and the USB
  clients' IPv6
  goes through it, NATed by the wan zone's `masq6` (which `90-mu300` sets), with what the network advertises denied
  (above); until it does, no forwarded IPv6 goes out on `wlan0`, and a prefix the network adds later is reachable from
  the LAN only until its event has put it in the set. When the user prefers mobile data (a wan metric below the
  Wi-Fi's, or a restored backup whose wan has none, metric 0), mobile data carries IPv4 and the LAN's IPv6 stays on it,
  not paused; `wlan0`'s RA default route goes behind the bearer's (`ra_defrtr_metric` 8192; a route at the other
  metric is replaced at a solicited RA). The first version paused the LAN's IPv6 whenever `wlan0` had any IPv4.
* **Paused.** A network that shows no IPv6 within 10 s of its IPv4 or of the link, or loses it, has the LAN's IPv6
  paused while the Wi-Fi holds the IPv4 default: `dhcp.lan.ra=server` and `ra_lifetime=0` are staged in uci's change
  files in `/tmp` (never committed; odhcpd reads staged changes, a reboot forgets them) and odhcpd reloaded, so it
  answers the LAN with router lifetime 0 and the clients drop the IPv6 default route at once (measured: within a
  second) and use IPv4 through the Wi-Fi rather than IPv6 through the SIM. A LAN on `hybrid` is staged as a server too:
  odhcpd resolves hybrid to relay under a relaying master (`dhcp.wan`), and relay passes the carrier's router lifetime
  on, ignoring `ra_lifetime` (the first version only staged the lifetime there, so its pause did nothing). Resumed -
  odhcpd's relay solicits the carrier's RA at once (measured: within a second) - when the Wi-Fi leaves, loses its link
  or its IPv4, gains IPv6, or mobile data takes the IPv4 default. What `dhcp.lan` had and what the pause staged are in
  `/etc/mu300/lan6-pause` (one JSON line, written to a new file and renamed, synced); with the two settings the pause
  stages its mark, `dhcp.lan.mu300_lan6_pause`. At the resume each staged key is reverted (uci's own per-option revert:
  the ucode uci module's `revert()` drops every pending change of the package). Only a commit of uci's change files
  (`uci commit`, or a cursor with a save directory of its own) takes the mark into `/etc/config`, and the pause with
  it: then the pause's `ra_lifetime=0`, wherever it is still committed, gives way to `dhcp.lan`'s own, its `ra` only
  while the committed pair is still exactly what the pause staged, and the mark goes. Any other committed value stays:
  a `uci set` of `ra` alone during the pause (`relay`, `hybrid`, `disabled`) committed with `uci commit`, or an
  unrelated `uci commit dhcp` followed by LuCI's `ra`, keeps the user's `ra` and loses the pause's lifetime, which in
  the flash would take effect whenever odhcpd serves the LAN (`hybrid` without a relaying master, a later switch to
  server: router lifetime 0, no IPv6 default route for the clients). The first version of the mark restored nothing
  unless the whole pair was the staged one and left that lifetime there (found in the fourth review's check). LuCI's
  sessions (rpcd takes `/tmp/.uci` out of the delta path) and a hand edit never see the staging, so without the mark
  committed whatever is committed is the user's own choice - `ra=server`, or the very pair the pause staged, too -
  also after a reboot has dropped the staging. What it cannot tell apart once the mark is committed: a `uci set` of
  exactly the staged values (or of `ra_lifetime=0`) committed with `uci commit` while paused writes the same lines as a
  committed pause, and is undone like one; and a committed `server` with a lifetime of the user's own stays a server
  (their `uci set` of both, committed so), even when only the lifetime was theirs. A record from before the mark takes
  committed values for the pause's by the same rule; one a power loss left empty or cut only has the staged values
  reverted. The boot service resumes a pause a crash or a reboot left. A pause holds only while it is in effect where
  odhcpd reads `dhcp.lan`: a server - the `ra` it staged, or a server LAN's own, over which it stages none - with the
  lifetime it staged. A record whose staging a reboot forgot, someone reverted, or covered with a value of their own is
  made anew from `dhcp.lan`'s own values - what the resume would give back: the committed ones, or a value someone
  else staged - and staged again, a server wherever odhcpd would not serve one; what a commit took of the old pause is
  undone first. Before, one staged value in effect counted as a pause: a `uci set` of `ra=relay` committed with
  `uci commit` during the pause (relay/`0`/mark committed) kept a "pause" that did nothing - relay passes the
  carrier's router lifetime on - while the status said the clients' IPv6 was paused; it is staged again now, its record
  with the LAN's own lifetime rather than the committed `0` (found in the fifth review). The first version of that rule
  still left a server LAN's pause, which stages its lifetime alone, without a look at `ra`: LuCI's `relay` or `hybrid`
  committed over it, or a `uci set` of `ra=relay` committed with `uci commit`, kept such a "pause" (also through the
  relay's respawn) while odhcpd relayed (found in the check of the fifth review's fixes); a server is staged over it
  now, and over another `ra` someone staged there. A value of `ra` or `ra_lifetime` someone else stages with
  `uci set` or `uci delete`, before the pause or during it, is theirs: a record made anew takes it for `dhcp.lan`'s
  own (a later `uci commit` takes it along with the pause, and the resume gives it back), and the resume, after its
  revert, stages it again, so one never committed is still staged after it. Theirs is their last change of each key,
  whatever its value: the record also keeps each key's changes as the pause left them (those there before it, then
  its own) and someone else's last among them, so a change after them is theirs - a `uci set` of `ra=server` after one
  of `hybrid` too - and where the change files no longer begin with them (a commit, a revert of the key, a reboot: uci
  only appends a change, and takes every change of a key at once) every change of the key there is theirs - staged
  again after the resume's undo, as a set to the pause's value still committed before it would stage nothing; before a
  pause every staged change is someone else's, a server or a lifetime 0 too. Only a record without them (from before
  them, or one whose staging someone's change came into, saved between its view and its save) takes a set to the
  pause's own values (`ra` server, `ra_lifetime` 0) for the pause's, as a committed pair with the mark is taken. Before,
  every such set counted as the pause's: a `uci set` of `ra=hybrid` and then of `ra=server` during the pause, without
  a decision in between, had the resume stage the `hybrid` they had replaced, which odhcpd then served, and a lifetime
  0 of the user's staged before the pause was dropped (found in the third check of the fifth review's fixes). Before
  that, the record was made anew from what
  was committed and the pause staged over the user's value: a `uci commit` after that decision committed the pause's
  values, which the resume replaced with the committed ones - a `uci set` of `ra=hybrid` on a relay LAN, of `relay` or
  `hybrid` on a server LAN, or of `ra_lifetime=1800` was lost - and the resume's revert dropped such a value staged
  without a commit (found in the second check of the fifth review's fixes). A resume whose undo cannot be committed (a
  read-only or full overlay) does nothing else: the record and every staged change stay as they are, and odhcpd serves
  what it did (what is staged, over what is committed), until the next resume. Before, it reverted the staging
  and staged theirs again over the pause's values still committed, so a last change equal to them (`ra=server` after
  `hybrid`, `ra_lifetime=0` after `1800`) staged nothing, and the next resume committed the LAN's own in its place
  (found in the fourth check of the fifth review's fixes). That order has a cost, accepted rather than a defect fixed:
  where the pause is committed and still staged - committed from a save directory of its own, with
  `uci -t DIR commit dhcp` (which writes `/tmp/.uci` into the commit and flushes only its own directory; nothing on
  the device commits `dhcp` that way) - and `ra` or `ra_lifetime` is then committed in LuCI or by hand, the pause's
  staged values stay over that value while the undo fails: odhcpd keeps serving a server with router lifetime 0, so
  the LAN's clients have no IPv6 default route although the decision is resume, until the undo can be committed or a
  reboot drops the staging. Reverted first, as before, their committed value (`relay`, or `1800`) took effect at
  once. It is not lost: the next resume that commits keeps it, as before (found in the fifth check of the fifth
  review's fixes). A staged rename of these options, which
  nobody makes, is still reverted with them. While a pause is recorded the LAN's mode is
  `dhcp.lan`'s own in the same sense (`mu300-uplink-share lan-mode`, which `ndp-learn` reads at each use): a
  server/NAT6 mode the user commits in LuCI during the pause counts from the daemon's next decision - its ULA is the
  LAN's IPv6, shared through the Wi-Fi, and the pause is given back. That decision is not immediate: the daemon decides
  at a kernel event it follows, its own timers or a signal, and a uci commit (with LuCI's odhcpd reload) is none of
  them, so until the next one - with IPv6 on the Wi-Fi typically its next RA, which renews `wlan0`'s address - odhcpd
  serves the user's server with router lifetime 0; a `relay` committed over a server LAN's pause is staged over at that
  decision as well. The record's mode is only what `dhcp.lan` had when the pause began: read from it, a server
  committed in LuCI left the LAN paused with router lifetime 0 over the user's settings for as long as the Wi-Fi stayed
  joined, and after a reverted staging the user's server (the staged `ra`) passed for the pause - odhcpd advertised it
  with a default route while every forwarded IPv6 packet out of `wlan0` was rejected (found in the fifth review).
* **Commits of its own.** The resume, the wan zone's entry and `mu300cell-v6.sh`'s DNS list (through
  `mu300-uplink-share commit-list`) load their package by its path in `/etc/config`, which libuci takes for a file
  without change files: the commit writes only their own keys, and every staged change - the pause, another editor's -
  stays staged and uncommitted. The first version used a cursor with a save directory of its own (`uci -t DIR` in the
  DNS publication), which does not do that: libuci keeps `/tmp/.uci` in every context's delta path, applies it at the
  load and writes it into the commit, flushing only its own directory. So the DNS list committed the pause to flash,
  and the resume and the zone entry committed other editors' staged changes while leaving them staged, so that a list
  addition was doubled at the next commit (measured with the image's libuci; its fixture had kept the "shared" changes
  in a directory of its own, which an own cursor never reads, and now runs with them in a `/tmp/.uci` of its own).
  While paused, `ndp-learn` reads the LAN's own mode through `mu300-uplink-share lan-mode` (the staged `server` is not
  the user's, a mode committed meanwhile is; should the command fail it reads none, never the record's, and the LAN
  counts as not relayed until the pause is over; `hybrid` counts as relayed, as odhcpd resolves it to relay): it keeps
  a renumbering's withdrawal pending and sends it after
  the resume (during the pause `ra-deprecate`'s router lifetime would give the clients their default route back). The
  DNS publication only checks that the record exists, to leave out staged lines that set the pause's own values
  (`dhcp.lan.ra='server'`, `ra_lifetime='0'`, the mark) - whoever staged them, a reload then applies nothing else - and
  is deferred by any other pending `dhcp` change, another value of those keys too, which the pause keeps as someone
  else's. Before, every staged `ra` and `ra_lifetime` line counted as the pause's while the record
  existed: a `uci set` of `ra=hybrid` during the pause let it reload odhcpd, which then relayed the carrier's router
  lifetime until the daemon's next decision (found in the third check of the fifth review's fixes).
* **Router solicitation.** The kernel solicits an RA only when a link first becomes ready, not when it comes back nor
  when the station joins again in the same boot (measured with netns/veth on 5.15; 6.18's addrconf does the same), so
  after a roam or a second join `wlan0` waited for the router's next unsolicited RA, minutes, and the LAN was paused
  meanwhile. The daemon cycles `disable_ipv6` 1->0 on `wlan0` when it starts (just joined) and at every `CONNECTED`
  (the supplicant's event, passed on as a procd signal once the lock is free), as `mu300cell.sh` does for the bearer:
  DAD, then the kernel's own solicitation and retries, the settings kept, and what the last RA gave removed; each one
  starts a new time for IPv6, and a new timer replaces the earlier one (cancelled: it never fires). Each waits until
  `wlan0` has its IPv4 lease (at the start it has; after a `CONNECTED` the lease follows), as the IPv4 choice sets the
  metric the RA's route comes at: soliciting before it brought the route at the other metric and a second cycle (a
  reconnect cost three cycles and six fw4 reloads, now two and three). A route at the other metric (the user's choice
  changed) is solicited for once per change of the wanted metric, so a default route the RA does not move (an RIO's at
  1024, a value the kernel refuses) is not solicited for at every RA; such a step leaves the rules to the next decision,
  whose view comes after the solicitation. At `DISCONNECTED`
  and at leaving the same cycle removes what the network gave `wlan0` - addresses, default route and the RA's on-link
  prefix route, which deleting the address left behind (a SLAAC address is not permanent): it kept the joined
  network's /64 routed to the dead `wlan0` for its valid lifetime, also after a disconnect, and in the next network's
  deny set.
* **What no event tells.** The daemon decides on the kernel's address and route events. Three things change without one:
  uci's files (`uci commit` from a shell says nothing to anybody, and `fw4` loads what LuCI committed only afterwards),
  the uplink the IPv4 lookup reaches when a rule or another table moves it (a VPN), and a firewall that refused the
  rules and would take them now. Until 2026-12-25 `ndp-learn` hid this: it rewrote the LAN's /64 every 10 s, each time an
  event. Now it writes the route only when it is missing, and the daemon compares those three itself every 15 s while a
  Wi-Fi uplink is joined (the files' inode, size and time and one route lookup, no command), and decides when something
  differs. Found by the review of the `ndp-learn` change: a pause undone by `uci set dhcp.lan.ra=relay; uci commit dhcp`
  was staged again after 8 s before it, never after it, with the clients' IPv6 on the SIM meanwhile.
* **The LAN's prefix.** Relayed (`dhcp.lan.ra` relay, the default; hybrid resolves to it), the LAN's IPv6 addresses
  are the carrier's /64: with mobile data off, down or IPv4-only the LAN has no IPv6 to send through the Wi-Fi either.
  `wifi-client status` says so ("the LAN has no IPv6 prefix") rather than that the clients share it, and while the
  Wi-Fi holds IPv4 the LAN's IPv6 is paused then: when the bearer goes during a session, `ndp-learn` takes the
  carrier's /64 off `br-lan` (an event the daemon follows), and the clients' relayed default route would lead to NAT66
  answers with no way back to them. A prefix that goes first has the uplink's GRACE (10 s) to come back, as
  `ndp-learn` does not deprecate on a transient loss either: a redial (`mu300cell.sh`'s setup flushes the bearer's
  address, the next RA brings the same /64 back) costs no pause, no fw4 or odhcpd reload and no staging. Their IPv6
  returns with the prefix. A LAN the user put in server/NAT6 mode (`dhcp.lan.ra` server; while paused, `dhcp.lan`'s
  own mode counts, as for `ndp-learn`) has prefixes of its own - the ULA of `ip6assign`, which fw4's `masq6` NATs and
  `br-lan`'s route takes the answers back to - and they are its IPv6: it goes through the Wi-Fi without the carrier's
  prefix, unpaused (RFC 6724 makes its clients prefer IPv4 over a ULA source, so mostly IPv6-only destinations use
  it). A pause logs what the uplink lacks (no IPv6, a default route only for its own prefix, the LAN's prefix, fw4's
  IPv6 NAT, rules fw4 would not take).
* **A default route only for the uplink's own prefix** (netifd's source routing: a DHCPv6 companion the user made with
  `sourcefilter` on, which the U30 Pro's relay keeps) carries none of the LAN's IPv6, which leaves from the carrier's
  addresses: it does not count as the uplink's IPv6, the LAN is paused, and `status` names the source routing.

A network that hands out IPv6 by DHCPv6 only, without SLAAC, counts as one without; a kernel without
`ra_defrtr_metric` (before 5.18; the device has 6.18) takes no RA from the Wi-Fi.

`tests/test_wifi_client_sharing.py` checks it with packets in OpenWrt 25.12.6's own procd, netifd, odhcpd and fw4,
with the shipped configuration (the real `90-mu300`), mobile data up with IPv6 from a carrier's RA, and a joined
network first without IPv6, then with it, then with a router that answers only solicitations; the daemon runs on the
kernel's real rtnetlink events (the device's own ucode and rtnl module under qemu-user in the x86 container);
`tests/test_uplink_share.py` the module (rules, what it learns, the decision, the pause and its record, its commits
beside staged changes in a `/tmp/.uci` of the fixture's own, the station, the daemon's events and deadlines, and
mutations of its key lines) and, in the OpenWrt image's own uci, the commits, the CLI and the real `publish_dns6`; `tests/test_wifi_client_openwrt.py` the shell's
order, the lock, the lease, the link events, the hotspot and the boot service. Not on the device yet: the SC2355's
disconnect events and carrier, a real lease renewal, a real network's RA on `wlan0` and the solicitation after a roam,
the daemon under the device's procd, MLD with a snooping access point, and flow offloading (no flowtables in the test
kernel) are unverified there; RIO routes are not checked with packets (the test kernel takes none; MU300's from its
next kernel build).

**WPA3/SAE does not work**: wpa_supplicant negotiates SAE correctly but every association is rejected with
`status_code=1`, so Wi-Fi 7 / WPA3-only networks (a "MLO" SSID, for instance) cannot be joined. WPA2 works;
measured on the device (Ubuntu): 18 networks scanned, joined, DHCP address, and the Wi-Fi default route (metric 50)
taking precedence over mobile data (metric 100). On OpenWrt `wan` had no metric, so netifd gave it 0 and mobile data won
over the Wi-Fi; since 2026-12-17 (the user's decision) `90-mu300` sets `network.wan.metric` to 100 when it is not set,
on new and kept configurations alike, so a joined Wi-Fi wins there too (and the U30 Pro relay's 40):
[CELLULAR-ROUTE-METRIC](CELLULAR-ROUTE-METRIC.zh-CN.md).

### 14c. The Wi-Fi driver can panic the kernel while it is still starting (mainline)
Two boots in a row died at about 29 s with `Unable to handle kernel paging request at 00000000000030b0`,
`pc : sc2355_pcie_tx_cmd_pop_list+0x2c [sprd_wlan_combo]`, reached from `dw_handle_msi_irq` - "Fatal exception in
interrupt", so the kernel stops and LK falls back to Android on the next boot. The captured trace is in
`/sys/fs/pstore/dmesg-ramoops-*`, which Android can read after the failed boot.

The chip reports finished commands with an MSI, and the bus callbacks are registered around `tx_init()` and
`tx_deinit()` - which allocates `hif->tx_mgmt` and sets it back to NULL. An interrupt inside that window walks
`&tx_mgmt->tx_list_cmd.cmd_to_free`, which is offset `0x30b0` from NULL. Both PCIe pop callbacks now return the
buffers to the bus and leave when there is no tx context yet.

### 15. Radio, registration and the data bearer
* AT channels: `/dev/stty_nr0` carries unsolicited results (URCs); `/dev/stty_nr1` is a clean command channel.
* After `modem_control` boots the modem the radio is off (`+CFUN: 0`). Android's RIL (`libimpl-ril.so`) uses the Unisoc
  commands `AT+SFUN=2` (SIM on) and `AT+SFUN=4` (protocol stack on); afterwards `+CFUN: 1` and the modem registers
  (`+CEREG: 2,1,...,13` = E-UTRA-NR dual connectivity, i.e. 5G NSA).
* The network activates the default EPS bearer (CID 1, IPv4v6) by itself. `AT+CGCONTRDP=1` returns the address as
  `a.b.c.d.m.m.m.m` plus DNS servers. `AT+CGDATA="M-ETHER",1` answers `CONNECT` and binds the bearer to
  `sipa_eth0` (`sipa_eth<cid-1>`, raw IP, `NOARP`). Assign the address as /32 and route `default dev sipa_eth0`.
* Measured on a Turkcell 5G NSA SIM: about 9.3 MB/s download and 1.3 MB/s upload. `rootfs/.../mobile-data` implements
  up/down/status/sim-reset and NAT (`nftables masquerade` + MSS clamping) so USB/Wi-Fi clients can share the link.
* AT responses can arrive after a short read timeout and then show up as answers to the next command. Drain the channel
  before sending and read until the final result code (`OK`, `ERROR`, `+CME ERROR`, `CONNECT`).
* Hot-swapping the SIM leaves it busy (`+CME ERROR: 14`) and registration stays at emergency-only (`+CEREG: 2,8`);
  reboot after changing the SIM.
* A SIM without an active data plan still registers and gets an address; TCP handshakes may even succeed, but no data
  flows. Check the plan before debugging the data path.

### 16. Rootfs details found while testing data
* `docker export` leaves an empty `/etc/resolv.conf`: `resolvectl query` works but glibc programs cannot resolve names.
  Link it to `../run/systemd/resolve/stub-resolv.conf`.
* busybox/toybox tar drop xattrs, so `ping` loses `cap_net_raw`; `mu300-fixups.service` restores it.
* Android's uid `system` (1000) is also Ubuntu's first user, so modem device nodes show up as owned by `ubuntu`.

### 26b. The tunnel needs sing-box's gvisor stack on this kernel
Everything through the VPN failed while the VPN itself looked healthy: it connected to its server, resolved
names through the tunnel, and `sbtun` counted the packets going in. Applications got `Connection refused` from
`nc` and `Failed to send request: Operation not permitted` from `uclient-fetch`, and sing-box logged one line
per connection - `router: pre-match[0] => sniff` - and nothing after it. No outbound was ever selected.

The cause is the tun inbound's default **system** stack, which this 5.4 vendor kernel cannot support. It says so
at startup, in a warning that is easy to read as cosmetic:

    inbound/tun[tun-in]: enable offload: set udp offload: TUNSETOFFLOAD: invalid argument

`"stack": "gvisor"` carries its own TCP/IP and does not ask the kernel for any of it. With that one field,
`apk update` goes from "8 unavailable, 145 distinct packages" to **"OK: 11168 distinct packages available"**,
with the kill switch active the whole time.

Worth remembering while chasing something like this: DNS kept working throughout, because it is hijacked and
answered inside sing-box rather than carried as a TCP connection. A tunnel that resolves names but carries no
traffic points at the stack, not at routing or the firewall - both of which were searched first, and neither of
which had a rule with a non-zero counter.

### 26c. SMS needs PDU mode, and Turkish needs more than that
Text mode (`AT+CMGF=1`) looks like the easy way and is unusable here. Whenever the sender is a name rather than
a number - which is most of what a SIM in a router receives - this modem returns the address mangled:

    +CMGL: 1,"REC READ","144414+4140224P444",,"26/09/17,17:18:47+12"

The PDU for the same message says type-of-address `0xD0`, alphanumeric, and the packed septets spell
`ADANA BLD`. Changing `AT+CSCS` does not help: `IRA`, `GSM` and `HEX` all return the same broken string, HEX
simply in hex. Text mode also cannot tell you that three stored messages are one long message.

So `sms` works in PDU mode and decodes the frames itself, in awk, because busybox awk is the only interpreter
on the device - no python, no lua, no perl. It does have `and()`, `or()`, `lshift()` and `rshift()`, and
`printf "%c"` writes a raw byte for anything under 256, which is enough to emit UTF-8 a byte at a time.

**Turkish arrives as ordinary GSM 7-bit with a header saying to read it against a different table.** The user
data header carries information element `0x25` (national language locking shift) with value `0x01`, and without
honouring it the text comes out the right shape with the wrong letters - `hastası` as `hastasì`, `bağışta` as
`baøìæta`, `Aladağ` as `Aladaø`. Eight positions move (`0x04 0x07 0x0B 0x0C 0x1C 0x1D 0x40 0x60`), and they are
exactly the Turkish ones. The header has to be walked element by element for this: the concatenation element is
not always first, and the language element never is.

Sending picks the encoding from the text - GSM 7-bit while every character fits it, UCS-2 otherwise, which is
what makes `ığşçöü ÇĞİÖŞÜ` survive. Verified by sending to the SIM's own number and reading it back intact.

### 26e. The Xray engine, and a connectivity test that could only say no
`mu300-vpn` now defaults to `ENGINE=xray`: Xray-core does VLESS, hev-socks5-tunnel owns a plain kernel TUN (`xtun`)
and hands each flow to Xray's SOCKS port on loopback. Neither installs routes, so the script does, with sing-box's
rule prefs and table (9000-9010, table 2022): Xray's own sockets carry mark `0x2d0` and go to `main`, as do the LAN
and the server's address; everything else goes to `xtun`. The device's own DNS - dnsmasq's upstream, which is the
carrier resolver and does not answer from the far end of a tunnel - is DNAT'd to `REMOTE_DNS`. Every exit path
removes all of it, because routing left behind by a dead engine is what made sing-box's crashes look like a dead
modem.

The kill switch does **not** carry over, even though Xray's sockets carry the same mark: before the tunnel exists
the server's name is resolved through dnsmasq and its certificate fetched with openssl, both unmarked, and the kill
switch drops both - the engine never comes up and the device is left with nothing. sing-box does its bootstrap
lookup on its own marked socket, which is why it never had this problem. So an unset `ENGINE` picks sing-box when
`KILL_SWITCH=1` (what an updated device with an old `vpn.conf` has), and `ENGINE=xray` with the kill switch on
runs without it and says so.

Measured on OpenWrt: the device's exit IP is the server's, `apk add` works through the tunnel, and a Wi-Fi client's
flows are forwarded into `xtun`. The Ubuntu side uses the same script but has not been run on the device.

**allowInsecure is gone in Xray 26.** Its replacement, `pinnedPeerCertSha256`, accepts exactly one leaf
certificate. For a link that asks for allowInsecure the script manages the pin: fetched once with openssl when
there is none and stored as `TLS_PIN_SHA256` in `vpn.conf`, left alone on later starts, and fetched again only when
Xray reports `peer cert is unrecognized (against pinnedPeerCertSha256)` - a renewal - after which the service
restarts itself. Xray reports that failure at **info** level, which a `warning` log level hides completely; the
script runs Xray at info with the access log off and passes only warnings and worse to the system log. `xray tls
ping` is no substitute for openssl here: it tries without SNI first, and a server that ignores that attempt keeps it
waiting past any sensible timeout. (The server this was tested against presents a Let's Encrypt certificate that
expired in December 2025 - which is why its link asks for allowInsecure. The pin skips the expiry check.)

**busybox `nc` on this OpenWrt has no `-w`.** `nc -w 6 HOST PORT` prints the usage text and exits 1, so a
reachability test built on its exit status reports every destination as closed. That produced a confident and
wrong "this SIM reaches nothing but the carrier's DNS" - the same bearer carried the VPN minutes later. Test TCP
with `wget -T` or `curl -m`, check the tool's own exit status rather than a pipe's, and run the test once against
something that must succeed before believing a failure. To test the bearer while a tunnel runs, route a single
address around it: `ip rule add pref 8999 to <addr> lookup main`, test, delete the rule.

## Default boot

### 17. Linux as default without losing the Android fallback
* LK decrements `tries_remaining` before booting a slot and rolls back when it finds `tries == 1 && !successful`.
  The one-shot trial arms slot b with `tries = 2`.
* Default-Linux mode never sets `successful_boot`. Instead:
  1. init skips the slot-a restore when `/etc/mu300/default-boot` in the rootfs says `linux` (slot b is left at `tries = 1`);
  2. `mu300-boot-ok.service` runs 30 s after `multi-user.target` and writes the `tries = 2` block again.
* A boot that never reaches `mu300-boot-ok` therefore leaves `tries = 1`, and the next boot rolls back to Android.
* Verified: `mu300-next-boot linux` + reboot returned to Linux and re-armed slot b; `mu300-next-boot android` + reboot
  booted slot a.

**One interrupted boot was enough to lose Linux.** Re-arming with `tries = 2` gives Linux exactly one boot that
may fail. `mu300-boot-ok` runs about a minute after power-on, so pulling the plug once during that minute - or
a power cut, or a crash - sent the next boot to Android. The initramfs has its own counter meant to allow five
such boots, but LK always got there first, so it never mattered. (`uboot_log` shows it plainly: `bootable slot 1
... tries_remaining: 1, successful_boot: 0`, `check rollback slot 1 tries: 1`, `Booting slot_a`.)

Now the user picks N, 1-6, at install (default 5; stored in `.mu300/boot-attempts` on the Linux disk, changed
later with `mu300-next-boot attempts N`), and slot b is re-armed with `tries = N + 1`. LK decrements on every boot
and rolls back at 1, so N boots in a row that never reach boot-ok are allowed and the next one is Android. The
field is three bits, hence the upper limit. The initramfs counter now reads the same N and fires on the same
boot, as a backstop.

* The block is rebuilt at run time from the initramfs' `tries = 2` block, because `mu300-update` does not replace
  the boot image and an older one carries only that block. Byte 14 is slot b's `prio | tries << 4 |
  successful << 7`; the CRC-32 over the first 28 bytes comes from `gzip`, whose stream trailer is the same
  CRC-32. Before writing anything the script rebuilds `tries = 2` and requires it to match the initramfs' block
  byte for byte, and falls back to that block otherwise.
* An older boot image still has the initramfs counter fixed at five, which sends a device to Android after four
  failed boots whatever N says.
* Measured with N = 5 on OpenWrt, with boot-ok suppressed for two boots: LK booted slot b from `tries = 6`, then
  from 5, then from 4 - two unconfirmed boots in a row stayed in Linux - and the next good boot re-armed 6. Not
  run to exhaustion; the rollback at `tries = 1` is the LK behaviour above.

**Boot-ok used to wait for every service.** It was ordered `After=multi-user.target`, so one service that never
finished - `mobile-data` stuck on a busy AT channel in an older Ubuntu image - kept the boot unconfirmed however
usable it was, and the next reboot counted it as failed. It now follows only the USB network and SSH: a boot you
can log in to is a good one. Measured on Ubuntu: SSH at 47 s, boot-ok at 79 s, independent of the rest.

`mu300-os` also carries `default-boot` to the system it switches to. The initramfs reads it from the system it
boots, so switching from one where Linux is the default to one where it was never set made the first reboot
there go to Android.

## Parity with Android

### 18. Services and drivers Android runs that the minimal port lacked
* `cp_diskserver` persists modem NV (`nr_fixnv*`, `nr_runtimenv*`); on first start it immediately wrote pending
  "dirty" NV data, so without it modem NV changes are lost. `refnotify` handles modem reference-clock requests.
  Both run from the same chroot; `srtd` needs Android's binder radio HAL and is skipped.
* Drivers that load cleanly after the modem is up: `sprd_soc_thm`, `thermal-generic-adc`, `sprd_cpu_cooling` (binds
  cpufreq and CPU hotplug cooling to `soc-thmzone` with trips at 70/85/110 °C), `leds-sc27xx-bltc` (RGB status LED),
  `zte_card_holder_det`, `sc27xx-vibra`, `sprd_cp_dvfs`, `sprd_ddr_dvfs`. `zte_sar` loads but the aw9610x SAR sensor
  is not populated on this board (`-201`).
* Android disables audio entirely (`ro.audioserver.disabled=true`, no sound cards) although the device tree has an
  enabled sound card (`unisoc,vbc-v4-codec-sc2730`), the UMP9620 codec and an AW883xx smart amplifier that answers on I2C.
* Android's hotspot (`WifiConfigStoreSoftAp.xml`) lives on the metadata-encrypted `/data`, so Linux cannot read it; it
  has to be copied while Android runs. No factory default Wi-Fi credential is stored in a readable partition.
* RAM: Android uses about 960 MiB of the 1.4 GiB; Ubuntu with all services about 480 MiB, of which ~100 MiB is
  unreclaimable vendor-driver slab. journald is capped (`RuntimeMaxUse=16M`).

### 19. systemd ordering pitfall
* A unit `Before=ssh.socket` that keeps default dependencies is ordered after `basic.target`, while `ssh.socket` is
  before `sockets.target` (before `basic.target`). systemd silently drops `ssh.socket` from the boot transaction and SSH
  never starts. Units that must run before sockets need `DefaultDependencies=no`.

### 20. Diagnosing early power cuts
* The initramfs log loop ends at `switch_root` and journald flushes only after local filesystems are up, so a power cut in
  the first seconds of systemd leaves no log. `mu300-early-recorder.service` keeps writing `dmesg` to the boot_b log area
  for the first five minutes.

### 20b. Telling a userspace reboot from a power cut, and finding who asked for it
`/sys/fs/pstore/console-ramoops-0` survives into the next boot and separates the two cases in one line. A power cut or a
watchdog leaves the log ending mid-sentence; a deliberate reboot ends with the kernel's own

    [   46.468782]c0 [    T1] reboot: Restarting system with command 'shell'

`[T1]` is the task that made the call, and on OpenWrt that is procd: busybox `reboot` does not call the syscall itself,
it hands the request to init, so *every* userspace reboot on this image shows up as pid 1 no matter who started it. The
pstore line therefore says "userspace asked", never who. Three things together do say who, and all three write to
`/mnt/mu300-disk/.mu300/` so they survive the reboot they are recording:

* **not** a wrapper on `/sbin/reboot`. That was tried and it deadlocks the device: on OpenWrt `reboot` hands the
  request to procd, and procd runs `/sbin/reboot` itself on the way down - straight back into the wrapper, which
  execs busybox, which tells procd again. Nothing reboots, `reboot` simply returns and the machine keeps
  running, and the only sign is the audit file gaining an entry whose caller is `pid=1 /sbin/procd`. Hours were
  lost to this twice over: once wondering why the device would not reboot, and once reading the two entries an
  earlier operator's `reboot` had left as evidence of something deliberate. If a wrapper is wanted anyway, it
  must call `reboot(2)` directly (`busybox reboot -f`) rather than exec the applet that talks to init,
* a line at the top of each `/etc/rc.button/*` handler - OpenWrt's `reset` handler reboots on a *short* press
  (`SEEN < 1`), so a bouncing key is a plausible cause and worth ruling in or out explicitly,
* a kprobe on the syscall for anything that bypasses `/sbin/reboot`, which needs no module:

      echo 'p:mu300reboot __arm64_sys_reboot' > /sys/kernel/debug/tracing/kprobe_events
      echo 1 > /sys/kernel/debug/tracing/events/kprobes/mu300reboot/enable
      cat /sys/kernel/debug/tracing/trace_pipe >> /mnt/mu300-disk/.mu300/reboot-trace.log &

  `trace_pipe` is worth the reader process: the trace buffer itself does not survive the reboot, and procd sleeps a
  second before it calls the syscall, which is long enough for the line to reach the disk.

`gpio-keys` on this board exposes `KEY_VOLUMEDOWN`, `KEY_VOLUMEUP` and `KEY_POWER` (`B: KEY=1c000000000000 0`) and no
`KEY_RESTART`, so `/etc/rc.button/reset` cannot fire here; `/etc/rc.button/power` runs `poweroff`, which the kernel
would log as "Power down" rather than "Restarting system".

## LAN, Wi-Fi bands and regulatory

### 21. One LAN for USB and Wi-Fi
* `br-lan` (192.168.77.1/24) bridges `usb0` and `wlan0`; one dnsmasq serves both.
* cfg80211 refuses to bridge `wlan0` ("Device does not allow enslaving to a bridge") because `IFF_DONT_BRIDGE` stays set:
  the SC2355 driver marks the interface as AP but returns an error from `change_virtual_intf` when tearing down the
  previous firmware mode fails, so cfg80211 skips clearing the flag. `kernel/patches/wlan_combo-allow-bridging-ap.patch`.
* After moving modules, delete old copies: `depmod` indexes every subdirectory and `modprobe` loaded stale drivers from
  an `extra.old/` directory for several boots.

### 22. Regulatory database
* This 5.4 kernel only has the `sforshee` regdb certificate; current `wireless-regdb` is signed by `wens`, so
  `iw reg reload` fails with `-ENODATA`, the domain stays `00` and 5 GHz is `NO-IR`. Android's own `regulatory.db` is
  signed by a different certificate and is rejected too. `kernel/patches/regdb-wens-certificate.patch` adds mainline's
  `wens.hex`. cfg80211 tries to load the database before the rootfs is mounted, so userspace runs `iw reg reload` first.

### 23. Only one AP; 5 GHz AP needs the DS Parameter Set element
* `iw list`: `#{ managed, AP } <= 1` — only one AP interface, so 2.4 and 5 GHz cannot be served simultaneously.
* Symptom: with hostapd on channel 36 the firmware answered `CMD_START_AP` with `SPRD_CMD_STATUS_NOT_SUPPORT_ERROR`
  (HT/VHT), or accepted it and never sent beacons (non-HT), for every country, channel, rate set and HT/VHT/PMF setting
  tried. Android's SoftAP on the same firmware runs on 5180 MHz with 80 MHz.
* Stock (ZTE) and realme `sc2355_start_ap` are identical, so the command payload was captured on Android with a kprobe
  on `sc2355_send_cmd_recv_rsp` (`msg->data` at +24, command id at data-11). Android's beacon contains a DS Parameter Set
  element (`03 01 24`) on 5 GHz — Unisoc's hostapd adds it — while upstream hostapd only adds it on 2.4 GHz. The
  firmware takes the AP channel from that element.
* `kernel/patches/wlan_combo-5ghz-ap-ds-params.patch` inserts the element when hostapd omits it. Verified: 802.11a/n/ac
  AP on channel 36 at 80 MHz (seen by a client, disappears when hostapd stops). The firmware offers 5 GHz AP only on
  36-48 and 149-165 (its ACS channel list); `hotspot-start` uses HT40/VHT80 there, and `hotspot-verify` still falls back
  to 2.4 GHz if the firmware refuses.
* The wiphy rate table lists HT MCS rates as legacy bitrates, so hostapd advertises odd "extended rates" (some with the
  basic-rate bit); Android does the same and the firmware ignores them.
* hostapd's 20/40 MHz coexistence scan (`HT_SCAN`) completes on this driver; the log line after it can lag because
  hostapd's stdout is block-buffered.
* The stock driver prints the SoftAP passphrase to the kernel log (`vendor_softap_convert_para`); Android `dmesg`
  captures contain it.

### 26. Modem resets and mobile data recovery
* The modem firmware occasionally resets: it sends an smsg (type 12, "channel 0 not opened" on the AP side),
  `sipa_delegate: modem_reset`, and `modem_control` stops and reloads the modem through Trusty. It comes back with
  `+CFUN: 0`, no registration and no PDP context, while `sipa_eth0` keeps its stale address, so clients lose internet.
  Android's RIL reconnects silently.
* `mobile-data watch` (`mu300-mobile-data-watch.service`) checks `AT+CGACT?` and the interface address every 30 s and
  runs `up` again after two failed checks; `mobile-data down` sets `/run/mu300-mobile-data-down` so a manual disconnect
  is respected. Verified by switching the radio off: data returned without intervention.

### 26d. USSD, and the AT lock that made the channel look dead
Three separate traps, and the first one hid the other two for an evening. `mu300-ussd` handles all three.

* **The AT lock meant two things at once.** `/run/mu300-at/lock` was both "`mu300-atd` holds the channel", which
  lasts for the life of the system, and "one client at a time", which lasts for one command. Whichever ran second
  won: a client removed the daemon's directory as it exited, after which the lock behaved as a plain client mutex
  and everything worked — so the collision stayed invisible. Restart the daemon and it takes the directory back,
  and from that moment every client waits out its full 90 s and prints `mu300-at: busy` at a completely idle
  modem. Ownership is now `/run/mu300-at/owner`; `lock` is the client mutex alone.
  * The failure looks exactly like a wedged SIPC channel, which sends you after the modem instead of the lock.
    What tells them apart: `cat /run/mu300-at/owner/pid` against `ps`, and whether `+CSQ` is still ticking in
    `urc/stty_nr0.log` — a wedged channel goes quiet, a blocked lock does not.
  * Do not diagnose this by polling `mu300-at` in a loop. Each call takes the client lock, so the loop queues up
    behind the command already waiting for its answer and genuinely jams what was only blocked.
* **A USSD code has to be sent as hex.** `AT+CUSD=1,"*101#",15` answers `+CME ERROR: 3`, and still does after
  `AT+CSCS="GSM"` — so this is not the character set behaving as documented. `AT+CUSD=1,"2A31303123",15` is
  accepted whatever `AT+CSCS` says.
* **The answer arrives on a different channel than the command.** The command gets a bare `OK` on `/dev/stty_nr1`;
  the `+CUSD` turns up seconds later on nr0, the unsolicited channel. Anything waiting for it on nr1 waits for
  ever. `mu300-atd`'s drainer logs nr0 to `/run/mu300-at/urc/stty_nr0.log`, and that log is what to read — waiting
  on a file also costs the modem nothing, which is the point after the trap above.
* `drain()` in `mu300-atd` now appends what it reads to `urc/stty_nr1.log` instead of discarding it, so a late
  answer on the command channel is recoverable too. `+CMTI` (a new SMS) lands there the same way.
* The third `+CUSD` field is a **CBS** coding scheme, not an SMS one: 15 is the GSM alphabet, 72 is UCS2, which is
  what a Turkish menu comes back as. The body is hex-dumped one byte per character, not packed septets.
  `awk -v mode=ussd -v hex=... -v dcs=... -f sms-pdu.awk` decodes both.
* Verified end to end: `mu300-ussd '*101#'` returns the SIM's own number, and a `dcs=72` body decodes with its
  Turkish characters intact.

### 27. Where the missing ~550 MiB of RAM goes
* `Memory: 1430144K/2097084K available ... 617788K reserved`. The device tree reserves 464 MiB for the modem firmware
  (`cp-modem@88000000`, needed for 4G/5G), 24 MiB for Trusty (`tos-mem`), 8 MiB SIPC shared memory, 3 MiB DDR training
  data and a few small areas; the kernel image (~35 MiB) and the page tables for 2 GiB (~32 MiB) make up the rest.
  `cma_share` (48 MiB) is still usable for movable pages.
* Not needed on Linux: `logobuffer` (9 MiB, there is no display) and `sysdump-uboot` (16 MiB, bootloader crash dumps).
  `kernel/patches/of-reserved-mem-skip.patch` adds `CONFIG_OF_RESERVED_MEM_SKIP` (the boot image command line is not
  passed on by LK, so a cmdline option alone would not work); MemTotal grew from 1447 to 1473 MiB.
* `mu300-zram.service` adds lz4 zram swap of half the RAM (swappiness 100).


### 28. Mali-G57 GPU (OpenCL) without Android
* The stock `mali_kbase.ko` (DDK r40p0) does not load: 166 of its 335 imported symbol CRCs differ from this kernel.
  realme's `kernel_modules` master branch has the same DDK (`gpu/natt/mali`, r40p0-01eac0, UK 11.36, platform
  `qogirn6pro`); an older checkout of the tree has r34p0 (UK 11.31), which Android's r40p0 userspace would not accept.
  `kernel/build-mali.sh` builds it; it probes `23140000.gpu` as "arch 9.0.9 r0p1" and creates `/dev/mali0`.
* Userspace is Android's `libGLES_mali.so` (it is also `libOpenCL.so` and the Vulkan ICD), a bionic library with a
  37-library closure (VNDK apex, bionic, gralloc/mapper HIDL stubs). It runs in the existing vendor chroot with
  `LD_LIBRARY_PATH` covering vendor, egl, VNDK and bionic; `/dev/ion` is enough for OpenCL buffers.
* Test programs are built for bionic with plain clang (`--target=aarch64-linux-android29`, linked against the device's
  `libc.so`/`libdl.so`/`libOpenCL.so`) and a small `_start` that calls `__libc_init` (`tools/gpu/`), so no NDK is needed.
  `android-gpu-run /system/bin/cltest`: "OpenCL 3.0 v1.r40p0-01eac0", device "Mali-G57 r0p1", 4M-element kernel
  verified correct.
* There is no display, so GLES/Vulkan are only usable off-screen. The driver adds about 45 MiB of memory use.

## OpenWrt

### 29. OpenWrt 25.12 next to Ubuntu
* Layout: the ext4 area holds `/openwrt` (and `/ubuntu`, or Ubuntu directly in the root on first installs);
  `/.mu300/boot-os` selects the system and `init` starts `/lib/systemd/systemd` or procd's `/sbin/init`. The disk stays
  mounted at `/mnt/mu300-disk`; `mu300-os ubuntu|openwrt` switches. `openwrt/build-rootfs.sh` builds the rootfs from the
  official armsr/armv8 tarball (checksum-verified) with apk, our kernel modules flat in `/lib/modules/<release>`
  (ubox kmodloader), the vendor chroot and procd services (`mu300-vendor`, `mu300-hw`, `mu300-post`).
* Cellular WAN is a netifd protocol (`proto mu300cell`, option `apn`), so LuCI/fw4 handle routing, DNS and NAT;
  `mobile-data watch` calls `ifup wan` after modem resets.
* Pitfalls found on the device:
  * procd mounts `/dev` as a 512 KiB tmpfs: copying the 85 MiB Android property area gives empty files and
    `modem_control` never boots the modem (power cut at ~290 s). The property area is now bind-mounted (also on Ubuntu,
    saving the RAM).
  * procd preloads `/lib/libsetlbf.so` into services; the chroot runners unset `LD_PRELOAD` or the bionic linker fails.
  * `ujail` drops capability 38 (CAP_PERFMON), unknown to 5.4, so jailed services crash-loop; `procd-ujail` is removed.
  * OpenWrt's busybox lacks `od`, `timeout`, `losetup`, `telnetd`; the static busybox provides them, plus a tiny
    `mountpoint` script (neither busybox has it).
  * GNU `stty` fails on the modem tty ("unable to perform all requested operations"); it is non-fatal now.
  * `wifi`/netifd wireless handlers are in `wifi-scripts` (with `iwinfo`, `wireless-regdb`), not pulled in by `wpad`.
  * macOS keeps the ECM link inactive after netifd reconfigures `usb0`; a hotplug hook re-enumerates the gadget on every
    LAN ifup.
  * The kernel had no nftables sets (`CONFIG_NF_TABLES_SET`), so fw4's ruleset (`ct state vmap {...}`) was rejected as a
    whole and there was no NAT; the fragment now enables sets, objref, flow offload, redirect, quota and friends.
  * OpenWrt's `regulatory.db` is unsigned; this kernel wants the signed one (Debian's `wireless-regdb`).
  * cfg80211 requests `regulatory.db` at 1.6 s, before the rootfs exists; the direct load fails and the request sits in the
    sysfs firmware fallback for 60 s (no userspace helper answers it, neither on OpenWrt nor with systemd-udevd), and
    `iw reg reload` returns ENOENT meanwhile. `regdb-load` answers the pending requests through `/sys/class/firmware`,
    then reloads; the country is applied before netifd starts hostapd.
  * Attended sysupgrade ("Check online for firmware upgrades") and `sysupgrade` would flash a whole-disk armsr image
    (own GPT, kernel 6.12) over the eMMC and brick the device. The packages are removed and `/sbin/sysupgrade` only allows
    configuration backups.
  * `wifi-scripts` generates an open "OpenWrt" network on first boot; `openwrt-wifi-config` replaces it once (marker
    `/etc/mu300/wifi-configured`) with the imported SSID/WPA2 settings.
* Verified after reboots: 5 GHz AP (channel 36), cellular WAN, a USB client's traffic leaves with the modem's public IP;
  memory use about 140 MiB.
* The early recorder runs from preinit, so a failed OpenWrt boot leaves dmesg, `ps`, `logread` and the Android logcat in
  boot_b for `tools/collect-logs.sh`.


### 30. Installer notes
* Android's `/system/bin/sh` (mksh) does 32-bit arithmetic: byte offsets of the Linux region (27 GiB) overflow, so the
  device script works in sectors. mksh also lets a failing EXIT trap replace the exit status; the installer checks for an
  explicit success line instead.
* `adb shell`/`exec-out` read stdin and swallow answers piped into a script; every call uses `</dev/null`.
* Android restarts once shortly after booting back from a Linux fallback; start the installer when Android has settled.
* A first-generation install (Ubuntu directly in the filesystem root) is replaced by `/ubuntu`; `init` still boots the
  old layout if no `/ubuntu` exists.


## Bluetooth

### 25. SC2355 Bluetooth on BlueZ
* Transport: `sprdbt_tty` (realme `wcn/bluetooth/driver/tty-pcie`, built with `BSP_BOARD_UNISOC_WCN_SOCKET=pcie`) exposes
  an H4 tty `/dev/ttyBT0` over the WCN PCIe link and registers a `bluetooth` rfkill that powers the BT function.
  `btattach -B /dev/ttyBT0 -P h4` creates `hci0`.
* Vendor init (Android `libbt-sprd_suite`, Marlin3): before the stack starts, send `0xFCA0` with the 176-byte PSKey block
  from `bt_configure_pskey.ini` (BD address at bytes 20..25, little endian), `0xFCA2` with the 252-byte RF block from
  `bt_configure_rf.ini`, then `0xFCA1 00 00 01` (dual mode, enable). `tools/bt-init/mu300-bt-init.c` does this. Without the
  PSKey upload the controller reports a fixed placeholder address.
* The firmware advertises Hold Mode and Park State in its LMP features, but `Write Default Link Policy Settings` returns
  `Invalid HCI Command Parameters` for any value that includes them (0x0000/0x0001/0x0004/0x0005 accepted, 0x0007 rejected).
  The 5.4 kernel sets every advertised mode, so the init sequence aborts and `hciconfig hci0 up` fails with `EINVAL`.
  `kernel/patches/bluetooth-marlin3-link-policy.patch` requests only Role Switch and Sniff (Bluetooth is built in, so this
  needs the kernel rebuild).
* Android keeps the real BT address in `/data/vendor/bluetooth/btmac.txt` on encrypted `/data`; Linux uses
  `BDADDR=` from `/etc/mu300/bluetooth.conf` or a stable locally administered address derived from `machine-id`.
* Verified: `bluetoothd` powers the adapter and LE/BR-EDR scanning lists nearby devices.
* Rebuilding with a modified tree appends `-dirty` to the kernel release and breaks module loading; `.scmversion` with
  `-gb50db5b6224c` in the source tree keeps the release string stable.

## Mainline 6.18 as a daily kernel

Everything here was measured on the test device (64 GB F50, Vodafone TR, 5G NSA) with 6.18.54 and the
upstream/ modules, running the release's Ubuntu and OpenWrt images.

### 31. Ubuntu on 6.18, and what it takes
Ubuntu had never been booted on the mainline kernel. With the kernel bundle from `upstream/make-bundle.sh`,
installed by `mu300-update` (modules into every system, the boot image built on the device), it boots in under
45 s and runs the hotspot, USB NCM, Bluetooth, the modem with SMS, the VPN and mobile data - the downlink
included, which had never been shown on 6.18: the delegate's handshake completes and a 20 MB download goes
through.

Speed at one spot, alternating kernels within minutes (signal -99 to -107 dBm, so downloads say little):
upload is about twice as fast on 6.18 (0.29-0.34 MB/s against 5.4's 0.167 MB/s). 5.4 never exceeded exactly
166 650 B/s in any upload, with or without the VPN - a ceiling that constant is the device's, not the network's.

### 31a. Wi-Fi RX: sync_for_device stopped invalidating (hang under load)
A client uploading over Wi-Fi hung the board within 40 s. The Marlin3 driver waits for the device to finish an
RX buffer by reading a flag in it and "refreshed" the buffer between retries with `dma_sync_single_for_device()`.
On arm64 that call invalidated `DMA_FROM_DEVICE` buffers until 5.19 and cleans them since, so the CPU kept
reading a stale line: every check failed (`hw still writing`, 369 times in the hung boot's log), the checksum
taken from the same stale descriptor was wrong (`hw csum failure`), and each failure went to the 115200 baud
console at loglevel 8 from the RX path. `dma_sync_single_for_cpu()` is the call for reading what the device
wrote. After the fix: 3 x 15 MB uploads and a 30 MB download over Wi-Fi, no error. The IPA driver syncs the right
way round already.

Consequence for 5.4: IPv6 TCP and UDP from Wi-Fi clients get through on 6.18 (SSH and DNS over IPv6 measured),
but not on 5.4, whose Wi-Fi driver carries `wlan_combo-rx-software-checksum.patch` - the only difference in that
path. The patch's "hw csum failure" may well have had this stale read as its cause too.

### 31b. The modem units' ordering cycle (both kernels)
`cp_diskserver` was ordered before `mu300-vendor`, which runs before `sysinit.target`, while its default
dependencies put it after `sysinit.target`: a cycle, which systemd broke by dropping `cp_diskserver` and
`refnotify` from the boot transaction (on 5.4 it happened to break it elsewhere). On 6.18 it showed because the
modem's nodes appear about 18 s in, after the units' `ConditionPathExists=/dev/modem` had been evaluated.
`cp_diskserver` has no default dependencies now, the conditions look for the driver
(`/sys/module/sprd_modem_loader`), and `mu300-vendor` waits for the node.

### 31c. A context that comes back with a new address (both kernels)
After the radio or the network dropped the bearer, the LTE modem attaches again by itself and the default context
is active again - with a new address, while `sipa_eth0` keeps the old one: it sends and never receives. The
watchdog only asked whether the context was active and the interface had an address. It compares the address
(`AT+CGPADDR`) now. `AT+CFUN=4` from scratch: radio back on, new address noticed, internet back after 72 s.

### 31d. Evidence of a failed boot
Two boots in about twenty (one Ubuntu, one OpenWrt) died shortly after `switch_root` - the OpenWrt one between 11
and 21 s by the early recorder - and left nothing. Three gaps, all closed:
* The 6.18 config had no lockup detectors, so `softlockup_panic`/`hardlockup_panic` from `boot/init` had nothing
  behind them. Soft and (buddy) hard lockup detectors now panic; hung tasks are only reported.
* `mu300-early-recorder` was never enabled in the Ubuntu image; it is, and writes every 2 s for the first 90 s.
* pstore works: `sysrq-c` -> panic -> Linux again a minute later, with the panic in
  `/var/lib/systemd/pstore/dmesg-ramoops-0`. `systemd-pstore` moves the records out of `/sys/fs/pstore` at boot,
  which is why that directory looked empty after the failures.
Also: the Wi-Fi driver's per-frame traces pushed a boot's messages out of the ring buffer within a minute (now
`pr_debug`, and `log_buf_len=4M`), and systemd's 10 min reboot watchdog was rejected by the UMP9620 PMIC watchdog
(maximum 300 s), so a hang during reboot was not caught (`RebootWatchdogSec=2min`).

### 31e. sipa-set-rps: a thread that never started
The vendor comments the thread's wake-up out ("zsw changed", to keep `rps_cpus` fixed) but still creates it, so it
sat in its pre-start state - uninterruptible - for good: one more on the load average, and on 6.18 a hung-task
report every two minutes. It is not created any more.

### 31f. The delegate on OpenWrt: -EINPROGRESS taken for a failure
On OpenWrt the downlink died on some boots and the board crashed on others, and the recorder and pstore (31d)
caught both crashes in the delegate's connection thread `dele-4-5`: a call through NULL (`pc : 0x0`,
`lr : conn_thread+0x188 [sipa_dele]`) and a soft lockup, 22 s in `console_flush_all`. The probe log explains
them:

    sipa_rm: driver CB returned with -115
    sipa_rm: SIPA_RM_RES_PROD_CP state changed 1->3
    sipa_rm: SIPA_RM_RES_PROD_CP does not exist
    sipa_delegate soc:ipa-apb:sipa-dele: cp_delegator_init failed: -22

OpenWrt brings the WAN up before the delegate is loaded (at ~80 s), so `CONS_WWAN_UL` is already granted when
`sipa_delegator_start()` makes it depend on `PROD_CP`. That starts requesting the producer and returns
`-EINPROGRESS` - which the vendor code took for a failure: it deleted `PROD_CP` again, `cp_delegator_init()`
ignored that result, failed on the next dependency ("does not exist"), and the failed probe freed the delegator
under the connection thread it had already started. On Ubuntu the delegate is loaded before there is traffic,
the call returns 0, and none of this happens. Fixed in the module: `-EINPROGRESS` is success, the result of
`sipa_delegator_start()` is checked, the Wi-Fi offload dependencies (unused here) are warnings, and the delegator
is no longer devm-allocated. The 5.4 kernel has the same driver in its own tree and the same crash on OpenWrt ("Kernel
panic - not syncing: CFI failure (target: 0x0)" in `dele-4-5`, caught while testing v2026.09.29); it gets the same
fix as `kernel/patches/sipa-delegate-einprogress.patch`.

On 2026-10-02 a separate delegate bug caused a 6.18.54 trial to panic after 4792 seconds and fall back to Android.
The CP sent ENABLE while the IPA device was already runtime-active. `pm_runtime_get_sync()` returned 1 (success), but
`cp_dele_on_commad()` treated every nonzero result as failure and retried forever with `mdelay(1)` and a printk on
each iteration. The `dele-4-5` thread then hit a 22-second soft lockup in `console_flush_all`. The handler now uses
`pm_runtime_resume_and_get()` (0 on success, negative on failure), acknowledges errors without spinning, and avoids
taking a second reference for a repeated ENABLE. The matching 6.18.54 and 7.2.8 `sipa-dele.ko` modules were rebuilt.

### 31g. Three warnings on every boot, three vendor bugs
6.18 printed three `WARNING:`s on every boot; each one is a bug in the vendor drivers:
* `kernel/softirq.c:429 __local_bh_enable_ip` from `sc2355_free_cmd_buf`: the Wi-Fi command list's `complock` is
  taken with `spin_lock_bh` in the PCIe tx-complete interrupt, and the same lock is taken with only bottom halves off
  in process context - that interrupt arriving on the CPU holding it spins forever. Both places now use
  `spin_lock_irqsave`.
* `tty_port_link_device` from `mtty_probe` (`sprdbt_tty`): the tty driver is allocated with one line and a second,
  never used port is linked at index 1 - past the end of `driver->ports[]`. 5.4 has no check there and writes it;
  6.18 refuses with the warning. The second port is no longer linked.
* `dev_addr_check`, "sipa_eth0: Incorrect netdev->dev_addr": `sipa_eth`, `seth` and `sipa_usb` wrote their random
  MAC straight into `netdev->dev_addr`; `eth_hw_addr_random()` sets it through `dev_addr_set()`.

A look at `dmesg` itself (Ubuntu's journal misses the first seconds of the kernel log) found two more:
* `device_create_file` / `sysfs_create_file_ns`, "Attribute base_addr: read permission without 'show'", four times
  per boot: `sipx`, `sblock`, `sbuf`, `smem`, `smsg` and the mailbox each created a `base_addr` attribute with
  neither show nor store, on an embedded `platform_device` that is never registered - it could never be read. Gone.
* `dev_addr_check` for `sipa_dummy0`: the same direct `dev_addr` write as above; now `eth_hw_addr_set()`.

And the idle load average of 2.0 was two kernel threads parked in D state for good: `slog-0-0` polls every 2 s for
the modem log to be switched on with an uninterruptible `msleep()`, and the Wi-Fi `SC2355_TX_THREAD` waits for work
with `wait_for_completion()`. They now sleep interruptibly and in `TASK_IDLE`; the idle load is about 0.4.

7.x adds one of its own: a workqueue has to say whether it is per-CPU or unbound (`WQ_PERCPU`, which 6.18 has
too, or `WQ_UNBOUND`), and `trusty` and six Mali queues said neither ("trusty-nop-wq is using neither WQ_PERCPU or
WQ_UNBOUND"). They say `WQ_PERCPU` now - what the kernel picked for them anyway.

The Wi-Fi lock and the Bluetooth port come from the same vendor sources as the 5.4 modules, so the 5.4 build
patches them as well (`kernel/patches/wlan_combo-tx-complock-irqsave.patch`, `sprdbt-tty-one-port.patch`); there
the second port really was written past the end of `ports[]`, since 5.4 does not check.

The 6.18 bundle also carries `modules.builtin` and `modules.builtin.modinfo` now: without them depmod warned and
`modprobe` of a built-in driver failed. Three boots after the fixes: no warnings, Wi-Fi AP, mobile data, Bluetooth
(24 devices in a scan) up.

### 31h. Power-off, and the command line's crutches
6.18 had only the PMIC restart (patch 0001): `poweroff` fell through to PSCI `SYSTEM_OFF`. The same patch now
registers a power-off handler that does what the vendor's `sc27xx-poweroff` does for the UMP9620 - clear
`LDO_XTL_EN` and `SLP_LDO_PD_EN` in `SLP_CTRL` (0x2248), then write 1 to `PWR_PD_HW` (0x2020). It cuts the power:
ramoops lives in RAM, and after `reboot` the next boot finds the old console there ("reboot: Restarting system"),
after `poweroff` it finds nothing. The F50 has no battery, so on a powered USB port the PMIC switches it on again
about a minute later; unplugged, it stays off.

The command line still carries four bring-up flags. Measured on the running system, what each one keeps:
* `clk_ignore_unused`: 315 of 551 clocks are on with no driver holding them (bus, config, DSP, camera, thermal,
  PWM clocks ...). This is where power could be saved - and where the risk is, because the modem, the Wi-Fi
  firmware and the vendor modules touch hardware behind some of them without the clock API. Not changed yet.
* `pd_ignore_unused`: nothing - the only generic power domain (`sipa-sys`) has active devices (USB, IPA).
* `regulator_ignore_unused`: one regulator, `LDO_VDDSIM0` - the SIM's supply, which the modem uses and no Linux
  driver claims. Without the flag the kernel would switch the SIM off. Required.
* `fw_devlink=permissive`: required. Without it (and `pd_ignore_unused`) the board booted but the USB gadget
  never came up - it waits for suppliers in the vendor device tree that no driver provides - and since Linux
  itself was fine, the boot counted as good and the board stayed in a Linux without USB until it was forced back
  to Android.

### 31i. A Wi-Fi card that is late at boot panicked the board
Rebooting OpenWrt on 5.4 again and again (testing v2026.09.29), one boot ended in "WCN BOOT: error: Waiting for
PCIe scan card timeout", `sprd_pcie_remove`, "Unable to handle kernel paging request at virtual address
ffffffffffffffe8" in `__wake_up_locked` from `complete()`, and a panic - back to Android. The SC2355 does not always
show up on the PCIe bus within the 5 s the vendor driver waits; the timeout then removes the half-probed card, and
`sprd_pcie_remove()` completes `remove_done`, which only `sprd_pcie_remove_card()` initialises - a completion that
was never set up. It is initialised before every scan now, `remove` checks for a probe that never set its data, and
a timed-out scan is tried once more before Wi-Fi and Bluetooth are given up. Both copies of the driver: the 5.4
tree (`kernel/patches/wcn-pcie-scan-timeout.patch`) and `upstream/modules/wcn_bsp`.

### 31j. A kernel built before its fragment changed was packaged (1.3.4 review)
`build.sh` compares every option of `mu300-mainline.config` with the `.config` it configured and stops on any Kconfig
did not take, but only when it builds a kernel. The packaging (`tools/build-openwrt-tf-magisk.sh`, `make-bundle.sh`,
`build-rootfs.sh` and `tools/build-release.py`, all through `check-container-support.py`) compared the delivered
`kernel.config` with its own lists and with the fragment's PR #228 part only (`expanded_check`). 1.3.4 added
`CONFIG_IPV6_ROUTER_PREF` and `CONFIG_IPV6_ROUTE_INFO` above that part (wifi-client and uplink-share rely on them,
14b), so an output built before them would have been packaged: a `kernel.config` without the two passed. The
packaging now compares the whole fragment the way `build.sh` does (`upstream/audit-bundle.py`, `fragment_check`):
every option as set; `=n` and `# ... is not set` hold while the option is not enabled (a module counts as enabled,
which `build.sh` does not check); an option listed in `config-ignored.txt` passes only when the kernel has no such
symbol; a mismatch names the options. It checks the delivered `kernel.config`, which `kernel.sha256` ties to the
Image; nothing at run time depends on it. The real 1.3.4 output (6.18.67) passes the whole `check-container-support.py`;
without the two options it is refused.

The U30 Pro and F50 Pro had the same gap: `u30pro-package.py` checks the kernel's receipt (`u30pro-build.json`: Image,
`.config`, overlay sources), which ties the Image only to the `.config` it was built with, and the fragments are not
among the overlay sources. It now compares that `.config` with what `u30pro-build.py` configures the kernel with: its
fragments (`FRAGMENTS`, then `port.config`, merged as `merge_config.sh` merges them, so `port.config`'s `# ... is not
set` counts) and its required settings, by the same rule. The Pro build has never compared its fragments with the
result, and nine of their options are not taken as written by 6.18; `devices/u30pro/kernel-config-ignored.txt` names
each with the reason: eight the kernel has no symbol for, or does not show here (`DEFAULT_FQ_CODEL`,
`DEFAULT_NET_SCH`, `NFT_COUNTER`, `NFT_OBJREF`, `CRYPTO_SHA2_ARM64_CE`, `CRYPTO_CHACHA20_NEON`, `ARM_CPUIDLE`,
`NF_CT_NETLINK_HELPER`), which pass only while absent, and `CRYPTO_CAMELLIA`, asked for as a module and built in
because `CRYPTO_KRB5` (selected by NFS's `SUNRPC_GSS`) selects it, which must be `y`. The real 1.3.4 Pro kernel
(6.18.67, the objects' `.config` and its config directory's are the same) passes; without the two options it is
refused.

That first Pro check still left out what `build_linux.py` adds itself (review of the fix): the fragments of the release
profile (`hardware-native-kexec-modem`: `minimal`, `stock-mm`, `native-i2c`, `kexec-base`, `native-charger`,
`native-adc`, `native-fgu`, `native-modem`), merged before the `--extra-config` ones, and the lines the build requires
or excludes after `olddefconfig` (`PGTABLE_LEVELS=3`, `# CONFIG_DMADEVICES is not set`, no `KVM=y`, ...). A kernel built
before `native-modem.config` gained an option was packaged, while the same line in `native-router.config` was refused.
No test decided the `--require` settings either: each of `u30pro-build.py`'s `REQUIRED` repeats a fragment's setting,
and dropping their handling passed every test. `build_linux.py` (a recorded adaptation) now has its profile's fragment
choice, its required and excluded lines and its command-line parser as functions, which the build runs as before (same
fragments, order and checks; compared with the old script for all 18 profiles). The packaging reads
`kernel_command` with that parser and compares the `.config` with all of the build's fragments by the shared rule and
with the build's own line checks. `native-modem.config`'s `UNISOC_TRUSTY_LOG=y` is never taken (a tristate without a
prompt, `default m`): `kernel-config-ignored.txt` lists it as `=m`. The real 6.18.67 Pro kernel passes.

## Updating on the device

### 32. Old kernels, an idle IPA, and an update that ended in Android
A report: a device on the vendor 5.4 kernel, updated with `mu300-update`, only ever started Android afterwards.
Reproduced on the test board with an older installer boot image (kernel #11 of 20 September) and the systems of
v2026.09.21. The boot image of v2026.09.27 (kernel #13) does not have the problem below: its downlink works after
four and a half idle minutes, with the same failed power-off messages in the log. Which of the published boot
images have it was not established, so the update protects all of them:

* After about two minutes without mobile traffic the IPA tries to power off and fails
  (`Polling check power off reg timed out`, `sipa power off maybe fail`). From then on the downlink is dead
  until the next boot: `rx_packets` of `sipa_eth0` stops, TLS handshakes time out, and neither the data
  watchdog (the address is still right) nor a reconnect of mobile data brings it back.
* The old `mu300-update` downloaded one system, unpacked it for a few minutes - exactly the quiet time the IPA
  needs - and then started the next download. `curl` had no timeout and hung there, and twice the board reset
  without a trace (no pstore, no persistent log) right when the next network transfer started: once between
  the two systems, once at the start of the boot image step. A reset while boot_b is being written leaves slot b
  unbootable, and LK then falls back to Android on every boot - the reported symptom.

A reset does not have to hit the boot_b write to end in Android, though. With the boot scheme of the older boot
images slot b is armed for one boot (`tries_remaining 2`, see 1); a crash leaves it at 1, and LK's log on the next
start reads `check rollback slot 1 tries: 1` - `Have not get right slot` - Android, for good, with boot_b intact.
`su -c mu300-linux` in Android (or the Magisk module's button) arms slot b again and Linux starts as before; the
newer boot images count failed boots instead (5 in a row before Android).

`mu300-update` now:
* downloads everything the update needs (the systems and the kernel bundle) first, checks every file against
  the release's `SHA256SUMS`, and only then changes anything; the unpacking and the boot_b write need no network;
* keeps the IPA from going idle while it runs: a ping every 3 s (to 1.1.1.1 and to 223.5.5.5, which is reachable
  from mainland China). With it, a 26 MB download after four otherwise quiet minutes on kernel #11 ran at 5 MB/s;
  without it the download after the same pause never started;
* cuts off stalled transfers (`--connect-timeout`, `--speed-limit`) and resumes partial files, so a dead downlink
  is an error message ("reboot, then run mu300-update apply right away") instead of a hang;
* stops the data watchdog while it installs, so no redial happens in the middle of the boot_b write.

The full old-user path (installer boot_b with kernel #11, both systems reinstalled, boot image written) then took
40 s, and the board started the new kernel.

### 32a. The offset in init, replaced by every boot image update
A user installed 6.18 with the installer and got "MU300 standalone Linux ... automatically reboots to Android
after 300 seconds": the root filesystem was not found. `boot/init` finds the Linux region at `ROOT_OFFSET`, a number
in the file - our test board's region (27762098176). The installer writes the device's own offset into that
line, but that init lives in the device's ramdisk segment, and the generic segment behind it - what
`mu300-update` puts there for every kernel and boot image update since v2026.09.27, and what the installer adds for
a mainline kernel - brings its own init, which replaces the file, with the default. On every device whose region
is somewhere else, each such boot image went looking at the test board's offset, dropped into standalone mode and
went back to Android: the boot image did not have to be broken for "the update always ends in Android", which is
very likely what the report of section 32 was too. The test board never showed it: its region is the default.

init now finds the region itself, as the installer places it - the first 2 MiB boundary after the last partition
(from sysfs) - and takes the first candidate that holds the mu300root filesystem (ext4 magic and label), the
number in the file only as the last one. Tested with a generic segment whose default was wrong on purpose:
"stage=root-offset found=27762098176 (default 12884901888)", and the board booted. A device left in Android by
this needs one reinstall from a computer (the installer's `update` keeps settings and data); from v2026.09.29 on
every generic segment carries the new init.

Found on the way: the account merge rewrote `/etc/passwd` and friends in place (a reader at first boot could see a
half-written file: `Failed to resolve user 'messagebus'`); it now writes a copy and renames it, and
`mu300-accounts` runs before tmpfiles, sysusers and D-Bus. `rollback` removed `<os>.broken` even when that was the
system still running (only rm's `--preserve-root` stopped it), and `apply`, `rollback` and `clean` could remove
`<os>.old` while it was the running system (an apply or rollback without the reboot in between); all of them now
check whether a directory is the running root (`[ / -ef dir ]`) first.

### 32b. What a check of the other page must leave alone (1.3.4 review)
In 1.3.4 each page's check also refreshes what the other one fetches (`fusion-update`'s `also_refresh`): the System
update page's check refreshes the extension catalog, the Extensions page's check the release index. The review before
the release found what that replaced:

* The release index, while the download directory held its bundle, verified or as the `.part` a download continues.
  With a newer release out in between, `apply` took the bundle's name from the new index and asked for a download, and
  that `download` deleted the verified file; before 1.3.4, `download` then `apply` always installed what was
  downloaded. The refresh now leaves an index whose bundle (or its `.part`) is there, as it leaves one fetched with
  `--source`; the System update page's own check still takes the newest index, and its `download` then drops the
  older bundle as before. A file of another index's bundle does not keep the index.
* The extension download directory: each catalog refresh moved it whole into the new catalog (1.3.3's check removed
  it). A package half downloaded by an interrupted `extension-install` stayed through every later check, also after
  the catalog had moved to a version with another file name, and nothing resumed or removed it; `clean` left it too.
  A refresh now keeps only the packages, whole or as `.part`, whose file names the new catalog still lists (a checked
  package an installation did not get to is downloaded again anyway), and `clean` removes the extension downloads and
  a leftover `extensions.new`.

Both run in `tests/test_fusion_update.py` under busybox ash, with real signatures and a local server; not on hardware.

## ZTE U30 Air

### 33. The same board with a battery

The U30 Air (`ro.product.device` U30Air, firmware `U30Air_SSV1.0.0B14`) is `ums9620_2h10_feimao` like the F50: same
SoC, same 64 GB eMMC and partition layout (partitions end at sector 54218752, so the Linux region is at the same
offset), and its stock kernel is the very source this project builds (Enceka's tree is named after it). Its
`/proc/config.gz` differs from the F50's in 19 symbols, all about the battery and its surroundings: ZTE's "SQC"
charger stack (`sqc_charger`, `sqc_bq2560x`, `sqc_netlink`, `charger_policy_service`, `zte_power_supply`,
`zte_misc`), `SC27XX_PD`, GPIO and LDO LEDs, a SAR sensor (`SAR_PARA` bougain instead of anthurium) and an NFC tag.
Two are built in on the U30 Air (`I2C_CHARDEV`, `I2C_SMBUS`); everything else is a module or a bool that only
changes modules.

The first boot with the F50 modules (one-shot trial) reached switch_root and ran, but the host never saw USB:
`sprd-charger-manager` probed with -517 for good, because the U30 Air's device tree describes the SQC charger
manager, and the F50 build of that module is `charger-manager.c` while `VENDOR_SQC_CHARGER` swaps in
`charger-manager-sqc-comm.c`. The USB PHY and dwc3 wait on the charger/Type-C side, so no gadget.

`kernel/build-u30air.sh` builds the F50 config plus `kernel/u30air.fragment` in a second build directory and keeps
what differs. The Image has to stay the F50 one, so the check is the set of symbols vmlinux exports: `I2C_SMBUS=m`
changed it (the i2c core gains `of_i2c_setup_smbus_alert`), and no U30 Air driver needs it, so it is left out;
`I2C_CHARDEV` is a module. Comparing whole files marks nearly every module as different (build id, symbol table
order), so the comparison is on `.text`, `.rodata`, `.data`, `.modinfo` and `__ksymtab_strings`; that leaves 15
modules. The load order (`boot/module-order-u30air.txt`) is the F50's with the charger block replaced, checked
against every module's `depends=` (the fuel gauge needs the charger manager, which needs the SQC modules and
`charger_policy_service`).

init picks the set: `/etc/mu300-device` (written by the installer into the device segment of the ramdisk, which an
update's generic segment does not replace), else the device tree (`/charger_policy_service` exists only on the U30
Air). The set is used only when `linux-modules/u30air/kernel.release` matches `uname -r`, since a mainline kernel's
generic segment brings its own modules and order but leaves these in place.

With them: 93/93 modules, USB network, the hotspot, Bluetooth, mobile data, `/sys/class/power_supply/battery`
(capacity, status) and the charger's `usb`/`ac` online flags. The battery LED is the charger's own; the others are
`gpio-leds` (`pwr_green`, `net_blue`/`net_red`/`net_green`/`net_white`, `wifi_blue`/`wifi_white`), driven by
`mu300-led`. No `LEDS_TRIGGER_NETDEV` in this kernel, so the Wi-Fi LED follows the hotspot service, not traffic.

### 33a. misc and boot_b were looked up before the eMMC existed

`sdhci-sprd` is one of the vendor modules, so the eMMC appears only once they are loaded (about 10 s in). init looked
for misc and boot_b before that: 20 s of polling for nothing, then `misc-NOT-FOUND` - slot a was never restored by
init, and there was no persistent log (`persist-target dev=none`). It happened on the F50 as well; the trial boots
there were rescued by the bootloader's own counting. The lookup now runs after the modules (misc and boot_b at
10.7 s on both devices), and the reboot timer, which started earlier, reads boot_b from `/run/bootb`.

### 33b. Two devices on one computer

Every device had `192.168.77.1` and the same USB MAC addresses (`02:50:00:00:77:0x`). The subnet now goes with the
kind of device (F50 `.77`, U30 Air `.78`; `mu300-lan-ip`, `lan.conf` still overrides it) and the gadget MACs are
`02:50:<md5 of the serial>:<subnet>:0x`. `mu300-vpn` always keeps the device's own LAN out of the tunnel: a
`vpn.conf` copied from an F50 said `LAN_CIDRS=192.168.77.0/24`, which on a `.78` device would have sent every reply
to its USB and Wi-Fi clients into the tunnel.

### 33c. Mainline on the U30 Air: the USB PHY waited for a Type-C driver that does not exist

The first 6.18 boot on the U30 Air came up completely - systemd, mobile data, the VPN, the hotspot - with no USB at
all: no network, no serial console. Its persistent log said `25310000.ssphy: cannot add phy` and `dwc3: failed to
initialize core`. After LK's dtbo merge the PHY's `extcon` on the F50 is `/extcon-gpio` (`linux,extcon-usb-gpio`,
which mainline has), on the U30 Air `typec@380` - the PMIC's Type-C block, `sprd,sc27xx-typec`, which has no driver
under mainline, so `usb_add_phy_dev()` deferred for ever. Both boards have the VBUS GPIO node: the ssphy driver now
points the property at it when it names the Type-C block. Found with the device's own log, since there was no USB to
look through: init persists it into boot_b, and it was read from Android afterwards (`tools/collect-logs.sh`).

A boot without USB is also a boot you cannot end: it counted as good, so only failing five boots by hand brought
the device back. `build-boot-image.py --trial-guard SECONDS` is for such experiments: init leaves a timer running
past switch_root (from a copy of busybox in `/run`, reached through its working directory, since switch_root deletes
the ramdisk and moves `/run`) that reboots unless `/run/stay` exists by then; with a one-shot trial that is back in
Android. A reading of the PMIC registers through debugfs (`regmap/spi4.0/registers`) during these tests locked up a
CPU for 23 s and panicked the board - the ADI bus does not take a full register sweep.

Two more things that only show with two devices on one computer: every gadget had the USB serial number
`MU300LINUX`, and macOS gave the second device a serial port but no network interface; it is now
`MU300LINUX-<serial number>`. And under mainline `/proc/cmdline` is the kernel's forced command line, without
`androidboot.serialno`: init reads the bootloader's from `/chosen/bootargs` in the device tree.

Under 6.18 and 7.2 the U30 Air has USB, mobile data, the VPN, the hotspot, Bluetooth and its LEDs
(`CONFIG_LEDS_GPIO`). The battery is not reported: its charger and fuel gauge (the SQC stack and `sc27xx-fgu` on
the UMP9620) have no mainline drivers; the charger IC keeps charging on its own defaults. Kernel bundles now name
the devices they run on (`./devices`): mu300-update and the installers do not put a bundle from before this onto a
U30 Air.

### 33d. The U30 Air's battery under mainline

Under 6.18 the PMIC's efuse, ADC and fuel gauge (`sprd,ump9620-efuse/-adc/-fgu`) appeared as platform devices with
no driver: mainline's sc27xx drivers know the SC2731/SC2730 family only. Patches 0004-0006 add UMP9620 from the
values in Unisoc's 5.4 drivers:

- efuse: 64 blocks, read directly from a window at 0x40 once the controller's RTC clock is on and ungated
- ADC: its own scale table and ratios, a battery-voltage detection graph for scale 1, calibration from two efuse
  words per graph (bits 15:4), and a vote for its 26 MHz clock in an AON register (`sprd_adc_pm_reg`) around each
  conversion
- fuel gauge: enable bits at 0x2008/0x2010, the 4200 mV calibration in bits 15:7. `bat-temp` is the NTC's voltage
  on this board, not a temperature (71.2 "degrees" at first): the battery node's `voltage-temp-table` converts it.
  The charger IC has no driver, so the status comes from the battery current. Mainline read a discharge current
  as ~2 billion: `u32 cur - 8192` wraps below zero; the vendor driver casts to s64 first.

The first status fallback asked for the capacity, whose calibration asks for the status: a stack overflow in the
first second of every boot. Five of them in a row put the device back into Android by itself - the fallback did
its job - and the panic was in pstore.

The charger (SGM41511, `ti,bq2560x_chg` on I2C) still has no driver under mainline: it charges on its power-on
defaults and reports nothing; I2C is not even enabled there. Under 5.4 the vendor SQC stack drives it.

### 33e. USB host on the U30 Air, and a trial guard that outlived its trial

Mainline had the gadget side of the dwc3 only: no host stack, no `/sys/bus/usb` at all. With dual-role dwc3, xHCI,
mass storage, HID and the USB network/serial drivers it is a host as well, and it still starts as a gadget (the
dwc3 node has `usb-role-switch` and no default mode: peripheral), so the USB network to a computer comes up as
before. Two things the vendor stack does elsewhere:

- The role. Under 5.4 the PMIC's Type-C block decides; it has no mainline driver, so the role is chosen from
  userspace: dwc3 opens its role switch to it in 7.2, patch `6.18/0007` does it on UMS9620 in 6.18 (a patch 7.2
  does not need goes into `patches/<version>/`). dwc3 tells the PHY about the role through `otg_set_vbus()`, which
  the PHY did not provide: it has an otg structure now (host eye pattern, A-type ID, D+/D- pull-downs).
- The 5 V. `vbus-supply` is the charger's `otg-vbus` regulator, and the charger (SGM41511, part 0010 in REG0B, on
  the I2C controller at 22a0000) has no driver under mainline. `mu300-usb` sets its OTG_CONFIG bit (REG01 bit 5)
  and turns its watchdog off (REG05 5:4), which would otherwise return it to its defaults 40 s after the write,
  boost included. It refuses host mode while REG08 reports power good (a computer or charger on VBUS), and turns
  the boost off at boot: the chip runs on the battery and keeps its registers across a reboot.

A Logitech receiver (HID) and a flash drive (FAT, mounted and read) worked through a USB-C adapter under 6.18 and
7.2. The drive read at ~3 MB/s with or without the PHY's host settings; it is an old stick, not yet compared
elsewhere. HDMI through the same adapter needs DisplayPort alternate mode over USB-C, which this project has on
neither kernel.

Two restarts during these tests, both about 600 s after boot, were not the USB: `mu300-update` keeps the device
segment of whatever image is in boot_b, and boot_b held a `--trial-guard 600` experiment - so every boot restarted
after ten minutes. init now honours a guard only in a trial boot (Linux not the default), and says so.

### 33f. The U30 Air's LEDs: three kinds of wiring, and lights that never went out

Under mainline the network and Wi-Fi lights stayed lit whatever Linux did. Lighting each LED the kernel knew, one
at a time, while someone watched the device, showed where they are:

| light | colour | wired to |
|---|---|---|
| battery | white, red, blue | the PMIC's RGB LED (`sc27xx-bltc`): its *green* channel is white |
| network | blue | GPIO 117 (`net_blue`) |
| network | white | LDO VDDCAMA0 |
| network | red | the PMIC's keypad backlight sink (`keyboard-backlight`) |
| Wi-Fi | white | LDO VDDCAMA1 |
| Wi-Fi | blue | LDO VDDCAMA2 |

The device tree's six other GPIO LEDs (`pwr_green`, `net_red`, `net_green`, `net_white`, `wifi_blue`,
`wifi_white`) light nothing; they come from a ZTE board file shared with other products, and Android never writes
them either. The lights that never went out were the LDO ones: ZTE's `zte_ldo_leds` switches the camera supplies
VDDCAMA0-2 (3.3 V) through `vddcamaN_status`, mainline had no consumer for them, and `regulator_ignore_unused`
kept the bootloader's "on". `leds-zte-ldo` (upstream/port) makes them `zte-ldo0..2` and starts them dark, and
`leds-sc27xx-kpled` (after Unisoc's keypad driver, current mode) brings the red back under its Android name. What
each colour means was read from Android: sampling `/sys/class/leds` with the radio off shows the network LED
cycling red / white / off, and `vddcama0` lit on 5G. mu300-led now follows it (blue on 4G, white on 5G, red
without service); `mobile-data` reads the access technology (`AT+COPS?`) again on every watchdog round, since it
changes under a live connection.

The PMIC's LED also carries the heat alarm (`thermal-guard`, now running on 5.4 too, where it only watches): one
colour at a time, since the white outshines red and blue when they are mixed.

### 33g. The U30 Air's NFC tag

The device tree's `st,st21nfc` at `i2c@2260000` 0x08 is a leftover: nothing answers there. The tag is a Fudan FM11NT08
dual-interface EEPROM at 0x57 on the same bus (I2C bus 2), which answers only while GPIO 190 (ZTE's
`ntag-reset-gpio`, driven by its `fm11tag` module under 5.4) is low; GPIO 127 is its field-detect interrupt. The
memory is NTAG-like: UID and lock bytes, the capability container `e1 10 6d 00` (872 bytes of NDEF), then the NDEF
TLV from 0x10. ZTE's `Fm11ntagService` writes a WSC Wi-Fi record (WPA2-PSK, AES) with the hotspot's name and
password; `mu300-nfc wifi` writes the same bytes (compared page by page against ZTE's: nothing to write).

A phone got nothing from the tag at first, under Linux and under Android alike, although the field-detect interrupt
counted every tap. ZTE's web interface had NFC off (`settings global webserver_nfc_switch_status=0`, the factory
state of this unit); switching it on there once made the tag answer phones from then on, under Linux too, so the
switch is kept in the chip, presumably in its configuration block at 0x3b0 (which also holds the I2C address).
The data area was unchanged by it: reading all 1 KiB with the switch on and off, the only difference is bit 5 of
byte 0x3bf (0x20 set: off), in the configuration block at 0x3b0 that also holds the I2C address (0x57 at 0x3b3).
`mu300-nfc on|off` changes that bit alone. With it on, URLs and text written by `mu300-nfc` reached a phone; a
Wi-Fi record joins Android phones, while iOS reads URL records by itself but does nothing with a WSC record.

### 33i. USB ping is not the Wi-Fi latency baseline

On the 6.18 trial boot, Windows 11's `UsbNcm.sys` on the high-speed (480 Mb/s) gadget link pinged
`192.168.77.1` at 3–7 ms (20 packets, mean 4 ms); the device pinged Windows at
0.924–6.362 ms (20 packets, mean 4.586 ms). The same device pinging its own
`192.168.77.1` was 0.062–0.437 ms (mean 0.280 ms), with no loss in any series.
The gadget NCM transmit aggregation timeout in the 6.18 source is 300 microseconds,
so it cannot by itself explain a consistent 4–5 ms. The extra time lies around
the USB transfer and host path, not the bridge or Linux IP response: simultaneous
`tcpdump` on `usb0` measured just 0.130–0.176 ms from request ingress to reply
egress while Windows reported 3–6 ms RTT. This does **not** establish a common
IP-stack delay that would also explain the phone's 10–15 ms Wi-Fi RTT.

CPU0 deep idle is, however, a demonstrated contributor to USB RTT. At 100 ms
intervals, disabling the 20 ms `cluster-pd` cpuidle state on all CPUs reduced
Windows USB RTT from 4.375 to 2.325 ms (40 packets each); restoring it returned
RTT to 4.475 ms. Disabling that state only on CPU0, where dwc3 and WCN IRQs
actually execute, yielded 2.625 ms; disabling CPU0's shallower `core-sleep-lit`
as well yielded 2.325 ms. At the normal one-second ping interval, CPU0
`cluster-pd` disabled yielded 1–4 ms, mean 2 ms (12 packets). All cpuidle
settings were restored after the tests. Whether this also improves Wi-Fi RTT
needs a phone-side comparison; a previous CPU0-only Wi-Fi test showed no clear
benefit. Permanently disabling deep idle trades standby power for latency and
is not yet a chosen fix.

Removing two misleading SC2355 idle-path log messages (`to free list empty` and
`out of time` between normal TX completions) eliminated those messages in the
live 6.18 driver, but the user's phone ping did not noticeably improve. This is
log-overhead cleanup, not a demonstrated Wi-Fi latency fix. The 6.18 driver
must not be hot-unloaded while hostapd is active: an earlier `wifi down` returned
before hostapd exited, and unloading it then caused a hostapd cfg80211 use-after-free
and a panic. Replace the module file and reboot instead.

A second controlled check disabled `wlan0` RPS temporarily (`04` → `00`), keeping
the hotspot up. The phone reported no meaningful RTT change, so RPS was restored
to `04`; there is no reason to persist that setting. During this check, 20 ICMP
request/reply pairs captured on `wlan0` spent only 0.15–0.33 ms between Linux RX
and Linux TX. As on USB, most measured RTT is outside the Linux IP response path.
At the time, `wlan0` had zero link errors/drops and CPU was mostly idle. The
two media have not been shown to share a single larger bottleneck: CPU0 deep
idle explains about 2 ms of the USB RTT, but the phone did not show a comparable
Wi-Fi gain when it was disabled. Do not attribute the remaining Wi-Fi 10–15 ms
to RPS, flow offload, or the Linux bridge without new evidence.

### 33j. USB NCM short-frame latency, fixed in the 6.18 trial

The gadget NCM function delayed an underfilled NTB for 300 microseconds and
completed it from a soft hrtimer callback. Although the timer value is short,
the actual short-frame path added several milliseconds on this device. The
`0008-usb-ncm-flush-small-frames.patch` trial packages frames of at most 256
bytes immediately, leaving the ordinary aggregation window for larger frames.
It changes neither USB enumeration nor the early DHCP/host-lease recovery path.

On the same Windows USB NCM link, 100 ICMP pings at 100 ms intervals went from
mean 4.42 ms (40-packet pre-change baseline, 2–7 ms) to mean 1.02 ms (100
packets, 0–3 ms), with no loss. The device's cpuidle settings were both back
to their defaults (`state1/disable=0`, `state2/disable=0`) for the patched
measurement. At the standard one-second interval, 20 pings were all at most
3 ms and most were under 1 ms. `iperf3` on the USB link transferred 321 Mbit/s
host-to-device and 342 Mbit/s device-to-host using two streams, with no TCP
retransmits reported in the reverse test. USB came back automatically after
the kernel-only trial boot; no manual replug was needed. The user's Android
default-boot choice and five-failure fallback were restored after validation.

### 33h. A trial guard that outlived its experiment, again

The U30 Air restarted about every ten minutes after coming back from Android (`su -c mu300-linux`). init said
`stage=trial-guard 600s`: the device segment of boot_b still held the guard of an old `--trial-guard 600`
experiment, and `mu300-update` keeps that segment. 33e made init honour a guard only in a trial boot, but a boot
from Android with mu300-linux is exactly that. The generic ramdisk segment, which every update appends behind the
device segment, now carries an empty `etc/mu300-trial-guard` (a later file replaces an earlier one), and an
experiment's guard goes into a segment of its own behind the generic one.

## 2026-10-13: Mobility renewal gaps in the OpenWrt protocol

The existing event monitor was only started for dual-stack contexts. IPv4-only
connections therefore missed in-place address/DNS renewal, while the watchdog
redialled when CGPADDR differed from the kernel address. Both families now use
the same event owner; the watchdog requests renew for an active context and
does not confuse failed AT reads with detach or radio-off. ACT/DETACH/PCO hints
are coalesced without dropping hints during cooldown. Persistent explicit
inactivity still requests netifd recovery after bounded confirmation.

Replacement addresses are installed before old ones are withdrawn; failed
updates retain the previous snapshot for retry. External IPv6 reporting and
finite RA lifetimes remain intact. There is no ModemManager registration
timeout here, so the E5/T551M 45-second change was not copied.

20 focused checks passed, including dash/bash/BusyBox renewal tests; adjacent
IPv6 regressions passed with dash/bash (35 combined checks). No MU300 device
was deployed or tested for this change. See
[implementation and validation](CELLULAR-MOBILITY-20261013.zh-CN.md).

## 2026-10-13：对齐 T551M 发现的 Wi-Fi 接入缺陷

MU300 的 AP/GO RX 同样把网络字节序 h_proto 与主机字节序协议常量直接
比较，导致 IP 组播进入额外复制转发分支。已修正主线共用源码，并补齐
5.4 构建补丁；保留单播 W2W、非 IP、桥接与 IPv6。

PCIe/SDIO 的过期客户端丢弃和组播 LUT 查找日志收敛，上层 TX 错误限速，
队列、credit 和 skb/message 释放路径不变。现有 WCN 事件恢复保留，补上
down 后复查 disabled，避免恢复期间用户关闭 Wi-Fi 仍被重新打开。

34 项 RX/TX/WCN/蜂窝相关测试通过，全部 5.4 Wi-Fi 补丁从原始厂商源码
实际应用成功。未部署 MU300 实机，不能把 T551M 的现场结果当作 MU300
验证。详见 [Wi-Fi 对齐记录](WIFI-FORWARDING-20261013.zh-CN.md)。

## 2026-10-14：公共 eMMC 策略与默认启动提示

旧 V50/AW9523B 门槛改为公共非可移除 eMMC 策略，禁用 runtime/system sleep、
内外 CLK_AUTO，并按 E5 既有路径以刷缓存实现 FUA 持久化。TF/SDIO 保留原策略。
6.18.54 与 7.2.8 的最终 Image/modules 编译通过；新完整策略尚未刷入实机。

看板按保存的启动意图提示临时 OpenWrt，用户确认后设置默认，不立即重启。
启动控制写入加入校验、失败回退和 rearm 互斥。V50 已热更新并正确显示默认 Linux。

V50 当前 p76 的 EXT4 8 GiB 与分区长度一致，旧 #17 宿主 on/active、错误计数 0。
旧 inode 不一致属于元数据版本不一致，不能把 fsck、短时稳定或 runtime PM 关联
当作唯一底层根因。M8 的已确认铃声损坏原因也不能混作 inode 故障证据。
详见 [两仓库报告](DUAL-SIM-BOOT-EMMC-20261014.zh-CN.md)。

后续按用户要求撤销公共 eMMC 运行时常驻和 CLK_AUTO 禁用，恢复原有运行时省电。
系统休眠保护改为专用回调，FUA 兼容保留；构建缓存一并迁移。实机仍运行旧 #17，
本次未刷内核或切换运行时 sysfs 策略。

### 2026-10-14：F50 / V50 共用固件的机型隔离

旧 `install.sh` 会把 V50 当成未识别设备，用户确认后写入 f50 标记；
initramfs 又优先相信该标记。现与桌面安装器对齐 V50/MU3351/ums9620 校验，
启动和运行时均以本机设备树为准。跨机恢复配置在 AT 服务启动前纠正卡槽及映射，
同机型自定义设置与短信/流量/APN 数据保留。网页灯控仍按实际 LED 节点隔离。
V50 更新要求包明确支持，主线包和共用 TF 包检查内置 AW9523B 支持。
详见 [V50 记录](V50-MU3351-20261014.zh-CN.md#f50--v50-共用固件的机型隔离)。
本轮仅修改代码与回归验证，未重新编译、打包或刷机。

## 2026-10-14：六项上游修复的公共适配

按 #199 / #184 / #217 / #190 / #211 / #228 移植权限、TF 检测、升级锁、温控保护、转发结果及内核/打包检查。保留机型边界和现有双卡后端；E5 无相同升级保活链路，因此不引入 MU300 更新器。E5/T551M 原厂虚拟温区同类提前返回问题也纳入公共修正，M8 同步。正常导入树不重复改权限；不预装 Docker，不增加常驻 AT/温控轮询。详见 [范围与验证](UPSTREAM-BACKPORT-20261014.zh-CN.md)。尚未统一构建安装包或部署实机。


## 2026-10-14：eMMC DMA/MMIO 排序与 E5、V50 实机验证

公共 SDHCI 适配器改用有序 MMIO 访问器，修补 ADMA 描述符提交与完成读取之间的排序缺口；保留寄存器特殊处理、HS400 和运行时省电。E5 的修复前块记录存在另一 inode 表的完整内容，E5/V50 旧驱动普通文件测试均曾触发 ADMA 错误，不能仅按断电未刷盘解释。

E5 完成 896 MiB 写入及等量直接读回、3584 次元数据更新、重启后 224 MiB 校验和两遍离线只读 fsck。V50 按用户要求重装现有 8 GiB OpenWrt 分区、重新提取本机固件，完整系统两轮 256 MiB 写读、1024 次元数据更新、重启后 64 MiB 校验通过。两机保持 HS400/200 MHz，错误计数为 0、运行时休眠启用；不把有界测试宣布为所有硬件永久可靠。V50 曾有本次部署漏同步模块导致的 BTF 不匹配，以及旧根目录脱落导致基础程序缺失，已在报告中分别记录。详见 [证据、范围及限制](EMMC-DMA-ORDERING-20261014.zh-CN.md)。未统一构建发行包，T551M/M8 未实机部署本次内核。


2026-10-14 补齐排序修复覆盖：E5/T551M/M8 的三个机型内核入口及公共 Docker/本机交叉编译、MU300/F50/V50/U30 Air 两条主线版本均接入公共适配器；另补入两仓库旧 5.4 补丁链，不带入主线专属 PM/FUA 改动。发布 CI 增加实际访问器 C 编译执行检查。实际 6.18、7.2、原厂 5.4 参考驱动测试通过；尚未逐个重编和升级全部机型，详见同一调查报告的构建覆盖表。

## 2026-11-09：切换频段后残留 ACS 信道列表

参考 [上游 PR #432](https://github.com/dikeckaan/mu300-linux/pull/432)，维护分支也缺少
按当前频段过滤 hostapd chanlist 的步骤：初次设置的 5 GHz 非 DFS 列表会在 LuCI
切换至 2.4 GHz／自动信道后保留，使 ACS 找不到可用信道。现将过滤加入两条
内核发行线共用的 wifi-scripts-no-dfs.patch，并在 rootfs 构建中检查调用已接入。
使用所选频段的实际 wiphy 频率过滤，保留合法项和范围；全部无效则去掉临时
chanlist，让 ACS 在该频段正常选择。原 UCI 配置不覆写；原来的 DFS 回落至
36、频宽保留和法规检查逻辑不变，没有照搬上游不同的 DFS／带宽策略。

另拒绝畸形、多端点或倒序范围。使用真实 OpenWrt 25.12.5 feed 的 wifi-scripts
及假 wiphy 离线生成配置，20 项信道回归通过，涵盖 5g→2g、2g→5g、混合
列表／范围、合法列表、HT40 和原有 VHT80／DFS 行为；stock／SAE 两种补丁
布局兼容测试通过，构建 shell 语法检查通过。结果属于离线验证，未改实机、
未重新编译内核或打发布包。任务日志：
out/build-logs/20261109-045642-wifi-chanlist-regression-90884/command.log。

同日按用户要求，LuCI 共用频率控件屏蔽不支持的 VHT160／HE160／EHT160
及 80+80 选项，保留 20／40／80 与 N／AC／AX。limit-wifi-widths 接入两条
内核共用的构建、插件安装、uci-defaults 和现有 UI 服务，不引入轮询。
不修改 UCI；旧宽度作为隐藏禁用占位保留并在保存时提示改选，避免自动
清空或降档。4 项真实 LuCI 控件、幂等与失败不写入离线回归通过，日志
out/build-logs/20261109-051406-wifi-width-choices-4119/command.log。

## 2026-12-10：运营商换了 IPv4 地址后交回 netifd 重建连接（dikeckaan/mu300-linux#573）

报告者 atopos31 用 F50（dikeckaan 的 5.4 内核发行版）和两张漫游 eSIM，运营商定期（报告者
称每小时）重建 PDN 并换新 IPv4。`mu300cell-v6.sh` 原地换地址后，sipa_eth0 发出数百到上千个
包、收到 0 或 1 个（两次日志为 1170/0 和 353/1）；对方的下行看门狗按 92 到 93 秒没有下行
判定停滞，在换地址后约 114 秒和 78 秒执行 `ifup wan` 才恢复。报告者在本地改为换地址时执行一次
ifup，9 小时内 5 次换地址都在约 3 秒内恢复。Fusion 和 kano 线用同样的原地更新。如果
Fusion 上也会这样停滞（没有实测），由于 Fusion 没有下行看门狗，会一直持续到别的事件
触发重连。

依据是报告者的实测：`refresh_bearer` 发现 CGCONTRDP 的 IPv4 与监视器持有的不同（两者
都非空）时，不做任何修改，记一条日志并返回 2，监视器以状态 2 退出。netifd（25.12.6 的
cbb83a18）把协议进程退出当作链路丢失：先 teardown（`mobile-data down` 清地址、关闭
sipa_eth0、CGACT=0），接口仍是 autostart，于是重新 setup（CGACT=1、CGDATA、打开 sipa_eth0、
地址和路由）。原地更新这几样都不碰，哪一样让下行恢复还不知道。这与
上下文明确失活时已有的恢复路径相同。IPv4 从无到有或消失、只变 DNS、内核丢了同一地址
时仍原地更新；同一地址只换掩码也原地更新（没有新地址，也没见过停滞）。mobile-data 的
watch 发现地址不一致时仍只请求 renew，由监视器判断。同一地址的重建和只有 IPv6 的承载
识别不出来，照旧原地处理，要等下次真实事件记下 CGEV 序列、CGACT 读数和收发计数再看。

AOSP 只能作为框架设计的参照，不能当作原厂行为：旧数据栈 DcController（Android 11，
`onDataStateChanged`）在同一地址族的地址一删一加时清理并重新建立数据连接，地址比较
包括前缀长度；F50 和 U30 Air 的原厂系统是 Android 13，其默认的新数据栈（`DataNetwork.
updateDataNetwork`，`config_force_disable_telephony_new_data_stack` 默认 false）在链路
属性不兼容时只重建 NetworkAgent，不断开数据连接。原厂用的是哪套数据栈、RIL 在网络发起
的变化时做什么，都没有核对。

交回 netifd 时有一个竞争，一并修了：netifd 会把 teardown 或 setup 期间收到的 renew
记下，在 setup 脚本退出时立即向刚启动的监视器发 SIGUSR1；mobile-data 的 watch 在运营商
换地址时正好可能发出 renew。原来 USR1 的 trap 在启动的最后才装，此前收到 USR1 会直接
结束进程，netifd 又当作一次链路丢失。现在 trap 在脚本开头装好，开头那次读取覆盖这次
renew；退出时的清理忽略 USR1，清理不会被打断，退出状态也不变。

同网段换地址的问题随之不再出现：原地先加新地址再删旧地址时，新地址是同网段旧
primary 的 secondary，promote_secondaries 为 0（内核默认值）时会随旧地址一起被删；
现在换地址时 teardown 先清掉全部地址。这一点是按内核行为推断的，没有实测。

没有采用报告者在监视器里异步执行 `/sbin/ifup` 的写法。那样会先原地换地址、向 netifd
报告新地址，然后再整个重建；25.12.6 的 `/sbin/ifup` 还会先 `ubus call network reload`
（顺带应用所有已提交未生效的网络配置），再从 netifd 即将结束的子进程里依次调用 down 和
up，down 会把接口的 autostart 置为否，up 才恢复。

修复提交时的验证只是离线的：`tests/test_cellular_mobility.py` 新增换地址交回 netifd（三组地址，内核
有无旧地址，bash 和 BusyBox ash）、增加 IPv4 或只改掩码或 DNS 仍原地更新、监视器在 CGEV
和 renew 两条路径上以状态 2 退出、启动期间和退出清理时收到 USR1 都不受影响；原来的夹具改成同一地址换掩码
和 DNS，继续覆盖原地更新。换地址的新测试在修复前的脚本上失败 12 项。根因（基带侧 CGDATA 绑定，还是主机侧 sipa 网卡的开关状态）没有在设备上
确认，Fusion 的 6.18 内核上是否同样停滞也没有实测：运营商换地址无法按需触发。

同日晚在 U30 Air 上做了模拟（batch1234 镜像，6.18.67，数据卡 SIM2 中国移动，IPV4V6）。这是从 AP
侧主动制造的重建，不是运营商换地址：

- 经监视器自己的 SIM2 通道发 `AT+SPACTCARD=1;+CGACT=0,1;+CGACT=1,1`（两次）或 `+CGATT=0`、
  `+CGATT=1`（一次），网络每次都给了新 IPv4。之后 sipa_eth8 的发送计数在涨、接收停住，ping 全部
  失败；内核反复报 `sipa 25220000.sipa: errcode is 12`，这是 `sipa_skb_send.c` 上行发送完成时的
  错误，即上行包被 IPA 退回。只有完整 setup（CGACT=1、CGDATA、开网卡）之后，2 到 3 秒恢复。
  所以 6.18 上，上下文在 setup 之外重建后同样会失去数据通路。
- 三次 nr0 上都没有 `+CGEV`，`+CGACT?` 读到 1,0。从 AP 侧造不出 #573 那种“上下文仍激活、地址换了”
  的状态，这次修复判断换地址的分支没有在硬件上触发过。恢复靠的是已有路径：
  - 没有 renew 时，停了约 39 秒和 60 秒，然后有人执行了 `ifup wan`（日志里有 `/sbin/ifup` 的
    network reload 痕迹；代码里只有 mobile-data 的 watch 会 ifup，但它的输出被丢弃，无法直接确认）；
  - 第 8 秒发一次 renew 时，监视器确认失活 6 秒后交回 netifd，第 17 秒恢复。
- 修复后的 `mu300cell-v6.sh` 临时装上：setup、renew（`bearer unchanged`）正常；同样的模拟加 renew
  在第 18 秒恢复，交回 netifd 后 2 秒连上，没有多出一轮 teardown。随后换回原文件，哈希一致。
- 发现 watch 的 stdout 和 stderr 都是 /dev/null：`mu300-post` 的 cellwatch 实例没有
  `procd_set_param stderr 1`，它判断断线、重连的原因都不进日志。

同日晚，报告者在自己的 F50（dikeckaan 的 5.4 发行版）上装了同样的改法（换地址时返回 2，USR1 的 trap
提前装），正好遇到一次真实的运营商换地址，`100.69.113.251` 换成 `10.70.238.111`
（dikeckaan/mu300-linux#573 的评论 7589483638）：

- 当时 `AT+CGACT?` 读到 `+CGACT:1,1`（cid 11 也是 1）。真实重建后上下文显示激活，正是换地址这一
  分支要处理的状态；我们从 AP 侧模拟时读到的未激活与此不同。
- 他先只做 `ip link set sipa_eth0 down/up`，再重新配地址和默认路由：发送从 75695 涨到 75725，
  接收停在 77823，下行没有恢复。
- 随后脚本返回 2，netifd 执行 teardown 和 setup，2 秒后连上。

所以要重做的是基带侧的上下文和数据通路绑定，只开关主机侧网卡不够；原地更新的旧代码遇到这种情况会
一直不通。这是报告者的设备和发行版，不是 Fusion；Fusion 设备上还没遇到过真实的换地址。

## 2026-12-18：升级软件包时，构建容器里跑了它们的 uci-defaults（odhcpd 2026.12.14 暂缓的原因）

fusion-1.3.4 打包时，软件源里的 odhcpd-ipv6only 2026.12.14~f2d9ebda 被暂缓。原因不在 odhcpd 本身，在 MU300 的构建步骤：
`openwrt/build-rootfs.sh` 在构建容器里执行 `apk upgrade`，软件包脚本照常运行。容器的 `/` 就是 OpenWrt 根，
`IPKG_INSTROOT` 为空，于是 OpenWrt 的 `default_postinst` 按“在运行的设备上升级”处理：把被升级包的
`/etc/uci-defaults/*` 逐个 source 一遍，成功后删掉。15_odhcpd 在容器里找不到 `/etc/board.json`，lan 的
protocol 读出来是空的，就写入 `dhcp.lan.dhcpv4/dhcpv6/ra='disabled'` 并删掉自己。90-mu300 不设 dhcpv4，
新装或恢复出厂后 USB 和热点的客户端就拿不到 IPv4 地址。U30 Pro/F50 Pro 的 `u30pro-package.py` 一直用
`--scripts=no` 升级，不受影响。

**证据**（2026-12-18，WSL 构建机）：在 `mu300-openwrt-base:25.12.6` 容器里按 build-rootfs.sh 的顺序重放
（同样的 `apk add`、Aurora、删掉整盘升级包），去掉 odhcpd 暂缓后各做一次升级：脚本开着的、`--scripts=no` 的，
比较两边整个根的清单（路径、链接、文件哈希；/proc、/sys、/dev、/tmp、/run、/var 除外）。重放计划里的 35 个升级包中带
uci-defaults 的有 4 个，差别只有这些：

| | 脚本开着（1.3.4 及以前） | `--scripts=no` |
|---|---|---|
| uci-defaults | 15_odhcpd、30_luci-theme-bootstrap、50_luci-mod-admin-full（属于 luci-mod-network）、00_uhttpd_ubus 在构建里执行并删除 | 4 个都留在镜像里 |
| `/etc/config/dhcp` | 被 15_odhcpd 改写：lan 的 dhcpv4/dhcpv6/ra 为 disabled，加了 odhcpd 节 | 不变（a3ab720d…） |
| `/etc/config/luci` | 加了 themes.Bootstrap* 和 diag 节 | 不变，首次启动时再加 |
| `/etc/config/uhttpd` | luci-base 的升级脚本加上 `ucode_prefix`（`/cgi-bin/luci=…/uhttpd.uc`），提交后重载 uhttpd（容器里因此生成了密钥对），配置被 uci 改写；随后 uhttpd r3 的新配置因“已修改”另存为 `uhttpd.apk-new`（build-rootfs.sh 后面会删掉它和密钥） | uhttpd r3 自带的配置（新密钥默认 P-384），没有 `ucode_prefix`；ubus_prefix 由首次启动的 00_uhttpd_ubus 设置 |

其余文件完全相同：用户和组、alternatives 链接、rc.d 链接都一样。升级时 `PKG_UPGRADE=1`，
`default_postinst` 对 init 脚本只 start，不 enable；这两个容器里的 start 都因为没有 ubus 而失败。

**选法**：升级时关掉软件包脚本，和 `u30pro-package.py` 一致；再补上镜像需要、而脚本原本会做的事：
新版本在 `*.rusers` 里要求的用户（`add_group_and_user`），以及已有的 `package-upgrades.py alternatives`。
没有选“先保存、升级后放回被消耗的 uci-defaults”：放回文件不能撤销脚本已经写进配置的改动，15_odhcpd
在首次启动时看到已有的 `dhcp.odhcpd` 节，只会走迁移分支，dhcpv4 仍然是 disabled；如果连配置一起放回，
uhttpd、LuCI 的结果和关掉脚本相同，只是还留着旧的 uhttpd 配置。`package-upgrades.py record`（两条构建
路径都会调用）现在会检查：被升级包列出的 uci-defaults 不在根里，构建就停下。

构建出的镜像里，34 个升级包的 post-upgrade 脚本除去 OpenWrt 的模板（`add_group_and_user`、`default_postinst`）外，
另有的内容如下：
- LuCI 各包：只在 `IPKG_INSTROOT` 为空时清缓存、重载 rpcd，在容器里没有作用。
- uhttpd-mod-ubus：只在 `IPKG_INSTROOT` 为空时重载 uhttpd。
- luci-base：上表那段 `ucode_prefix`。它判断的是 `PKG_INSTROOT`（上游的笔误，所以总会执行）。uhttpd 的 init 只在有
  `/usr/lib/uhttpd_ucode.so`（uhttpd-mod-ucode）时才用 `ucode_prefix`，镜像没有装这个包，所以新旧镜像的 LuCI 都由 CGI
  `/www/cgi-bin/luci` 提供。官方 25.12.6 根和 Pro 的根同样没有这一项。用户以后自己装 uhttpd-mod-ucode 时，
  要自己加上 `ucode_prefix`，这与官方镜像相同。

所以关掉脚本后需要补做的只有用户和 alternatives。

**LuCI 和 Aurora**：30_luci-theme-bootstrap 在首次启动时没有 `PKG_UPGRADE`。如果 luci.themes.Bootstrap
不存在，它会登记三个 Bootstrap 主题，并把 mediaurlbase 设成 bootstrap。
- 新装或恢复出厂：90-mu300 排在它后面。`first_setup=1` 时会把 mediaurlbase 设回 `/luci-static/aurora`，
  所以最终仍是 Aurora。
- 保留 /etc/config 的更新：以前的镜像都在构建时登记过 Bootstrap，配置里已经有这一节，脚本什么也不改。
- build-rootfs.sh:316 的检查读的是 Aurora 包在 `apk add`（脚本开着）时写入的 mediaurlbase，不受影响。
- 50_luci-mod-admin-full 只在 diag 节不存在时写入，首次启动的结果和构建时相同。
- `apk add` 新装的包（例如 luci-i18n-*、Aurora、dnsmasq-full）仍在构建时运行脚本，这次没有改动。

**镜像检查**：1.3.4 的 MU300 根上，`tests/test_package_upgrades.py` 的 ImageRoot（`MU300_IMAGE_ROOT`）检出
luci-mod-network、luci-theme-bootstrap、uhttpd-mod-ubus 三个包的 uci-defaults 缺失。odhcpd 因为暂缓而没有升级，
所以 15_odhcpd（74127917…）和 dhcp（a3ab720d…）都还在。

**按发布方式构建**（2026-12-18，`build-release.py package --profiles mu300-6.18`，提交 e4baba1f，复用 1.3.4 的内核和模块）：
- 原来的 odhcpd 暂缓去掉后，构建停在 check，计划中只有 odhcpd-ipv6only 一项没有审阅。用这个计划
  `refresh --write` 后重新构建，34 个审阅过的升级全部完成，`record` 的检查也通过了。
- 镜像里 odhcpd-ipv6only 为 2026.12.14~f2d9ebda-r1，15_odhcpd 为 74127917…，dhcp 为 a3ab720d…，
  ImageRoot 两项通过。没有 `.apk-new`，也没有密钥对。
- 与 fusion-1.3.4 的 MU300 根相比，/etc 里只有这些不同：
  - luci（少了 Bootstrap 三项和 diag 节，首次启动时补上；diag 的主机取自 os-release 的 HOME_URL，仍是 openwrt.org）；
  - uhttpd（见上表）；
  - 版本文件；
  - 多出的三个 uci-defaults。

**首次启动**（`tests/test_first_boot_dhcp.py`，x86-64 的 OpenWrt 25.12.6 容器，配置同
test_wifi_client_sharing：config_generate 的网络加上真的 90-mu300，去掉 procd-ujail，软件流量卸载关闭，
因为 WSL 内核没有 flowtable）：board_detect 生成 board.json，`dhcp.lan.dhcpv4=server`，dnsmasq 在 LAN
起来后约 1 到 2 秒得到 `dhcp-range=set:lan,192.168.77.100,192.168.77.249,255.255.255.0,12h`，usb0 上的客户端
拿到 192.168.77.x 的地址。uci-defaults 全部执行完：Bootstrap 已登记，默认主题仍是 Aurora，diag 为 openwrt.org，
uhttpd 的 ubus_prefix 为 /ubus，进程参数里有 `-u /ubus`。对照组在首次启动前，先执行镜像数据库里 odhcpd 的 post-upgrade 脚本（即旧构建步骤做的事）：
结果是 `can't open '/etc/board.json'`、dhcpv4 为 disabled、没有 range、拿不到地址。新旧两个 odhcpd 都是这样，
新版用的镜像在 `docker.io/openwrt/rootfs:x86-64-25.12.6` 上执行 `apk upgrade --scripts=no odhcpd-ipv6only`
得到（localhost/openwrt-rootfs:x86-64-25.12.6-odhcpd-f2d9ebda）。

**odhcpd 2026.12.14 的包测试**：test_wifi_client_sharing（InternetOnly）和 test_u30pro_relay_sharing
（RelayInternetOnly）在旧版 5d7be43f-r1 和新版 f2d9ebda-r1 上都通过（ucode 来自 fusion-1.3.4 的 MU300 根）。
测试在 LAN 经移动数据走 IPv6 时记录 `ip -6 neigh show proxy` 和 `ip -6 route show dev sipa_eth0`：
- sipa_eth0 的路由两版相同：前缀路由、fe80::/64，以及 RA 给的默认路由。
- 旧版把设备自己在 sipa_eth0 上的地址（2001:db8:c::ff:fe00:7703）代理到 br-lan，也就是在主接口上学到地址并做代理。
  新版不再这样，与审阅过的 NDP relay 改动（bec55e1d、fec1f051、9c5b08b0、63de8a74）一致。
- LAN 客户端的地址在两版里都在 sipa_eth0 上代理：哪一个出现在表里，取决于记录时客户端刚用过哪个地址；
  fd66:1126:7956::1 两版都有。

完整测试（快速运行器，WSL，提交 66b5af0b）：根目录 2054 项通过（跳过 52 项），Pro 286 项通过（跳过 10 项），
Pro 发布检查 36 项全部通过。跳过的项中，ImageRoot（需要 `MU300_IMAGE_ROOT`）、wifi 和 relay 的包测试（需要
`MU300_DEVICE_ROOT`）都已在上面单独运行。

以上都是离线结果，还没有在硬件上验证。下一轮 U30 Air 要检查：
- 新装或恢复出厂后，`uci get dhcp.lan.dhcpv4` 为 server；USB（NCM、RNDIS）和热点客户端拿到 192.168.77.x；
  `/etc/uci-defaults` 已清空；LuCI 主题是 Aurora，主题列表里有 Bootstrap；`uci get uhttpd.main.ubus_prefix` 为 /ubus；
  HTTPS 能打开，密钥是设备自己生成的 P-384。
- 保留配置的更新（fusion-update）之后，dhcp、luci、uhttpd 的配置不变。
- 移动数据 IPv6 下，客户端的全局地址能访问外网；对照记录 `ip -6 neigh show proxy` 和
  `ip -6 route show dev sipa_eth0`；客户端 `ping -6` 设备自己的 sipa 地址（新版不再把它代理到 br-lan，
  预计不通，需确认没有实际影响）。

## 2026-12-25：C 库的修复没有改版本号，软件包升级看不到

OpenWrt 25.12.7 修了 musl 的 CVE-2026-107891（`regcomp` 整数溢出，可能越界写堆；OpenWrt 1684a761a3），但包仍叫 `libc 1.2.5-r5`，
和 25.12.6 的一样。它又在 target 软件源里，每个小版本各有一份，所以 25.12.6 的软件源里不会出现它，按版本比较也看不出差别。
fusion-1.3.5 及以前的镜像都是旧库。

**比较**：两个小版本的 `sha256sums` 都用固定的 usign 密钥验过签名。除内核包外，内容不同的只有 7 个包：base-files、dropbear、
dropbearconvert、jool-tools-netfilter、libc、mtd、umbim。mtd 装出来的文件完全相同。`libc.so` 从 `df69305a…` 变成 `2127d58c…`。

**选法**：底包留在 25.12.6，只取 25.12.7 的 libc。换成 25.12.7 的底包，系统会自称 25.12.7，已发布的五个扩展是给 25.12.6 编译的，会被拒绝安装。

**world**：`apk add 文件` 会把 `libc=1.2.5-r5` 换成按校验和锁定。构建装完后把原来的 world 放回去。在 1.3.5 的 MU300 和 U30 Pro 根上
换成新库后试过（arm64 用户态模拟，真实软件源）：
- `apk add nano`、`apk fix`、`apk upgrade libc`、完整的 `apk upgrade` 之后都是新库。只有 `apk upgrade --available` 会换回旧库。
- 五个扩展逐个安装再卸载，都成功，库和 world 不变。
- 更新时 world 不带到新系统，新系统用镜像自己的，用户加的包按名字重装。1.3.5 到新镜像、新镜像到以后带别的 libc 的镜像都试过，
  旧 world 里即使是校验和锁定也不会带过去（`tests/test_user_packages.py`）。

**构建**：用真实的步骤各跑了一遍，MU300 是 `build-rootfs.sh` 容器脚本到升级记录为止的部分，Pro 是 `dependencies()`。两边都是新库，
world 是 `libc=1.2.5-r5`。断网重跑主机步骤，使用已下载的包，正常。ucode、busybox（grep、sed、awk）、apk、dropbear、python3、bash、curl、
dnsmasq 在两个新根里都能运行，没有上机。

**静态程序**：我们自己编译的静态小工具都不含 `regcomp`，只有 `/opt/mu300/bin/busybox` 例外，它仍是旧代码，initramfs 里用的也是它。
我们的脚本只用它的 `timeout`、`sleep`、`usleep`、`ifconfig`、`udhcpd`、`unzip`、`i2c*` 等命令，都不用正则。initramfs 里的 grep、sed、awk 用的是写死的表达式。
Pro 的 `pkill` 也指向它，表达式来自我们的脚本或 root 自己的输入。等工具链升级时一起换。

**dropbear 暂缓**：25.12.7 的 2026.95-r2 会拒绝组或其他人可写的 `/etc/dropbear/authorized_keys`。两版都实际登录过：0600 和 0644 两版都能登录，
0664 和 0666 只有旧版 2025.89-r3 能登录。关掉了密码登录的用户更新后会进不去 SSH。要先让更新过程改好这个权限，才能换新版。
新版还会多生成一把 ECDSA 主机密钥。它修的 ECDSA 计时泄露（CVE-2026-146431）与现在的版本无关，2025.89-r3 没有编译 ECDSA。
