# Fusion generic payload format 3

A native device release has one `desktop/manifest.json` and one
`desktop/release.json`. The manifest retains the format 2 fields `kernel`,
`magisk`, `magisk_layout`, and `desktop`. The two checksum namespaces must
cover every archive file except the manifest itself. The layout maps logical
payload names to archive members; the historical name `magisk_layout` is
kept for the staging worker. Installation is through OpenWrt Installer.

| Manifest field | Format 3 value |
| --- | --- |
| `format` | `3` |
| `boot_payload` | `{"format":1,"path":"payload/boot-components.bin"}` |
| `magisk_layout["boot-components.bin"]` | `payload/boot-components.bin` |
| `magisk["payload/boot-components.bin"]` | Lowercase SHA-256 of the complete boot components |
| `platform`, `product` | MU300 defaults when absent. Pro uses `platform="u30pro"` with `product="u30pro"` or `"f50pro"`. |

The checksum maps include the generic boot codec, device payload collector,
model table, root filesystem, maintenance tools, and installation scripts.
`desktop/release.json` binds the package to the exact source commit, profile
and running kernel release. The archive carries one `mu300-openwrt.tar.gz`.
Release assembly rejects an Android userspace subset or device-specific
WCN/AIC and modem files in that root filesystem.

## Boot components

`boot-components.bin` starts with the eight bytes `4d 55 33 42 4f 4f 54 01`.
The next eight bytes are the little-endian unsigned 32-bit lengths of the
kernel and the generic ramdisk, in that order. Exactly those two byte strings
follow. The kernel is already wrapped for its platform. The ramdisk is Linux
newc CPIO in a legacy LZ4 frame. The complete components must fit before the
48 MiB persistent diagnostics boundary once bound to each device.

The installer verifies the stock Android slot, boot header, AVB extent,
target partition geometry and private staging. It builds the Linux boot in
its transaction, using the target's boot-control record and, on MU300, its
Android modem runtime. The Pro adapter binds the target's Android containers
and DTB, then validates the Linux-slot outputs. The generated `boot-linux.img`,
private checksums and target files stay in the installation transaction.

Legacy layouts still use their existing validators and prebuilt boot member.
A prepared format 3 transaction requires the same payload, serial, storage
identity, slot and Android build/stock boot fingerprints. An interrupted
reinstall with a verified OpenWrt root write can resume at boot completion.
Incomplete or ambiguous writes need the original recovery record or an
explicit fresh reinstall.

## Universal archive

The outer archive has `fusion-bundle.json` format 2 and stores every file of the
three installers once, under `components/<sha256>`
(`installer/backend/fusion_components.py`, shipped next to the entry as
`fusion_components.py`). For each product the catalog lists its installer files
(path, component, mode) and its root filesystem archive as ordered parts: a gzip
header, deflate data for the tar members every image shares, for those the
platform's products share and for the product's own, the deflated tar end, and
the product's gzip trailer. Each deflate part ends at a full flush, so joining the
parts byte for byte gives one ordinary gzip stream; nothing is recompressed on
the installing computer. `tools/rootfs-archive.py` writes every image's archive
in one canonical tar form (member names, one member time per build, order), so a
file that is the same in two images is the same member. The bundler rewrites the
two records of the archive hash (`payload/payload.sha256`,
`desktop/manifest.json`), then composes every product from the written bundle and
verifies it again as a release.

Windows and Apple Silicon macOS have native entry points at the outer root.
Android can import the outer ZIP using the accompanying OpenWrt Tools APK. The
backend (`universal.py`) verifies the components of exactly one product, chosen
by the authorized Android device, composes its installer and binds the selection
to the device's serial. Linux also has a command-line entry.

The portable edition records `installer_set: "portable"` and an empty
`adb` map. It carries `Fusion-Install.py` and `Start-Fusion.cmd`, uses the
host's ADB, composes the selected model's installer the same way and launches
its `OpenWrt-Installer.py`.

Fusion format 3 is the install/reinstall baseline. The existing per-platform
OTA code remains available for its existing package formats. The format 3
installation UI directs users to reinstall when they select a legacy update
operation.
