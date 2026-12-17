# Tests

Cellular registration recovery: `python3 -m unittest discover -s tests -p 'test_registration*.py'`.
With OpenWrt ucode modules available, run `ucode tests/network_recovery.uc`.
Run `sh tests/network-recovery-runtime.sh` only in an isolated OpenWrt container;
it starts its own ubusd. See [the stock adaptation checklist](../docs/NEW-DEVICE-STOCK-ADAPTATION.zh-CN.md).

```sh
python3 -m unittest discover -s tests            # everything this machine can run
MU300_TEST_SHELLS="busybox sh" python3 -m unittest discover -s tests   # one shell only
powershell -File tests\installer.Tests.ps1        # Windows: install.ps1's functions
```

CI runs tests on Ubuntu, macOS and Windows (`.github/workflows/tests.yml`).
The boot-image tests need the `lz4` command or Python module. Linux device
fixtures also use Bash, dash, BusyBox, the OpenWrt `ucode` interpreter,
GCC/Clang with their sanitizer runtimes, and Node for LuCI tests.

A test whose tool, path or runtime this machine lacks skips itself, and the
reason names it: `helpers.requires('ucode', '/proc/uptime', why=...)` on a test
or class, `helpers.skip_missing(self, ...)` inside a shared fixture helper.
`'linux'` stands for the device's Linux userland (procfs, flock, BusyBox or GNU
tools), which macOS lacks; `'root'` for UID 0. `tools/build-test-ucode.sh PREFIX`
builds the ucode, ubus and uci of the OpenWrt 25.12.6 image for the host; CI puts
it on `PATH` with `MU300_TEST_UBUSD`/`MU300_TEST_UBUS`. CI runs the tests marked
`requires('root', ...)` (the modem daemon, the registration cache) in a step of their own:

```sh
python3 tools/run-tests.py                       # both suites; root-only tests skip
sudo env "PATH=$PATH" "MU300_TEST_UBUSD=$MU300_TEST_UBUSD" "MU300_TEST_UBUS=$MU300_TEST_UBUS" \
  python3 tools/run-tests.py --root                # only the root-only tests
```

The Linux filesystem tests apply OTA fixtures with real Unix owners and extended
attributes. On a host that automatically labels temporary files with SELinux,
use the temporary ext4 runner. It requires Linux user namespaces, `unshare`,
`mkfs.ext4`, `fuse2fs` and `fusermount3`. It exercises root ownership inside the
namespace without changing the host's SELinux settings. The firmware runner
uses it for OTA transactions and simulated modem services, whose ownership
checks require UID 0. Other tests use the ordinary host filesystem.

```sh
python3.13 tests/run-linux-tests.py
OPENWRT_MU300_SOURCE="$PWD" sh tests/run-openwrt-fixtures.sh \
  python3.13 -m unittest discover -s installer/tests
```

Set `MU300_TEST_KERNEL_SOURCE` to the prepared source tree for the battery
test of probe and resume ordering. The hardware-independent IRQ helper test uses
the tracked patch when that variable is unset.

| file | what |
|---|---|
| `test_static.py` | every script parses under each shell that runs it; device programs are executable; rules from past bugs (no double quotes in `install.ps1`'s device commands, ASCII-only PowerShell, init looks for partitions after the modules) |
| `test_i18n.py` | `tools/i18n.sh`: every translation with every placeholder, arguments passed through untouched, answers in all three languages |
| `test_device_scripts.py` | `mu300-device`, `mu300-lan-ip`, `mu300-led` (both devices, 4G/5G, the timeout, the siren, the 5.4 LDO switches), `thermal-guard` (the heat alarm), `mu300-nfc` (a fake NFC tag: ZTE's own Wi-Fi record byte for byte, URLs, text, what `sync` leaves alone; on the M3 nothing reaches the reset line or the bus, and the web page hides NFC there), `mu300-ttl` (stub `nft`), `mu300-wifi-band`, `mu300-buttons`, `mu300-usb` (a fake charger: never 5 V against a supply) |
| `test_installer.py` | which adb device the installers take: they ask whenever it is not the only one and an F50/U30 Air |
| `test_vpn.py` | `mu300-vpn`: VLESS URI parsing, JSON, which networks stay out of the tunnel, the sing-box config |
| `test_update.py` | `mu300-update`: release files per system and kernel, boot image byte helpers, whether a kernel bundle may go onto this device |
| `test_boot_image.py` | `boot/build-boot-image.py`: the generic ramdisk, the U30 Air's modules and order |
| `installer.Tests.ps1` | `install.ps1`: `T` with every translation, `NormalizeAnswer`, `Gib` |

The device scripts run under dash (Ubuntu's `/bin/sh`), bash and busybox ash (OpenWrt); every shell test runs under
each of them that is installed. Commands that touch the device (`nft`, `ip`, `id`, `sing-box`) are stubs, and the
scripts read a fake `/` through `MU300_SYSROOT`, `MU300_DISK` and friends; `mu300-update` and `mu300-vpn` are sourced
with `MU300_LIB=1`, which defines their functions and runs nothing.
