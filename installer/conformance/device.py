"""The fake device of a scenario: device.json for the fake adb (installer/engine/internal/fakedev) and its
root/ tree, a phone like the U30 Air at the storage level.

root/ holds a sparse image of the whole eMMC with both GPT copies, a sparse file per partition with
deterministic contents at the start of the ones the installers read, the sysfs block tree (partition
numbers, starts, sizes, PARTNAME, the eMMC CID and type), /proc/mounts and a boot id. The partition
table is the U30 Air's (names, starts and sizes as the stock firmware lays them out); every identifier
(CID, serial, GUIDs, boot id) is synthetic.
"""
import hashlib
import json
import os
import shutil
from pathlib import Path
import re
import struct
import uuid
import zlib

SECTOR = 512
DISK_SECTORS = 60424192
FIRST_USABLE, LAST_USABLE = 34, 60420095
BASIC_DATA = uuid.UUID('ebd0a0a2-b9e5-4433-87c0-68b6b72699c7')
LINUX_DATA = uuid.UUID('0fc63daf-8483-4772-8e79-3d69d8477de4')
NAMESPACE = uuid.UUID('5f0e2c1a-3c3e-4a52-9a43-6d7530305f43')  # synthetic GUIDs of the fake devices

# (name, first sector, sectors) of the U30 Air's GPT before userdata, in table order
U30AIR = [
    ('prodnv', 2048, 131072), ('miscdata', 133120, 2048), ('misc', 135168, 2048),
    ('trustos_a', 137216, 12288), ('trustos_b', 149504, 12288), ('sml_a', 161792, 2048), ('sml_b', 163840, 2048),
    ('uboot_a', 165888, 10240), ('uboot_b', 176128, 10240), ('uboot_log', 186368, 32768),
    ('logo_a', 219136, 40960), ('logo_b', 260096, 40960), ('fbootlogo', 301056, 16384),
    ('nr_fixnv1_a', 317440, 102400), ('nr_fixnv1_b', 419840, 102400), ('nr_fixnv2_a', 522240, 102400),
    ('nr_fixnv2_b', 624640, 102400), ('nr_runtimenv1', 727040, 112640), ('nr_runtimenv2', 839680, 112640),
    ('persist', 952320, 4096), ('ztecfg', 956416, 16384), ('ztepersist', 972800, 65536),
    ('nr_modem_a', 1038336, 102400), ('nr_modem_b', 1140736, 102400), ('nr_deltanv_a', 1243136, 2048),
    ('nr_deltanv_b', 1245184, 2048), ('nr_phy_a', 1247232, 102400), ('nr_phy_b', 1349632, 102400),
    ('pm_sys_a', 1452032, 2048), ('pm_sys_b', 1454080, 2048), ('ch_sys_a', 1456128, 32768),
    ('ch_sys_b', 1488896, 32768), ('teecfg_a', 1521664, 2048), ('teecfg_b', 1523712, 2048),
    ('hypervsior_a', 1525760, 20480), ('hypervsior_b', 1546240, 20480), ('boot_a', 1566720, 131072),
    ('boot_b', 1697792, 131072), ('vendor_boot_a', 1828864, 204800), ('vendor_boot_b', 2033664, 204800),
    ('init_boot_a', 2238464, 16384), ('init_boot_b', 2254848, 16384), ('dtb_a', 2271232, 16384),
    ('dtb_b', 2287616, 16384), ('dtbo_a', 2304000, 16384), ('dtbo_b', 2320384, 16384),
    ('super', 2336768, 4194304), ('cache', 6531072, 131072), ('blackbox', 6662144, 1024000),
    ('vbmeta_a', 7686144, 2048), ('vbmeta_b', 7688192, 2048), ('metadata', 7690240, 131072),
    ('sysdumpdb', 7821312, 20480), ('fulldumpdb', 7841792, 4194304), ('vbmeta_system_a', 12036096, 2048),
    ('vbmeta_system_b', 12038144, 2048), ('vbmeta_vendor_a', 12040192, 2048), ('vbmeta_vendor_b', 12042240, 2048),
    ('vbmeta_system_ext_a', 12044288, 2048), ('vbmeta_system_ext_b', 12046336, 2048),
    ('vbmeta_product_a', 12048384, 2048), ('vbmeta_product_b', 12050432, 2048), ('vbmeta_odm_a', 12052480, 2048),
    ('vbmeta_odm_b', 12054528, 2048), ('avbmeta_rs_a', 12056576, 2048), ('avbmeta_rs_b', 12058624, 2048),
    ('common_rs1_a', 12060672, 16384), ('common_rs1_b', 12077056, 16384), ('common_rs2_a', 12093440, 32768),
    ('common_rs2_b', 12126208, 32768), ('ise_a', 12158976, 8192), ('ise_b', 12167168, 8192),
    ('isedata', 12175360, 69632), ('calinv', 12244992, 30720),
]
USERDATA_START = 12275712
LAYOUTS = {
    # userdata fills the disk: installing needs the online shrink
    'stock': [('userdata', USERDATA_START, LAST_USABLE + 1 - USERDATA_START)],
    # 4 GiB of the disk unallocated behind userdata
    'gap-4g': [('userdata', USERDATA_START, 39747584)],
    # an installation in a 4 GiB partition behind userdata
    'installed': [('userdata', USERDATA_START, 39747584), ('mu300root', 52023296, 8388608)],
    # the same partition with 1 GiB unallocated between userdata and it (an installation into free space)
    'installed-gap': [('userdata', USERDATA_START, 39747584 - 2097152), ('mu300root', 52023296, 8388608)],
    # a third-party installation in its own 4 GiB GPT entry behind userdata (INSTALLER-MIGRATION 7.6)
    'third-party-part': [('userdata', USERDATA_START, 39747584), ('linux', 52023296, 8388608)],
}
# The boot chain an installer synchronizes from Android's slot into the Linux slot (android-bootchain.sh).
BOOTCHAIN = ('uboot', 'sml', 'teecfg', 'trustos', 'vbmeta')
# The partitions whose first bytes the installers read or back up get deterministic contents there.
CONTENT = ('misc', 'boot_a', 'boot_b', 'uboot_a', 'uboot_b', 'sml_a', 'sml_b', 'teecfg_a', 'teecfg_b',
           'trustos_a', 'trustos_b', 'vbmeta_a', 'vbmeta_b', 'metadata')
SYSFS_HOST = 'devices/platform/soc/soc:ap-apb/71400000.sdio/mmc_host/mmc0/mmc0:0001'
SD_HOST = 'devices/platform/soc/soc:ap-apb/71100000.sdio/mmc_host/mmc1/mmc1:aaaa'
# A TF card's nodes are regular files here, not block devices: the installers' `-b` tests of the card
# become `-e` tests (the trace keeps the original command).
TF_RULES = [
    {'re': r'cards=""; for p in /sys/class/block/mmcblk\*;', 'exec': True, 'label': 'tf-scan',
     'replace': [['[ -b /dev/block/"${1}p1" ]', '[ -e /dev/block/"${1}p1" ]'],
                 ['[ -b /dev/block/"$1" ]', '[ -e /dev/block/"$1" ]']]},
    {'re': r'^if \[ -b /dev/block/mmcblk1p1 \]', 'exec': True, 'label': 'tf-detect', 'replace': [['[ -b ', '[ -e ']]},
]
PROFILES = {
    # ro.product.model, ro.product.device, ro.board.platform, the model field of `adb devices -l`
    'u30air': ('U30 Air', 'U30Air', 'ums9620', 'U30_Air'),
    'f50': ('F50', 'MU300', 'ums9620', 'F50'),
    'v50': ('V50', 'MU3351', 'ums9620', 'V50'),
    'm3': ('MU5352', 'MU5352', 'ums9620', 'MU5352'),
    'u30pro': ('U30 Pro', 'MU5358', 'ums9632', 'U30_Pro'),
    'f50pro': ('F50 Pro', 'MU3356', 'ums9632', 'F50_Pro'),
    'unknown': ('Pixel 9', 'tokay', 'ums9620', 'Pixel_9'),
}
DEFAULT_RULES = [
    {'re': r'^id -u$', 'root': True, 'out': '0\n', 'label': 'root-uid'},
    {'re': r'^id -u$', 'out': '2000\n', 'label': 'shell-uid'},
    {'re': r'^command -v su >/dev/null 2>&1; echo \$\?$', 'out': '0\n', 'label': 'su-present'},
    {'re': r'^su -c id$', 'out': 'uid=0(root) gid=0(root) context=u:r:magisk:s0\n', 'label': 'su-id'},
    {'re': r'^settings get secure user_setup_complete$', 'out': '1\n', 'label': 'setup-complete'},
    # The vendor import reads Android's own vendor files; the stand-in of the device directory runs instead.
    {'re': r'^set -eu; umask 077; stage=\S+; mkdir "\$stage/vendor"', 'exec': True, 'label': 'vendor-stand-in',
     'replace': [['sh "$stage/mu300-vendor-from-device.sh"', 'sh "{{DIR}}/files/vendor-stand-in.sh"']]},
]


def xorshift(seed, size):
    """The same generator as installer/engine/vectors/generate.py."""
    x = seed & 0xffffffff or 1
    out = bytearray(size)
    for i in range(size):
        x ^= (x << 13) & 0xffffffff
        x ^= x >> 17
        x ^= (x << 5) & 0xffffffff
        out[i] = x & 0xff
    return bytes(out)


def seed_of(text):
    return int.from_bytes(hashlib.sha256(text.encode()).digest()[:4], 'little')


def guid(text):
    return uuid.uuid5(NAMESPACE, text)


def f2fs_superblocks(blocks, serial):
    """The first 8 KiB of an F2FS volume of BLOCKS 4 KiB blocks: both superblock copies (at 1 KiB and
    5 KiB), 4 KiB blocks, 512-block segments, one segment per section, no superblock checksum."""
    sb = bytearray(3072)
    struct.pack_into('<IHHIIIIIII', sb, 0, 0xf2f52010, 1, 16, 9, 3, 12, 9, 1, 1, 0)
    struct.pack_into('<Q', sb, 36, blocks)
    sb[108:124] = guid(serial + '/f2fs').bytes
    head = bytearray(8192)
    head[1024:4096] = sb
    head[5120:8192] = sb
    return bytes(head)


def gpt(partitions, serial, linux=('mu300root',)):
    """The primary (LBA 0-33) and backup (the last 33 sectors) GPT of PARTITIONS; the LINUX ones are Linux
    filesystem entries."""
    entries = bytearray(128 * 128)
    for index, (name, first, size) in enumerate(partitions):
        kind = LINUX_DATA if name in linux else BASIC_DATA
        struct.pack_into('<16s16sQQQ72s', entries, index * 128, kind.bytes_le, guid(serial + '/' + name).bytes_le,
                         first, first + size - 1, 0, name.encode('utf-16-le'))
    entries_crc = zlib.crc32(entries)

    def header(current, backup, table):
        fields = struct.pack('<8sIIIIQQQQ16sQIII', b'EFI PART', 0x10000, 92, 0, 0, current, backup, FIRST_USABLE,
                             LAST_USABLE, guid(serial + '/disk').bytes_le, table, 128, 128, entries_crc)
        fields = fields[:16] + struct.pack('<I', zlib.crc32(fields)) + fields[20:]
        return fields + bytes(SECTOR - len(fields))

    mbr = bytearray(SECTOR)
    struct.pack_into('<B3sB3sII', mbr, 446, 0, b'\x00\x02\x00', 0xee, b'\xff\xff\xff', 1,
                     min(DISK_SECTORS - 1, 0xffffffff))
    mbr[510:512] = b'\x55\xaa'
    first = bytes(mbr) + header(1, DISK_SECTORS - 1, 2) + bytes(entries)
    last = bytes(entries) + header(DISK_SECTORS - 1, 1, DISK_SECTORS - 33)
    return first, last


def sparse(path, size, head=b''):
    """A file of SIZE bytes starting with HEAD; runs of zero MiB stay holes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('wb') as stream:
        block = 1 << 20
        for at in range(0, len(head), block):
            chunk = head[at:at + block]
            if chunk.count(0) != len(chunk):
                stream.seek(at)
                stream.write(chunk)
        stream.truncate(size)


_GENERATOR = None


def generator():
    """installer/engine/vectors/generate.py's helpers (boot v4 images, the reference codec)."""
    global _GENERATOR
    if _GENERATOR is None:
        import runpy
        _GENERATOR = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'engine/vectors/generate.py'))
    return _GENERATOR


def stock_boot(split=False):
    """The stock Android boot image of both slots: the 64 MiB boot v4 the boot codec's vectors use as their
    generic template (installer/engine/vectors/generate.py image_fixtures). SPLIT (U30 Pro / F50 Pro): the
    kernel only, Android's generic ramdisk being in init_boot."""
    g = generator()
    ram = b'' if split else g['BOOT']['overlay']({'init': (b'android init' + bytes([10]), 0o100755)})
    return g['android_v4'](64 << 20, g['xorshift'](31, 20000), ram)


NATIVE_PROFILES = ('u30pro', 'f50pro')


def native_container(name, size):
    """A U30 Pro / F50 Pro (UMS9632) partition of the Android boot route besides boot, filling SIZE bytes
    (installer/engine/vectors/generate.py's v4 builders): vendor_boot with Android's vendor ramdisk, a DTB
    and the slot's bootconfig; init_boot with Android's generic ramdisk and no kernel; dtbo overlay bytes."""
    g = generator()
    slot = name[-1]
    if name.startswith('vendor_boot_'):
        ram = g['BOOT']['overlay']({'first_stage_ramdisk/fstab.ums9632': (b'# vendor fstab' + bytes([10]), 0o100644)})
        return g['vendor_v4'](size, ram, config=b'androidboot.slot_suffix=_' + slot.encode() + bytes([10]))
    if name.startswith('init_boot_'):
        return g['android_v4'](size, b'', g['BOOT']['overlay']({'init': (b'android init' + bytes([10]), 0o100755)}),
                               cmdline=b'')
    return xorshift(seed_of('dtbo/' + slot), 64 << 10)


def linux_boot(mode):
    """The Linux boot an installation leaves in the other slot, as a temporary boot reads it: a 64 MiB boot v4
    whose command line is loglevel=5, its ramdisk the stock archive followed by the desktop segment (the
    desktop init, which sources the storage library, and the root MODE). MODE "upstream" is upstream MU300's
    segment instead (its init with is_mu300root() and find_root_offset(), the device's boot-control records,
    no root mode); "part+upstream-init" a desktop segment whose init keeps upstream's two functions and
    which has the boot-control records, as this project's real boots do (INSTALLER-MIGRATION 6.3)."""
    g = generator()
    nl = chr(10)
    functions = ['is_mu300root() { :; }', 'find_root_offset() { :; }']
    records = {'etc/misc-bc-slot-a.bin': (b'BCAB-a' + bytes(26), 0o100644),
               'etc/misc-bc-slot-b.bin': (b'BCAB-b' + bytes(26), 0o100644)}
    if mode.startswith('third-party:'):
        # a third-party port of the same lineage (OpenF50's shape): its own init, finding its root by LABEL
        label = mode.split(':', 1)[1]
        init = nl.join(['#!/bin/sh', '# conformance stand-in for a third-party port\'s init',
                        'is_' + label + '() { :; }', 'find_root_offset() { :; }', 'exec /sbin/init', ''])
        segment = {'init': (init.encode(), 0o100755), 'etc/port-device': (b'f50' + bytes([10]), 0o100644), **records}
    elif mode == 'upstream':
        init = nl.join(['#!/bin/sh', '# conformance stand-in for upstream MU300 init', *functions,
                        'exec /sbin/init', ''])
        segment = {'init': (init.encode(), 0o100755), 'etc/mu300-device': (b'mu300' + bytes([10]), 0o100644),
                   **records}
    else:
        extra = []
        if mode == 'part+upstream-init':
            mode, extra = 'part', functions
        init = nl.join(['#!/bin/sh', '# conformance stand-in for the desktop init', *extra,
                        '. /etc/mu300-desktop-storage.sh', 'DESKTOP_MODE=$(cat /etc/mu300-desktop-root-mode)',
                        'exec /sbin/init', ''])
        segment = {'init': (init.encode(), 0o100755), 'etc/mu300-desktop-root-mode': ((mode + nl).encode(), 0o100644),
                   'etc/mu300-desktop-storage.sh': (b'desktop_storage_start() { :; }' + bytes([10]), 0o100644)}
        if extra:
            segment.update(records)
    ram = g['BOOT']['overlay']({'init': (b'android init' + bytes([10]), 0o100755)}) + g['BOOT']['overlay'](segment)
    return g['android_v4'](64 << 20, g['xorshift'](32, 20000), ram, cmdline=b'loglevel=5')


def mu5358_images(size):
    """What dikeckaan/mu5358-linux's installer leaves in the Linux slot of a U30 Pro (its bootimg_put, 2026-11-03):
    boot with another kernel behind the stock header, without a ramdisk or a command line of its own, and
    init_boot (SIZE bytes) with its own ramdisk, whose init runs in the busybox under /mu."""
    g = generator()
    nl = chr(10)
    init = nl.join(['#!/mu/busybox sh', '# conformance stand-in for mu5358-linux\'s init',
                    'has_label() { [ "$1" = mu5358root ]; }', 'exec /mu/busybox switch_root /mnt /sbin/init', ''])
    ram = g['BOOT']['overlay']({'init': (init.encode(), 0o100755), 'mu/busybox': (b'busybox stand-in' + bytes([10]), 0o100755)})
    return (g['android_v4'](64 << 20, g['xorshift'](33, 20000), b''),
            g['android_v4'](size, b'', ram, cmdline=b''))


def ext4_head(label, sectors):
    """The first 2 KiB of an ext4 of SECTORS with 4 KiB blocks and LABEL: zeros, then its superblock."""
    sb = bytearray(1024)
    struct.pack_into('<I', sb, 4, sectors * SECTOR // 4096)
    struct.pack_into('<I', sb, 24, 2)
    sb[56:58] = bytes.fromhex('53ef')
    sb[120:120 + len(label)] = label.encode()
    return bytes(1024) + bytes(sb)


# Stands in for mu300-vendor-from-device.sh, which copies Android's own vendor files: the Android runtime the
# generic boot needs (installer/backend/device_payload.checked_archive), with fixed contents.
VENDOR_STAND_IN = chr(10).join([
    '#!/bin/sh',
    '# conformance stand-in for mu300-vendor-from-device.sh',
    'set -eu',
    '# U30 Pro / F50 Pro: the hardware inputs only (modem XMLs, the modem partition map, AIC8800 firmware)',
    'if [ "${MU300_PLATFORM:-}" = u30pro ]; then',
    '    v="$1/opt/mu300/vendor/u30pro"',
    '    mkdir -p "$v/modem" "$v/firmware/aic8800" "$1/etc/mu300"',
    '    echo u30pro > "$1/etc/mu300/platform"',
    '    for name in modem_cp_info.xml modem_sp_info.xml modem_ch_info.xml; do',
    '        echo "<modem name=\\"$name\\"/>" > "$v/modem/$name"',
    '    done',
    '    awk \'NF >= 1 { print $1 "\\t/dev/block/by-name/" $1 }\' "${MU300_PAYLOAD_DIR:?}/u30pro-map.tsv" > "$v/modem/map.tsv"',
    '    for name in aic_powerlimit_8800d80x2.txt fmacfw_8800d80x2.bin lmacfw_rf_8800d80x2.bin; do',
    '        echo "$name stand-in" > "$v/firmware/aic8800/$name"',
    '    done',
    '    find "$1" -exec touch -h -d @0 {} +',
    '    exit 0',
    'fi',
    'android="$1/opt/mu300/android"',
    'mkdir -p "$android/vendor/bin" "$android/apex/com.android.runtime/bin" "$android/linkerconfig" '
    '"$android/dev-properties"',
    'echo "modem_control stand-in" > "$android/vendor/bin/modem_control"',
    'echo "linker64 stand-in" > "$android/apex/com.android.runtime/bin/linker64"',
    'echo "dir.system = /system/bin" > "$android/linkerconfig/ld.config.txt"',
    'echo "ro.conformance=1" > "$android/dev-properties/u:object_r:default_prop:s0"',
    'chmod 755 "$android/vendor/bin/modem_control" "$android/apex/com.android.runtime/bin/linker64"',
    'find "$1" -exec touch -h -d @0 {} +',
    ''])


# Stand-ins for the device scripts that build the ext4 image through a loop device and write it into
# the partition: the same checks of their inputs, an image of the right size, no gigabytes written.
IMAGE_STAND_IN = chr(10).join([
    '#!/bin/sh',
    '# conformance stand-in for android-image.sh',
    'set -eu',
    'P=${MU300_PAYLOAD_DIR:?}; T=${MU300_INSTALL_TMP:?}',
    '. "$P/desktop-settings.env"',
    "case \"$IMAGE_MIB\" in ''|*[!0-9]*) exit 1 ;; esac",
    '[ "$IMAGE_MIB" -ge 2048 ]',
    'image=$T/openwrt.ext4.new',
    "[ ! -e \"$image\" ] || { echo 'unfinished image exists; inspect it before retrying' >&2; exit 1; }",
    'truncate -s "$((IMAGE_MIB * 1048576))" "$image"',
    'echo "conformance image $DESKTOP_MODE $KERNEL" | dd of="$image" conv=notrunc 2>/dev/null',
    # the extension packages the installation chose, copied and checked as android-image.sh and configure.sh
    # do; the image's pending folder is kept on the device for the harness (go.image_extensions)
    'if [ -s "$P/extensions.sha256" ]; then',
    '    pending=/data/local/tmp/conformance-image/etc/mu300/extensions/pending',
    '    mkdir -p "$pending"',
    '    (cd "$P/extensions" && sha256sum -c "$P/extensions.sha256" >/dev/null)',
    '    while read -r sum name; do cp "$P/extensions/$name" "$pending/$name"; done < "$P/extensions.sha256"',
    '    (cd "$pending" && sha256sum -c "$P/extensions.sha256" >/dev/null)',
    'fi',
    'if [ "$DESKTOP_MODE" = part-stage ]; then',
    '    # the image waits in Android data for the offline installation the next boot runs',
    '    mkdir -p /data/mu300linux',
    "    [ ! -e /data/mu300linux/part-install.conf ] || { echo 'an internal installation is already pending' >&2; exit 1; }",
    '    head -c 64 "$image" | gzip -1 > /data/mu300linux/part-install.img.gz',
    '    rm -f "$image"',
    "    echo 'IMAGE-INSTALLED part-stage'",
    '    exit 0',
    'fi',
    "echo 'IMAGE-INSTALLED partition-write'",
    ''])

# Writes the ext4 superblock the image leaves (4 KiB blocks, BLOCKS of them) to the start of TARGET.
SUPERBLOCK_SH = [
    r'le32() { v=$1; i=0; while [ $i -lt 4 ]; do printf "\\$(printf %o $((v%256)))"; v=$((v/256)); i=$((i+1)); done; }',
    'superblock() {',
    '    sb=$(mktemp); dd if=/dev/zero of="$sb" bs=2048 count=1 2>/dev/null',
    '    le32 "$2" | dd of="$sb" bs=1 seek=1028 conv=notrunc 2>/dev/null',
    '    le32 2 | dd of="$sb" bs=1 seek=1048 conv=notrunc 2>/dev/null',
    r"    printf '\123\357' | dd of=" + '"$sb" bs=1 seek=1080 conv=notrunc 2>/dev/null',
    '    dd if="$sb" of="$1" conv=notrunc 2>/dev/null; rm -f "$sb"',
    '}',
]

# Runs on every reboot of a device whose scenario says "offline", with the device directory, the Linux slot
# and the boot count: the offline boot stage the installer armed, as Android and OpenWrt see its result.
# - install-part (part-install.conf in Android data): userdata shrinks to DATA_MIB and the root behind it
#   appears, holding its image's ext4 (filling it when GROW_FS);
# - prepare (the request in the Linux boot's desktop segment, read with the reference codec): userdata
#   shrinks to the target and is reset, the prepared root carries its token marker, misc selects Android
#   again, and Android starts with a new boot id.
# The partition table on the disk image is not rewritten.
OFFLINE_STAND_IN = chr(10).join([
    '#!/bin/sh',
    '# conformance stand-in for the offline boot stages of the desktop boot',
    'set -eu',
    'dir=$1; slot=$2; boots=$3',
    *SUPERBLOCK_SH,
    r'unhex() { h=$1; while [ -n "$h" ]; do b=${h%"${h#??}"}; h=${h#??}; printf "\\$(printf %o $((0x$b)))"; done; }',
    'data=$(readlink /dev/block/by-name/userdata); data=${data##*/}',
    'if [ -s /devstate/online-commit ]; then',
    '    # an online resize committed its table: the kernel maps the smaller userdata from this boot on',
    '    size=$(cat /devstate/online-commit)',
    '    echo "$size" > /sys/class/block/$data/size',
    '    [ ! -e /sys/class/block/dm-45/size ] || echo "$size" > /sys/class/block/dm-45/size',
    '    rm -f /devstate/online-commit',
    r'''    printf '%08x-0000-4000-8000-%012x\n' "$boots" "$boots" > /proc/sys/kernel/random/boot_id''',
    '    exit 0',
    'fi',
    'root_partition() {  # START SECTORS: the new mu300root behind userdata',
    '    n=$(($(ls -d /sys/class/block/mmcblk0p* | wc -l) + 1)); part=mmcblk0p$n',
    '    host=$(readlink /sys/class/block/mmcblk0); sys=/sys/class/block/mmcblk0/$part',
    '    mkdir -p "$sys"',
    '    echo "$n" > "$sys/partition"; echo "$1" > "$sys/start"; echo "$2" > "$sys/size"',
    r'    printf "MAJOR=259\nMINOR=%s\nDEVNAME=%s\nDEVTYPE=partition\nPARTN=%s\nPARTNAME=mu300root\n" "$n" "$part" "$n" > "$sys/uevent"',
    '    ln -s "$host/$part" "/sys/class/block/$part"',
    '    truncate -s "$(($2*512))" "/dev/block/$part"',
    '    ln -s "../$part" /dev/block/by-name/mu300root',
    '}',
    'conf=/data/mu300linux/part-install.conf',
    'if [ -s "$conf" ]; then',
    '    [ -s /data/mu300linux/part-install.img.gz ]',
    '    . "$conf"',
    '    start=$(cat /sys/class/block/$data/start)',
    '    kept=$((DATA_MIB*2048)); need=$((PART_MIB*2048))',
    '    [ "$kept" -lt "$(cat /sys/class/block/$data/size)" ]',
    '    echo "$kept" > /sys/class/block/$data/size',
    '    root_partition "$((start+kept))" "$need"',
    '    blocks=$((need/8)); [ "${GROW_FS:-1}" = 1 ] || blocks=$((2048*256))',
    '    superblock "/dev/block/$part" "$blocks"',
    '    rm -f "$conf" /data/mu300linux/part-install.img.gz',
    '    exit 0',
    'fi',
    'request=$(python3 "$dir/files/prepare-request.py" "$dir/files/boot-codec.py" "/dev/block/by-name/boot_$slot")',
    '[ -n "$request" ] || exit 0',
    'set -- $(echo "$request" | tr : " ")',
    'token=$1; cid=$2; node=$3; start=$4; size=$5; target=$6; need=$7; control=$8',
    '[ "$(cat /sys/class/block/mmcblk0/device/cid)" = "$cid" ] && [ "$node" = "$data" ]',
    '[ "$(cat /sys/class/block/$node/start)" = "$start" ] && [ "$(cat /sys/class/block/$node/size)" = "$size" ]',
    'echo "$target" > /sys/class/block/$node/size',
    '[ ! -e /sys/class/block/dm-45/size ] || echo "$target" > /sys/class/block/dm-45/size',
    'root_partition "$((start+target))" "$need"',
    'printf "MU300-PART-PREPARED-V2 %s" "$token" | dd of="/dev/block/$part" conv=notrunc 2>/dev/null',
    'unhex "$control" | dd of=/dev/block/by-name/misc bs=1 seek=2048 conv=notrunc 2>/dev/null',
    r"""printf '%08x-0000-4000-8000-%012x\n' "$boots" "$boots" > /proc/sys/kernel/random/boot_id""",
    ''])
# Stands in for f2fs-online (installer/device/f2fs-online.c), which Android runs to shrink its mounted F2FS
# online through the kernel and then commit the new partition table; it runs detached and reports through
# its status file. The stand-in does the work at once: the mapped volume's F2FS block count becomes the
# target, the staged new table is written to the disk, and userdata's new size is left for the reboot
# (the offline stand-in applies it, as the kernel adopts the table only then).
F2FS_ONLINE_STAND_IN = chr(10).join([
    '#!/bin/sh',
    '# conformance stand-in for f2fs-online',
    'set -eu',
    'case ${1:-} in',
    '    lock-status) echo busy=0 ;;',
    '    probe)',
    '        # a kernel without online F2FS resize (scenario "online": "probe-refused")',
    '        if [ -e "$FUSION_FAKEADB_STATE/files/online-probe-refused" ]; then',
    '            echo "f2fs-online: F2FS_IOC_RESIZE_FS: Operation not supported" >&2; exit 95',
    '        fi',
    '        [ "$2" = /data ] && [ -e "$3" ] ;;',
    '    start)',
    '        [ "$2" = /data ]',
    '        python3 "$FUSION_FAKEADB_STATE/files/f2fs-online-start.py" "$3" "$4" "$5" "$6" "$7" "$8" "$9" "${10}"',
    '        ;;',
    '    *) echo "f2fs-online stand-in: unknown command $1" >&2; exit 2 ;;',
    'esac',
    ''])
F2FS_ONLINE_START = chr(10).join([
    'import struct, sys',
    'source, old, target, disk, tail, total, uuid, remote = sys.argv[1:9]',
    "with open(source, 'r+b') as volume:",
    '    head = volume.read(8192)',
    '    for at in (1024, 5120):',
    "        if struct.unpack_from('<Q', head, at + 36)[0] != int(old) or head[at + 108:at + 124].hex() != uuid:",
    "            sys.exit('F2FS geometry differs from the resize request')",
    '    for at in (1024, 5120):',
    '        volume.seek(at + 36)',
    "        volume.write(struct.pack('<Q', int(target)))",
    "first = open(remote + '/new-first', 'rb').read()",
    "last = open(remote + '/new-last', 'rb').read()",
    "with open(disk, 'r+b') as raw:",
    '    raw.seek(int(tail))',
    '    raw.write(last)',
    '    raw.seek(0)',
    '    raw.write(first)',
    "table, count = struct.unpack_from('<QI', first, 512 + 72)",
    'for i in range(count):',
    '    entry = first[table * 512 + i * 128:table * 512 + (i + 1) * 128]',
    "    if entry[56:74] == 'userdata'.encode('utf-16-le') + bytes(2):",
    "        start, end = struct.unpack_from('<QQ', entry, 32)",
    "        open('/devstate/online-commit', 'w').write(str(end - start + 1) + chr(10))",
    "open(remote + '/status', 'w').write('phase=complete' + chr(10))",
    ''])
# The online resize stages its helper and tables under /dev/openwrt-online-<id>, which a fresh sandbox
# would lose between commands: they go to the device's persistent /devstate instead (the trace keeps the
# original commands), and the helper runs as the stand-in while its checksum still sees the real binary.
ONLINE_RULES = [
    {'re': r'/dev/openwrt-online-', 'exec': True, 'label': 'online-dev',
     'replace': [['/dev/openwrt-online-', '/devstate/openwrt-online-']]},
]
ONLINE_OVERLAYS = [
    {'glob': 'devstate/openwrt-online-*/f2fs-online', 'file': 'files/f2fs-online-stand-in.sh', 'when': 'f2fs-online '},
]
# Prints the prepare request of a desktop boot in prepare mode (nothing otherwise).
PREPARE_REQUEST = chr(10).join([
    'import runpy, struct, sys',
    'codec = runpy.run_path(sys.argv[1])',
    "image = open(sys.argv[2], 'rb').read()",
    "kernel, ramdisk = struct.unpack_from('<II', image, 8)",
    'start = 4096 + ((kernel + 4095) & ~4095)',
    'files = {}',
    "for archive in codec['archives'](image[start:start + ramdisk]):",
    "    for name, data, mode in codec['entries'](archive):",
    '        files[name] = data',
    "if files.get('etc/mu300-desktop-root-mode', b'').strip() == b'prepare':",
    "    print(files['etc/mu300-desktop-prepare'].decode().strip())",
    ''])
WRITE_PART_STAND_IN = chr(10).join([
    '#!/bin/sh',
    '# conformance stand-in for android-write-part.sh',
    'set -eu',
    'T=${MU300_INSTALL_TMP:?}',
    'dev=${1:?root device}; expected_cid=${2:?cid}; expected_sectors=${3:?size}; expected_sha=${4:?image checksum}',
    'node=${dev##*/}',
    'grep -qx PARTNAME=mu300root "/sys/class/block/$node/uevent"',
    '[ "$(cat "/sys/class/block/$node/size")" = "$expected_sectors" ]',
    '[ "$(sha256sum "$T/openwrt.ext4.new" | cut -d" " -f1)" = "$expected_sha" ]',
    '. "${MU300_PAYLOAD_DIR:?}/desktop-settings.env"',
    *SUPERBLOCK_SH,
    '# the image written and grown to the partition (GROW_FS) leaves its ext4 superblock',
    'blocks=$((expected_sectors/8)); [ "${GROW_FS:-1}" = 1 ] || blocks=$(($(stat -c %s "$T/openwrt.ext4.new")/4096))',
    'superblock "$dev" "$blocks"',
    'rm -f "$T/openwrt.ext4.new"',
    'echo ROOT-VERIFIED',
    ''])
# Stands in for android-write-free.sh: the same checks of its inputs and of the partition table before and
# after, the new table committed to the disk image; the image itself becomes the ext4 superblock it would
# leave (filling the range when GROW_FS), and the new partition appears as the kernel shows it after the
# reboot (its node, sysfs entry and by-name link), for the SSH verification.
WRITE_FREE_STAND_IN = chr(10).join([
    '#!/bin/sh',
    '# conformance stand-in for android-write-free.sh',
    'set -eu',
    'P=${MU300_PAYLOAD_DIR:?}; T=${MU300_INSTALL_TMP:?}',
    '. "$P/desktop-settings.env"',
    'disk=${1:?disk}; cid=${2:?cid}; total=${3:?sectors}; start=${4:?start}; need=${5:?size}',
    'want=${6:?image checksum}; front=${7:?GPT front sectors}; tail=${8:?GPT backup start}',
    'node=${disk##*/}',
    'for value in "$total" "$start" "$need" "$front" "$tail"; do',
    "    case \"$value\" in ''|*[!0-9]*) exit 1 ;; esac",
    'done',
    '[ "$(cat /sys/class/block/$node/device/cid)" = "$cid" ]',
    '[ "$(cat /sys/class/block/$node/size)" = "$total" ]',
    '[ "$start" -ge "$front" ] && [ "$need" -ge 4194304 ]',
    '[ "$((start%2048))" = 0 ] && [ "$((need%2048))" = 0 ] && [ "$((start+need))" -le "$tail" ]',
    'for region in before new; do',
    '    [ "$(stat -c %s "$P/gpt-$region-first.bin")" = "$((front*512))" ]',
    '    [ "$(stat -c %s "$P/gpt-$region-last.bin")" = "$(((total-tail)*512))" ]',
    'done',
    'check_gpt() {',
    '    dd if="$disk" of="$T/gpt-check-first.bin" bs=512 count="$front" 2>/dev/null',
    '    dd if="$disk" of="$T/gpt-check-last.bin" bs=512 skip="$tail" count="$((total-tail))" 2>/dev/null',
    '    cmp -s "$P/gpt-$1-first.bin" "$T/gpt-check-first.bin" && cmp -s "$P/gpt-$1-last.bin" "$T/gpt-check-last.bin"',
    '}',
    "check_gpt before || { echo 'GPT changed; no free-space write performed' >&2; exit 1; }",
    'image=$T/openwrt.ext4.new',
    '[ "$(sha256sum "$image" | cut -d" " -f1)" = "$want" ]',
    'blocks=$((need/8))',
    '[ "${GROW_FS:-1}" = 1 ] || blocks=$(($(stat -c %s "$image")/4096))',
    r'le32() { v=$1; i=0; while [ $i -lt 4 ]; do printf "\\$(printf %o $((v%256)))"; v=$((v/256)); i=$((i+1)); done; }',
    'sb=$T/conformance-superblock.bin',
    'dd if=/dev/zero of="$sb" bs=2048 count=1 2>/dev/null',
    'le32 "$blocks" | dd of="$sb" bs=1 seek=1028 conv=notrunc 2>/dev/null',
    'le32 2 | dd of="$sb" bs=1 seek=1048 conv=notrunc 2>/dev/null',
    r"printf '\123\357' | dd of=" + '"$sb" bs=1 seek=1080 conv=notrunc 2>/dev/null',
    'dd if="$sb" of="$disk" bs=512 seek="$start" conv=notrunc 2>/dev/null',
    "check_gpt before || { echo 'GPT changed; verified image left unallocated, boot untouched' >&2; exit 1; }",
    'dd if="$P/gpt-new-last.bin" of="$disk" bs=512 seek="$tail" conv=notrunc 2>/dev/null',
    'dd if="$P/gpt-new-first.bin" of="$disk" bs=512 conv=notrunc 2>/dev/null',
    "check_gpt new || { echo 'GPT commit failed' >&2; exit 1; }",
    'n=$(($(ls -d /sys/class/block/${node}p* | wc -l) + 1)); part=${node}p$n',
    'host=$(readlink /sys/class/block/$node)',
    'sys=/sys/class/block/$node/$part',
    'mkdir -p "$sys"',
    'echo "$n" > "$sys/partition"; echo "$start" > "$sys/start"; echo "$need" > "$sys/size"',
    r'printf "MAJOR=259\nMINOR=%s\nDEVNAME=%s\nDEVTYPE=partition\nPARTN=%s\nPARTNAME=mu300root\n" "$n" "$part" "$n" > "$sys/uevent"',
    'ln -s "$host/$part" "/sys/class/block/$part"',
    'truncate -s "$((need*512))" "/dev/block/$part"',
    'dd if="$sb" of="/dev/block/$part" conv=notrunc 2>/dev/null',
    'ln -s "../$part" /dev/block/by-name/mu300root',
    'rm -f "$image"',
    'echo FREE-ROOT-VERIFIED',
    ''])
# Stands in for tf-install-worker.sh (which formats the card, installs the rootfs through
# android-install.sh, writes the boot and arms the slot with switch.sh): the same preflight of the uploads,
# the card left with the ext4 superblock mke2fs gives the whole partition, the boot written and read back
# unless MU300_TF_DEFER_BOOT=1 leaves it to the computer (U30 Pro / F50 Pro native containers). The slot
# switch is not run.
TF_WORKER_STAND_IN = chr(10).join([
    '#!/bin/sh',
    '# conformance stand-in for tf-install-worker.sh',
    'set -eu',
    'P=${MU300_PAYLOAD_DIR:?}; T=${MU300_INSTALL_TMP:?}; BB=${MU300_BUSYBOX:?}',
    'cd "$P"',
    '. ./mu300-install.env',
    '. ./desktop-settings.env',
    '[ "$DESKTOP_MODE" = sd ] && [ "$SD_MODE" = 1 ] && [ "$FORMAT" = 1 ]',
    'sha256sum -c payload.sha256 >/dev/null',
    '[ -s boot-linux.sha256 ]',
    '[ "$(cat boot-linux.sha256)" = "$(sha256sum boot-linux.img | cut -d" " -f1)" ]',
    'grep -q \'desktop_configure "$R"\' android-install.sh',
    '[ -d "${MU300_VENDOR_STAGE:?}" ]',
    # the extension packages the installation chose, copied and checked as android-image.sh and configure.sh
    # do; the image's pending folder is kept on the device for the harness (go.image_extensions)
    'if [ -s "$P/extensions.sha256" ]; then',
    '    pending=/data/local/tmp/conformance-image/etc/mu300/extensions/pending',
    '    mkdir -p "$pending"',
    '    (cd "$P/extensions" && sha256sum -c "$P/extensions.sha256" >/dev/null)',
    '    while read -r sum name; do cp "$P/extensions/$name" "$pending/$name"; done < "$P/extensions.sha256"',
    '    (cd "$pending" && sha256sum -c "$P/extensions.sha256" >/dev/null)',
    'fi',
    'dev=${SD_DEV:?}; node=${dev##*/}; boot=${MU300_TF_BOOTDEV:?}',
    '[ -e "$dev" ] && [ -e "$boot" ]',
    r'le32() { v=$1; i=0; while [ $i -lt 4 ]; do printf "\\$(printf %o $((v%256)))"; v=$((v/256)); i=$((i+1)); done; }',
    'sb=$T/conformance-superblock.bin',
    'dd if=/dev/zero of="$sb" bs=2048 count=1 2>/dev/null',
    'le32 "$(($(cat /sys/class/block/$node/size)/8))" | dd of="$sb" bs=1 seek=1028 conv=notrunc 2>/dev/null',
    'le32 2 | dd of="$sb" bs=1 seek=1048 conv=notrunc 2>/dev/null',
    r"printf '\123\357' | dd of=" + '"$sb" bs=1 seek=1080 conv=notrunc 2>/dev/null',
    'dd if="$sb" of="$dev" conv=notrunc 2>/dev/null',
    'if [ "${MU300_TF_DEFER_BOOT:-0}" != 1 ]; then',
    '    dd if=boot-linux.img of="$boot" bs=4194304 conv=notrunc 2>/dev/null',
    '    cmp -s boot-linux.img "$boot"',
    'fi',
    'echo TF-INSTALLED',
    ''])


# Runs on every reboot of a device whose scenario says "uninstall": the removal worker of the one-shot
# maintenance boot (installer/backend/uninstall_worker.py), as the device's next boots show its result. Its
# request, GPT snapshots and boot-control records are read from the Linux slot's boot with the reference
# codec and checked against SHA256SUMS; the disk must still hold the snapshot before. Then, as the worker:
# gap zeroes the root's first 4 KiB, a raw region (root kind "region") always has its first 4 KiB checked
# against the proven digest and zeroed, reset arms recovery's data wipe in misc; the new table is written,
# Android's boot is copied to the Linux slot and misc selects Android. The kernel then maps userdata as the
# new table says and the root disappears; recovery formats a reset userdata and clears its boot message.
UNINSTALL_STAND_IN = r"""
import hashlib, runpy, shutil, struct, sys
from pathlib import Path
directory, linux, boots = sys.argv[1], sys.argv[2], int(sys.argv[3])
android = 'b' if linux == 'a' else 'a'
by_name = Path('/dev/block/by-name')
codec = runpy.run_path(directory + '/files/boot-codec.py')

def ramdisk_files(image):
    kernel, size = struct.unpack_from('<II', image, 8)
    start = 4096 + (kernel + 4095) // 4096 * 4096
    found = {}
    for archive in codec['archives'](image[start:start + size]):
        for name, data, mode in codec['entries'](archive):
            found[name] = data
    return found

# Android's own slot holding the Magisk maintenance boot (android_growth_boot; on U30 Pro / F50 Pro its
# init_boot, where Android's generic ramdisk lives): Android boots it once; the wrapper resizes the decrypted
# mapper before it is mounted (or fails as the scenario says), and finish restores the original container
# from its staged copy and restarts
hooks, container = {}, 'boot'
for container in ('boot', 'init_boot'):
    if not (by_name / (container + '_' + android)).exists():
        continue
    image = (by_name / (container + '_' + android)).read_bytes()
    if image[:8] != b'ANDROID!':
        continue
    hooks = {name: data for name, data in ramdisk_files(image).items() if name.startswith('overlay.d/sbin/openwrt-grow-')}
    if hooks:
        break
if hooks:
    import re
    wrapper = next(data for name, data in hooks.items() if name.endswith('-wrapper.sh')).decode()
    finish = next(data for name, data in hooks.items() if name.endswith('-finish.sh')).decode()
    target = int(re.search(r'blockdev --getsize64 "\$device"\)" = (\d+) \]', wrapper).group(1))
    uuid = re.search(r'-j108 -N16 "\$base/super" \| tr -d . \\n.\)" = ([0-9a-f]{32}) \]', wrapper).group(1)
    staged = re.search(r'dir=(/data/local/tmp/openwrt-\S+-android-growth)', finish).group(1)
    android_sha = re.search(r'"\$dir/android.img" \| cut -d. . -f1\)" = ([0-9a-f]{64}) \]', finish).group(1)
    mapper = Path('/dev/block/dm-45')
    failures = Path(directory + '/files/growth-failures')
    left = int(failures.read_text()) if failures.exists() else 0
    with open(mapper, 'r+b') as data:
        data.seek(1024); head = bytearray(data.read(1024))
        assert head[:4] == bytes.fromhex('1020f5f2') and head[108:124].hex() == uuid
        if left:
            failures.write_text(str(left - 1))
            result = 'FAILED: stock-resize-1'
        else:
            struct.pack_into('<Q', head, 36, target // 4096)
            data.seek(1024); data.write(head)
            result = 'GROWTH_VERIFIED'
    Path(staged).mkdir(parents=True, exist_ok=True)
    Path(staged, 'result').write_text(result + chr(10))
    Path(staged, 'setup.log').write_text('Wrapper installed; waiting for stock decrypted pre-mount check' + chr(10))
    Path(staged, 'worker.log').write_text('Android pre-mount: fsck.f2fs dm-45' + chr(10))
    original = Path(staged, 'android.img').read_bytes()
    assert hashlib.sha256(original).hexdigest() == android_sha
    with open(by_name / (container + '_' + android), 'r+b') as target_boot:
        target_boot.write(original)
    Path('/proc/sys/kernel/random/boot_id').write_text('%08x-0000-4000-8000-%012x' % (boots, boots) + chr(10))
    sys.exit(0)
boot = (by_name / ('boot_' + linux)).read_bytes()
with open(by_name / 'misc', 'rb') as stream:
    misc = bytearray(stream.read(4096))
if b'openwrt.uninstall=1' not in boot[44:1580].split(bytes(1), 1)[0].split() or misc[2048:2050] != ('_' + linux).encode():
    # an ordinary next boot: the kernel maps userdata as the table on the disk says (an expansion's grown
    # GPT), and stock recovery carries out a pending data wipe at that size, then clears its boot message
    data_node = (by_name / 'userdata').resolve().name
    disk_node = data_node.rsplit('p', 1)[0]
    with open('/dev/block/' + disk_node, 'rb') as disk:
        table = disk.read(34 * 512)
    number = int(data_node.rsplit('p', 1)[1])
    data_start, data_end = struct.unpack_from('<QQ', table, 1024 + (number - 1) * 128 + 32)
    sectors = data_end - data_start + 1
    Path('/sys/class/block/%s/size' % data_node).write_text('%d\n' % sectors)
    mapped = Path('/sys/class/block/dm-45/size')
    if mapped.exists():
        mapped.write_text('%d\n' % sectors)
    if misc[:13] == b'boot-recovery' and b'--wipe_data' in misc[64:832]:
        volume = '/dev/block/dm-45' if mapped.exists() else '/dev/block/' + data_node
        with open(volume, 'r+b') as data:
            for at in (1024, 4096 + 1024):
                data.seek(at); head = bytearray(data.read(1024))
                if head[:4] == bytes.fromhex('1020f5f2'):
                    struct.pack_into('<Q', head, 36, sectors * 512 // 4096)
                    head[108:124] = hashlib.sha256(b'reset/%d' % boots).digest()[:16]
                    data.seek(at); data.write(head)
        misc[:2048] = bytes(2048)
        with open(by_name / 'misc', 'r+b') as stream:
            stream.write(misc)
    Path('/proc/sys/kernel/random/boot_id').write_text('%08x-0000-4000-8000-%012x\n' % (boots, boots))
    sys.exit(0)
kernel, size = struct.unpack_from('<II', boot, 8)
start = 4096 + (kernel + 4095) // 4096 * 4096
files = {}
for archive in codec['archives'](boot[start:start + size]):
    for name, data, mode in codec['entries'](archive):
        if name.startswith('openwrt-uninstall/'):
            files[name[len('openwrt-uninstall/'):]] = data
for line in files['SHA256SUMS'].decode().splitlines():
    digest, name = line.split('  ', 1)
    assert hashlib.sha256(files[name]).hexdigest() == digest, name
fields = files['request'].decode().strip().split(':')
cid, disk_node, data_node, root_node, misc_node, android_node, linux_node = fields[:7]
total, front, tail, root_start, root_size, wipe, boot_bytes = map(int, fields[7:14])
boot_sha, action = fields[14], fields[15]
root_kind, root_sha = (fields[20], fields[21]) if len(fields) > 21 else ('', '')
assert Path('/sys/class/block/%s/device/cid' % disk_node).read_text().strip() == cid
assert hashlib.sha256((by_name / ('boot_' + android)).read_bytes()).hexdigest() == boot_sha
with open('/dev/block/' + disk_node, 'r+b') as disk:
    disk.seek(0); first = disk.read(front * 512)
    disk.seek(tail * 512); last = disk.read((total - tail) * 512)
    if (first, last) != (files['after-first'], files['after-last']):
        assert (first, last) == (files['before-first'], files['before-last']), 'unexpected table'
        if root_kind == 'region':
            disk.seek(root_start * 512)
            assert hashlib.sha256(disk.read(4096)).hexdigest() == root_sha, 'region header'
            disk.seek(root_start * 512); disk.write(bytes(4096))
        if wipe:
            misc[:2048] = files['recovery-bcb']
        elif action == 'gap':
            disk.seek(root_start * 512); disk.write(bytes(4096))
        disk.seek(0); disk.write(files['after-first'])
        disk.seek(tail * 512); disk.write(files['after-last'])
if action in ('grow-ext4', 'grow-f2fs'):
    # fs_grow with the package's tools: the unmapped userdata filesystem fills the restored extent
    data_size = int(fields[17])
    with open('/dev/block/' + data_node, 'r+b') as data:
        data.seek(1024); head = bytearray(data.read(1024))
        if action == 'grow-f2fs':
            assert head[:4] == bytes.fromhex('1020f5f2')
            struct.pack_into('<Q', head, 36, data_size * 512 // 4096)
        else:
            assert head[56:58] == bytes.fromhex('53ef')
            blocks = data_size * 512 // (1024 << struct.unpack_from('<I', head, 24)[0])
            struct.pack_into('<I', head, 4, blocks & 0xffffffff); struct.pack_into('<I', head, 336, blocks >> 32)
        data.seek(1024); data.write(head)
with open(by_name / ('boot_' + linux), 'r+b') as target:
    target.write((by_name / ('boot_' + android)).read_bytes())
misc[2048:2080] = files['android-bc']
# the next boot: the kernel maps userdata as the new table says, and the root is gone
first = files['after-first']
number = int(data_node.rsplit('p', 1)[1])
entry = first[1024 + (number - 1) * 128:1024 + number * 128]
data_start, data_end = struct.unpack_from('<QQ', entry, 32)
sectors = data_end - data_start + 1
Path('/sys/class/block/%s/size' % data_node).write_text('%d\n' % sectors)
mapped = Path('/sys/class/block/dm-45/size')
if mapped.exists():
    mapped.write_text('%d\n' % sectors)
if root_kind != 'region':
    # a partition root disappears with its entry; a raw region's node is the disk itself
    link = Path('/sys/class/block/' + root_node)
    if link.is_symlink():
        shutil.rmtree(link.resolve())
        link.unlink()
    for name in ('mu300root', ):
        if (by_name / name).is_symlink():
            (by_name / name).unlink()
    Path('/dev/block/' + root_node).unlink(missing_ok=True)
if wipe:
    # recovery formats userdata at its new size, then clears its boot message
    volume = '/dev/block/dm-45' if mapped.exists() else '/dev/block/' + data_node
    with open(volume, 'r+b') as data:
        for at in (1024, 4096 + 1024):
            data.seek(at); head = bytearray(data.read(1024))
            if head[:4] == bytes.fromhex('1020f5f2'):
                struct.pack_into('<Q', head, 36, sectors * 512 // 4096)
                head[108:124] = hashlib.sha256(b'reset/%d' % boots).digest()[:16]
                data.seek(at); data.write(head)
    misc[:32] = bytes(32)
with open(by_name / 'misc', 'r+b') as stream:
    stream.write(misc)
Path('/proc/sys/kernel/random/boot_id').write_text('%08x-0000-4000-8000-%012x\n' % (boots, boots))
"""


# Stands in for Magisk's magiskboot as android_growth_boot uses it: unpack a boot v4 (its ramdisk as one
# uncompressed newc archive), report the ramdisk as Magisk-patched (cpio test: 1), add directories and
# files, and repack with only the ramdisk (and its length) changed, the image's size kept.
MAGISKBOOT_STAND_IN = """#!/usr/bin/env python3
import os, runpy, struct, sys
from pathlib import Path
codec = runpy.run_path(os.environ['FUSION_FAKEADB_STATE'] + '/files/boot-codec.py')

def record(name, data, mode, ino):
    name = name.encode() + bytes(1)
    fields = [ino, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(name), 0]
    head = b'070701' + b''.join(b'%08x' % n for n in fields) + name
    return head + bytes(-len(head) % 4) + data + bytes(-len(data) % 4)

def entries(path):
    data = Path(path).read_bytes()
    return [(n, d, m) for n, d, m in codec['entries'](data)]

def write(path, rows):
    out = b''.join(record(n, d, m, i) for i, (n, d, m) in enumerate(rows, 1)) + record('TRAILER!!!', b'', 0, 0)
    Path(path).write_bytes(out)

command = sys.argv[1]
if command == 'unpack':
    image = Path(sys.argv[2]).read_bytes()
    kernel, size = struct.unpack_from('<II', image, 8)
    start = 4096 + (kernel + 4095) // 4096 * 4096
    Path('kernel').write_bytes(image[4096:4096 + kernel])
    Path('header').write_bytes(image[:4096])
    rows = []
    for archive in codec['archives'](image[start:start + size]):
        rows += [(n, d, m) for n, d, m in codec['entries'](archive)]
    write('ramdisk.cpio', rows)
elif command == 'cpio':
    path, actions = sys.argv[2], sys.argv[3:]
    if actions == ['test']:
        sys.exit(1)
    rows = entries(path)
    for action in actions:
        words = action.split()
        if words[0] == 'mkdir':
            rows.append((words[2], b'', 0o40000 | int(words[1], 8)))
        elif words[0] == 'add':
            rows.append((words[2], Path(words[3]).read_bytes(), 0o100000 | int(words[1], 8)))
        else:
            sys.exit('magiskboot stand-in: unsupported cpio action ' + action)
    write(path, rows)
elif command == 'repack':
    original = Path(sys.argv[2]).read_bytes()
    cpio = Path('ramdisk.cpio').read_bytes()
    ram = bytes.fromhex('02214c18')
    for at in range(0, len(cpio), 8 << 20):
        chunk = cpio[at:at + (8 << 20)]
        block = bytes([min(len(chunk), 15) << 4])
        if len(chunk) >= 15:
            rest = len(chunk) - 15
            block += bytes([255]) * (rest // 255) + bytes([rest % 255])
        block += chunk
        ram += struct.pack('<I', len(block)) + block
    kernel = struct.unpack_from('<I', original, 8)[0]
    header = bytearray(original[:4096]); struct.pack_into('<I', header, 12, len(ram))
    body = bytes(header) + original[4096:4096 + (kernel + 4095) // 4096 * 4096] + ram
    body += bytes(-len(body) % 4096)
    Path(sys.argv[3]).write_bytes(body + bytes(len(original) - 64 - len(body)) + original[-64:])
else:
    sys.exit('magiskboot stand-in: unsupported command ' + command)
"""


def openwrt_root(path, blocks, serial, extra=None, links=None, label='mu300root', defaults=True):
    """The installed system's ext4 in the root partition PATH: BLOCKS of 4 KiB, made by mke2fs from the markers a
    removal proves (install_evidence.inspect_installation), with fixed identity and times. EXTRA files (path to
    text, replacing a marker's) and symlinks LINKS (path to target) are added, e.g. another system; without
    DEFAULTS only they are there (a third party's root). LABEL is the filesystem's."""
    import subprocess
    import tempfile
    nl = chr(10)
    files = {'openwrt/etc/mu300/desktop-mode': 'part' + nl, '.mu300/boot-os': 'openwrt' + nl,
             'openwrt/etc/openwrt_release': "DISTRIB_ID='OpenWrt'" + nl + "DISTRIB_RELEASE='25.12.6'" + nl}
    files = {**(files if defaults else {}), **(extra or {})}
    with tempfile.TemporaryDirectory() as temp:
        tree = Path(temp)
        for name, text in files.items():
            write(tree / name, text)
        for name, target in (links or {}).items():
            (tree / name).parent.mkdir(parents=True, exist_ok=True)
            os.symlink(target, tree / name)
        for item in sorted(tree.rglob('*'), reverse=True) + [tree]:
            # a symlink's own times: its target may be outside the tree (an absolute path on this host)
            os.utime(item, (1796169600, 1796169600), follow_symlinks=False)
        mke2fs = shutil.which('mke2fs') or shutil.which('mke2fs', path='/usr/sbin:/sbin') or 'mke2fs'
        subprocess.run([mke2fs, '-q', '-F', '-t', 'ext4', '-b', '4096', '-U', str(guid(serial + '/openwrt-fs')),
                        '-E', 'hash_seed=' + str(guid(serial + '/openwrt-hash')) +
                        ',root_owner=0:0,lazy_itable_init=1,lazy_journal_init=1,nodiscard',
                        '-L', label, '-d', str(tree), str(path), str(blocks)], check=True,
                       env={**os.environ, 'E2FSPROGS_FAKE_TIME': '1796169600'}, stdout=subprocess.DEVNULL)
        # mke2fs -d takes each inode's ctime from the source file, which cannot be set: fix every inode's times
        # (debugfs recomputes the checksums), so that every build of the device is the same
        debugfs = shutil.which('debugfs') or shutil.which('debugfs', path='/usr/sbin:/sbin') or 'debugfs'
        inodes = ['/', '/lost+found'] + ['/' + item.relative_to(tree).as_posix() for item in sorted(tree.rglob('*'))]
        script = ''.join(f'sif "{name}" {field} 0x6B2E8800' + nl for name in inodes
                         for field in ('ctime', 'atime', 'mtime', 'crtime'))
        subprocess.run([debugfs, '-w', '-f', '-', str(path)], input=script, text=True, check=True,
                       env={**os.environ, 'E2FSPROGS_FAKE_TIME': '1796169600'}, capture_output=True)


def region_root(disk, spec, serial):
    """A raw-region installation (INSTALLER-MIGRATION 7.6): the root ext4 (openwrt_root, spec "region": its
    start and sectors, its label) written into the disk image at its start, only its data ranges."""
    import tempfile
    region = spec['region']
    with tempfile.TemporaryDirectory() as temp:
        image = Path(temp) / 'region.img'
        sparse(image, region['sectors'] * SECTOR)
        openwrt_root(image, region['sectors'] * SECTOR // 4096, serial, spec.get('root_files'), spec.get('root_links'),
                     region.get('label', 'mu300root'), spec.get('root_defaults', True))
        with image.open('rb') as source, disk.open('r+b') as target:
            fd, at, end = source.fileno(), 0, image.stat().st_size
            while at < end:
                try:
                    data = os.lseek(fd, at, os.SEEK_DATA)
                except OSError:
                    break
                hole = os.lseek(fd, data, os.SEEK_HOLE)
                source.seek(data)
                target.seek(region['start'] * SECTOR + data)
                while data < hole:
                    chunk = source.read(min(hole - data, 1 << 20))
                    target.write(chunk)
                    data += len(chunk)
                at = hole


def elf_stand_in(tag):
    """An ARM64 ELF header followed by TAG."""
    header = bytearray(64)
    header[:7] = bytes([0x7f]) + b'ELF' + bytes([2, 1, 1])
    struct.pack_into('<HH', header, 16, 2, 183)
    return bytes(header) + tag


def boot_control(slot):
    """misc's bootloader_control block (0x800): Android in SLOT, prio 15 and successful, the other slot
    prio 1 with 3 tries; CRC32 over the first 28 bytes."""
    block = bytearray(32)
    block[0:4] = ('_' + slot).encode() + bytes(2)
    block[4:8] = b'BCAB'
    block[8], block[9] = 1, 2
    block[12], block[14] = (0x9f, 0x1e) if slot == 'a' else (0x1e, 0x9f)
    struct.pack_into('<I', block, 28, zlib.crc32(bytes(block[:28])))
    return bytes(block)


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8', newline='\n')


def link(path, target):
    path.parent.mkdir(parents=True, exist_ok=True)
    os.symlink(target, path)


UPDATE_STATE = '/mnt/mu300-disk/.fusion-update'
DEVICE_CLOCK = 1764720000


def fusion_release(private):
    return json.dumps({'format': 1, 'profile': 'mu300', 'private_version': private,
                       'image_version': 'mu300-' + private}) + chr(10)


def fusion_rules(root, fusion):
    """The SSH side of an installed Fusion system for an update or a rollback over SSH (FUSION, the
    scenario's openwrt.fusion): its release before and after a restart, the Linux partition's free space,
    the device clock, fusion-update's status file as it changes (the last answer restarts the device unless
    restart is false), its log, and the previous system a rollback needs. The upload folder, checksums and
    removal run in the sandbox on root/mnt."""
    if fusion is None:
        return []
    (root / 'mnt/mu300-disk/openwrt').mkdir(parents=True, exist_ok=True)
    installed = fusion['installed']
    rules = [
        {'re': r'^cat /etc/mu300/release\.json$', 'max_boots': 0, 'out': fusion_release(installed),
         'label': 'release'},
        {'re': r'^cat /etc/mu300/release\.json$', 'min_boots': 1,
         'out': fusion_release(fusion.get('after', installed)), 'label': 'release-restarted'},
        {'re': r"^df -k /mnt/mu300-disk \| awk 'NR==2 \{print \$4\}'$", 'out': f'{fusion.get("free_kib", 4000000)}\n',
         'label': 'free-space'},
        {'re': r'^date \+%s$', 'out': f'{DEVICE_CLOCK}\n', 'label': 'device-clock'},
        # fusion-update itself never runs here: its status answers stand for it
        {'re': r'^setsid sh -c ', 'label': 'start-fusion-update'},
        {'re': r'^tail -n 20 ' + re.escape(UPDATE_STATE) + r'/upload/remote\.log$',
         'out': fusion.get('log', 'fusion-update: the stage failed\n'), 'label': 'update-log'},
        {'re': r'^test -s ' + re.escape(UPDATE_STATE) + r'/rollback/plan\.json && ',
         'out': fusion['previous'] + chr(10) if fusion.get('previous') else '',
         'exit': 0 if fusion.get('previous') else 1, 'label': 'rollback-kept'},
    ]
    statuses = fusion.get('statuses')
    if statuses:
        rules.append({'re': r'^cat ' + re.escape(UPDATE_STATE) + r'/status\.json 2>/dev/null$',
                      'outs': [json.dumps({'time': DEVICE_CLOCK + i, **s}) + chr(10) for i, s in enumerate(statuses)],
                      'reboot': fusion.get('restart', True), 'label': 'update-status'})
    return rules


def build(directory, spec):
    """Write the fake device SPEC (a scenario's "device") into DIRECTORY; returns its device.json."""
    directory = Path(directory)
    root = directory / 'root'
    serial = spec.get('serial', 'FUSIONCONF01')
    profile = spec.get('profile', 'u30air')
    model, board, platform, listed = PROFILES[profile]
    slot = spec.get('slot', 'a')
    encryption = spec.get('encryption', 'fbe')
    cid = spec.get('cid', hashlib.sha256(('cid/' + serial).encode()).hexdigest()[:32])
    partitions = U30AIR + LAYOUTS[spec.get('layout', 'stock')]
    # U30 Pro / F50 Pro with an installation: the Linux slot holds the native route the installer builds from
    # the Linux boot and Android's own containers, its dtbo copied from the Android slot. native_route
    # "boot-only" leaves that slot's vendor_boot and init_boot Android's (a route that no longer boots Linux).
    route = {}
    if profile in NATIVE_PROFILES and spec.get('linux_boot'):
        other = 'b' if slot == 'a' else 'a'
        sizes = {name: size * SECTOR for name, _, size in partitions}
        templates = {'boot': stock_boot(split=True)}
        for name in ('vendor_boot', 'init_boot'):
            templates[name] = native_container(name + '_' + other, sizes[name + '_' + other])
        built = generator()['BOOT']['native_images'](linux_boot(spec['linux_boot']), templates)
        names = ('boot',) if spec.get('native_route') == 'boot-only' else ('boot', 'vendor_boot', 'init_boot')
        route = {name + '_' + other: built[name] for name in names}
        route['dtbo_' + other] = native_container('dtbo_' + slot, sizes['dtbo_' + other])

    # dikeckaan/mu5358-linux on a UMS9632 model (INSTALLER-MIGRATION 4.2, C6): its images in the Linux slot and its
    # root in the "region" behind userdata or in the stock partition "fulldumpdb", less the last MiB (its log)
    mu5358 = spec.get('mu5358')
    if mu5358 not in (None, 'region', 'fulldumpdb'):
        raise ValueError('unknown mu5358 root: ' + str(mu5358))
    if mu5358:
        other = 'b' if slot == 'a' else 'a'
        sizes = {name: size * SECTOR for name, _, size in partitions}
        route['boot_' + other], route['init_boot_' + other] = mu5358_images(sizes['init_boot_' + other])

    root_name = spec.get('root_partition', 'mu300root')
    other_slot = 'b' if slot == 'a' else 'a'
    first, last = gpt(partitions, serial, ('mu300root', root_name))
    block = root / 'dev/block'
    disk = block / 'mmcblk0'
    sparse(disk, DISK_SECTORS * SECTOR, first)
    with disk.open('r+b') as stream:
        stream.seek((DISK_SECTORS - 33) * SECTOR)
        stream.write(last)
        # an old, unlisted filesystem in the unallocated space: its superblock magic at SECTOR (default:
        # the start of the first free range), which the installers must not call free
        old = spec.get('gap_filesystem')
        if old:
            end = max(start + size for _, start, size in partitions)
            sector = old.get('sector', (end + 2047) // 2048 * 2048)
            magic = {'ext4': (1080, bytes.fromhex('53ef')), 'f2fs': (1024, bytes.fromhex('1020f5f2'))}[old['kind']]
            stream.seek(sector * SECTOR + magic[0])
            stream.write(magic[1])
            if old.get('label'):
                # an old ext4's label (s_volume_name), e.g. upstream's mu300root left behind (INSTALLER-MIGRATION 7.6, M2)
                stream.seek(sector * SECTOR + 1024 + 120)
                stream.write(old['label'].encode())
        # upstream's unfinished making of room: its marker and token at the region's start (M3)
        prepared = spec.get('region_prepared')
        if prepared:
            stream.seek(prepared['start'] * SECTOR)
            stream.write(('MU300-PREPARED-V1 ' + prepared['token'] + chr(10)).encode())
        if mu5358 == 'region':
            # the first 4096-sector boundary at or after userdata's end, to the log before the last usable sector
            end = max(start + size for _, start, size in partitions)
            sector = (end + 4095) // 4096 * 4096
            stream.seek(sector * SECTOR)
            stream.write(ext4_head('mu5358root', LAST_USABLE + 1 - 2048 - sector))
    sysdisk = root / 'sys' / SYSFS_HOST / 'block/mmcblk0'
    write(root / 'sys' / SYSFS_HOST / 'type', 'MMC\n')
    write(root / 'sys' / SYSFS_HOST / 'cid', cid + '\n')
    write(sysdisk / 'size', f'{DISK_SECTORS}\n')
    write(sysdisk / 'queue/logical_block_size', '512\n')
    write(sysdisk / 'uevent', 'MAJOR=179\nMINOR=0\nDEVNAME=mmcblk0\nDEVTYPE=disk\n')
    link(sysdisk / 'device', '../../../mmc0:0001')
    link(root / 'sys/class/block/mmcblk0', '../../' + SYSFS_HOST + '/block/mmcblk0')
    if spec.get('region'):
        # a raw-region installation behind userdata: its ext4 in the disk image; the disk idle (no holders,
        # no loop device backed by it) and Android's data mounted as usual
        region_root(disk, spec, serial)
        (sysdisk / 'holders').mkdir(parents=True, exist_ok=True)
        write(root / 'proc/self/mountinfo', '30 1 253:45 / /data rw,nosuid,nodev - f2fs /dev/block/dm-45 rw' + chr(10))
    for number, (name, start, size) in enumerate(partitions, 1):
        node = f'mmcblk0p{number}'
        head = b''
        if name in CONTENT:
            seed = name
            if spec.get('bootchain_synced') and name.rsplit('_', 1)[0] in BOOTCHAIN and name.endswith('_' + other_slot):
                # the Linux slot's boot chain as an installer's sync left it: a copy of Android's
                seed = name.rsplit('_', 1)[0] + '_' + slot
            head = xorshift(seed_of(serial + '/' + seed), min(size * SECTOR, 64 << 10))
        if name in ('boot_a', 'boot_b') and size * SECTOR == 64 << 20:
            head = stock_boot(split=profile in NATIVE_PROFILES)
            # the installed Linux boot in the slot Android does not run from
            if spec.get('linux_boot') and name == 'boot_' + ('b' if slot == 'a' else 'a'):
                head = linux_boot(spec['linux_boot'])
        if profile in NATIVE_PROFILES and name.rsplit('_', 1)[0] in ('vendor_boot', 'init_boot', 'dtbo'):
            head = native_container(name, size * SECTOR)
        head = route.get(name, head)
        if name == 'misc':
            head = head[:2048] + boot_control(slot) + head[2080:]
            if spec.get('uninstall') or spec.get('expand'):
                # Android's boot message (the first 2 KiB) empty, as on a device with nothing pending
                head = bytes(2048) + head[2048:]
        staged = spec.get('boot_cmdline')
        if staged and name == 'boot_' + staged['slot']:
            # a boot image command line (header bytes 44 on), e.g. a removal staged in the opposite slot
            text = staged['text'].encode() + b'\0'
            head = head[:44] + text + head[44 + len(text):]
        if name == root_name:
            # the installed system's ext4: its superblock at 1 KiB (4 KiB blocks), the whole partition
            # unless the scenario says otherwise
            sb = bytearray(1024)
            struct.pack_into('<I', sb, 4, spec.get('root_blocks', size * SECTOR // 4096))
            struct.pack_into('<I', sb, 24, 2)
            sb[56:58] = bytes.fromhex('53ef')
            head = bytes(1024) + bytes(sb)
        if mu5358 == 'fulldumpdb' and name == 'fulldumpdb':
            head = ext4_head('mu5358root', size - 2048)
        if name == 'userdata':
            # what a raw read of the volume shows: the F2FS superblocks, or ciphertext under metadata encryption
            if encryption == 'none' and spec.get('data_fs') == 'ext4':
                # an ext4 Android data volume: 4 KiB blocks filling userdata, clean, with an identity
                sb = bytearray(1024)
                struct.pack_into('<II', sb, 0, 65536, size * SECTOR // 4096)
                struct.pack_into('<I', sb, 24, 2)
                sb[56:58] = bytes.fromhex('53ef'); struct.pack_into('<H', sb, 58, 1)
                sb[104:120] = hashlib.sha256(('ext4/' + serial).encode()).digest()[:16]
                head = bytes(1024) + bytes(sb)
            elif encryption == 'none':
                head = f2fs_superblocks(size * SECTOR // 4096, serial)
            else:
                head = bytearray(8192)
                head[1024:1028] = xorshift(seed_of(serial), 4)
                head = bytes(head)
        sparse(block / node, size * SECTOR, head)
        link(block / 'by-name' / name, '../' + node)
        write(sysdisk / node / 'partition', f'{number}\n')
        write(sysdisk / node / 'start', f'{start}\n')
        write(sysdisk / node / 'size', f'{size}\n')
        write(sysdisk / node / 'uevent', f'MAJOR=259\nMINOR={number}\nDEVNAME={node}\nDEVTYPE=partition\n'
                                         f'PARTN={number}\nPARTNAME={name}\n')
        link(root / 'sys/class/block' / node, '../../' + SYSFS_HOST + '/block/mmcblk0/' + node)
    installed_root = next(((n, p) for n, p in enumerate(partitions, 1) if p[0] == root_name), None)
    if installed_root:
        # the installed root is idle: its kernel node, no holders, not in the mount table; with root_fs a real
        # installed system's ext4
        number, (_, _, size) = installed_root
        node = f'mmcblk0p{number}'
        if spec.get('root_fs'):
            openwrt_root(block / node, spec.get('root_blocks', size * SECTOR // 4096), serial,
                         spec.get('root_files'), spec.get('root_links'), spec.get('root_label', 'mu300root'),
                         spec.get('root_defaults', True))
        (sysdisk / node / 'holders').mkdir(parents=True, exist_ok=True)
        write(sysdisk / node / 'dev', f'259:{number}' + chr(10))
        write(root / 'proc/self/mountinfo', '30 1 253:45 / /data rw,nosuid,nodev - f2fs /dev/block/dm-45 rw' + chr(10))
    # what earlier installers left on Android (INSTALLER-MIGRATION 2.4, 3.2, 4.1): files, and Magisk modules
    for name in spec.get('android_files', []):
        write(root / name.lstrip('/'), 'left by an earlier installer' + chr(10))
    for module in spec.get('magisk_modules', []):
        write(root / 'data/adb/modules' / module / 'module.prop', 'id=' + module + chr(10))
    if spec.get('android_growth'):
        # what Android's pre-mount F2FS growth needs: Magisk's boot tools, the stock resizer and the
        # filesystem manager that runs it
        for name, data, mode in (('system/bin/resize.f2fs', elf_stand_in(b'resize.f2fs 1.16.0'), 0o755),
                                 ('system/lib64/libfs_mgr.so', elf_stand_in(b'fs_mgr: /system/bin/resize.f2fs' + bytes(1)), 0o644),
                                 ('system/bin/fsck.f2fs', elf_stand_in(b'fsck.f2fs 1.16.0'), 0o755),
                                 ('data/adb/magisk/magiskboot', MAGISKBOOT_STAND_IN.encode(), 0o755)):
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(data)
            os.chmod(root / name, mode)
    tf = spec.get('tf')
    if tf is not None:
        # a TF card in the second slot: one MBR partition from 1 MiB to its end
        card = tf.get('sectors', 16777216)
        card_dir = root / 'sys' / SD_HOST / 'block/mmcblk1'
        write(root / 'sys' / SD_HOST / 'type', 'SD\n')
        write(root / 'sys' / SD_HOST / 'cid', hashlib.sha256(('tf-cid/' + serial).encode()).hexdigest()[:32] + '\n')
        write(card_dir / 'size', f'{card}\n')
        write(card_dir / 'uevent', 'MAJOR=179\nMINOR=128\nDEVNAME=mmcblk1\nDEVTYPE=disk\n')
        link(card_dir / 'device', '../../../mmc1:aaaa')
        link(root / 'sys/class/block/mmcblk1', '../../' + SD_HOST + '/block/mmcblk1')
        sparse(block / 'mmcblk1', card * SECTOR)
        write(card_dir / 'mmcblk1p1' / 'partition', '1\n')
        write(card_dir / 'mmcblk1p1' / 'start', '2048\n')
        write(card_dir / 'mmcblk1p1' / 'size', f'{card - 2048}\n')
        write(card_dir / 'mmcblk1p1' / 'uevent', 'MAJOR=179\nMINOR=129\nDEVNAME=mmcblk1p1\nDEVTYPE=partition\nPARTN=1\n')
        link(root / 'sys/class/block/mmcblk1p1', '../../' + SD_HOST + '/block/mmcblk1/mmcblk1p1')
        sparse(block / 'mmcblk1p1', (card - 2048) * SECTOR)
        installed = tf.get('root')
        if installed is not None:
            # an installation on the card (INSTALLER-MIGRATION 7.6, G9c-3): its ext4 over the whole partition, with
            # this project's markers for a TF installation (desktop-mode sd) unless the scenario's files replace them;
            # the partition idle (its node, no holders, not mounted)
            files = {'openwrt/etc/mu300/desktop-mode': 'sd' + chr(10), **installed.get('files', {})}
            openwrt_root(block / 'mmcblk1p1', (card - 2048) * SECTOR // 4096, serial, files, installed.get('links'),
                         installed.get('label', 'mu300sd'), installed.get('defaults', True))
            write(card_dir / 'mmcblk1p1' / 'dev', '179:129' + chr(10))
            (card_dir / 'mmcblk1p1' / 'holders').mkdir(parents=True, exist_ok=True)
            write(root / 'proc/self/mountinfo', '30 1 253:45 / /data rw,nosuid,nodev - f2fs /dev/block/dm-45 rw' + chr(10))
    image = spec.get('image')
    if image is not None:
        # this project's userdata image (INSTALLER-MIGRATION 2.1, A4): an ext4 file labelled mu300root with the
        # markers of a data-image installation, and the copy of an earlier one a reinstallation keeps
        path = root / 'data/mu300linux/openwrt.ext4'
        path.parent.mkdir(parents=True, exist_ok=True)
        size = image.get('bytes', 2 << 30)
        sparse(path, size)
        files = {'openwrt/etc/mu300/desktop-mode': 'data-image' + chr(10), **image.get('files', {})}
        openwrt_root(path, size // 4096, serial, files, None, 'mu300root', True)
        if image.get('backup'):
            sparse(root / 'data/mu300linux/openwrt.ext4.backup', 1 << 20, b'an earlier image' + bytes([10]))
        write(root / 'proc/self/mountinfo', '30 1 253:45 / /data rw,nosuid,nodev - f2fs /dev/block/dm-45 rw' + chr(10))
    userdata = next(n for n, (name, _, _) in enumerate(partitions, 1) if name == 'userdata')
    userdata_size = next(size for name, _, size in partitions if name == 'userdata')
    source = '/dev/block/dm-45' if encryption == 'fbe' else f'/dev/block/mmcblk0p{userdata}'
    if encryption == 'fbe':
        # the metadata-encryption mapping Android mounts: the decrypted F2FS over the whole userdata
        sparse(block / 'dm-45', userdata_size * SECTOR, f2fs_superblocks(userdata_size * SECTOR // 4096, serial))
        write(root / 'sys/class/block/dm-45/size', f'{userdata_size}\n')
        write(root / 'sys/class/block/dm-45/slaves' / f'mmcblk0p{userdata}' / 'dev', f'259:{userdata}\n')
    write(root / 'proc/mounts', f'/dev/root / ext4 ro,seclabel,relatime 0 0\n'
                                f'{source} /data f2fs rw,lazytime,seclabel,nosuid,nodev,noatime 0 0\n')
    write(root / 'proc/sys/kernel/random/boot_id', str(guid(serial + '/boot/0')) + '\n')
    (root / 'data/local/tmp').mkdir(parents=True, exist_ok=True)

    free = spec.get('free_kib', 15060292)
    total = 39747584 // 2 - 65536
    props = {
        'ro.product.model': model, 'ro.product.device': board, 'ro.board.platform': platform,
        'ro.boot.slot_suffix': '_' + slot, 'ro.boot.verifiedbootstate': 'orange', 'sys.boot_completed': '1',
        'sys.usb.config': spec.get('usb_config', 'adb'), 'sys.usb.state': spec.get('usb_config', 'adb'),
        'ro.crypto.state': 'encrypted' if encryption == 'fbe' else 'unencrypted',
        'ro.crypto.type': 'file' if encryption == 'fbe' else '', 'ro.serialno': serial,
        'ro.build.display.id': 'conformance', 'ro.boot.flash.locked': '0',
        'ro.build.fingerprint': 'ZTE/MU5352/U30Air:13/TP1A.220624.014/conformance:user/release-keys',
    }
    props.update(spec.get('props', {}))
    config = {
        'devices': [{'serial': serial, 'state': spec.get('state', 'device'), 'product': board, 'model': listed,
                     'device': board}] + spec.get('more_devices', []),
        'connectable': spec.get('connectable', []),
        'props': props,
        'level': spec.get('level', 'storage'),
        # the sandbox's user namespace has no Android shell user (uid 2000): giving a staging folder to it, which
        # Android allows, succeeds without changing anything on devices that stage Android's growth boot
        'rules': spec.get('rules', []) + ([{'re': r'chown 2000:2000 ', 'exec': True, 'label': 'staging-owner',
                                            'replace': [['chown 2000:2000 ', 'true ']]}]
                                          if spec.get('android_growth') else []) +
                 DEFAULT_RULES + (TF_RULES if tf is not None else []) +
                 (ONLINE_RULES if spec.get('online') else []),
        'df': {'/data': {'filesystem': source, 'blocks': total, 'used': total - free, 'available': free}},
    }
    openwrt = spec.get('openwrt')
    if openwrt is not None:
        # the installed OpenWrt as SSH sees it (fakessh, inside the harness's network namespace)
        # an installation into free space adds its root as the first empty table entry
        root_number = next((n for n, (name, _, _) in enumerate(partitions, 1) if name == 'mu300root'),
                           len(partitions) + 1)
        root_dev = '/dev/block/mmcblk1p1' if openwrt.get('root') == 'tf' else f'/dev/block/mmcblk0p{root_number}'
        config['ssh'] = {
            'listen': '192.168.77.1:22', 'password': openwrt.get('password', 'root'), 'host_key_seed': serial,
            'available_after_boots': openwrt.get('after_boots', 0),
            'rules': openwrt.get('rules', []) + [
                {'re': r'^cat /run/mu300/disk-dev$', 'out': root_dev + chr(10), 'label': 'disk-dev'},
                {'re': r'^test -s /etc/openwrt_release && test -x /sbin/init$', 'label': 'openwrt-usable'},
            ] + fusion_rules(root, openwrt.get('fusion'))}
    write(directory / 'files/vendor-stand-in.sh', VENDOR_STAND_IN)
    write(directory / 'files/android-image-stand-in.sh', IMAGE_STAND_IN)
    write(directory / 'files/android-write-part-stand-in.sh', WRITE_PART_STAND_IN)
    write(directory / 'files/android-write-free-stand-in.sh', WRITE_FREE_STAND_IN)
    write(directory / 'files/tf-install-worker-stand-in.sh', TF_WORKER_STAND_IN)
    if spec.get('online'):
        (root / 'devstate').mkdir(parents=True, exist_ok=True)
        write(directory / 'files/f2fs-online-stand-in.sh', F2FS_ONLINE_STAND_IN)
        os.chmod(directory / 'files/f2fs-online-stand-in.sh', 0o755)
        write(directory / 'files/f2fs-online-start.py', F2FS_ONLINE_START)
        if spec['online'] == 'probe-refused':
            write(directory / 'files/online-probe-refused', '')
        config['overlays'] = ONLINE_OVERLAYS
    if spec.get('uninstall') or spec.get('expand'):
        # the maintenance boots on reboot: the removal worker, Android's pre-mount growth, or an ordinary next
        # boot (the grown table, a recovery wipe)
        write(directory / 'files/uninstall-stand-in.py', UNINSTALL_STAND_IN.lstrip(chr(10)))
        if spec.get('growth_failures'):
            write(directory / 'files/growth-failures', str(spec['growth_failures']))
        write(directory / 'files/boot-codec.py',
              (Path(__file__).resolve().parents[1] / 'runtime/boot-codec/boot.py').read_text(encoding='utf-8'))
        config['on_reboot'] = 'python3 {{DIR}}/files/uninstall-stand-in.py {{DIR}} ' + ('b' if slot == 'a' else 'a')
    if spec.get('offline') or spec.get('online'):
        write(directory / 'files/offline-stand-in.sh', OFFLINE_STAND_IN)
        write(directory / 'files/prepare-request.py', PREPARE_REQUEST)
        write(directory / 'files/boot-codec.py',
              (Path(__file__).resolve().parents[1] / 'runtime/boot-codec/boot.py').read_text(encoding='utf-8'))
        config['on_reboot'] = 'sh {{DIR}}/files/offline-stand-in.sh {{DIR}} ' + ('b' if slot == 'a' else 'a')
    config['stand_ins'] = {'android-image.sh': 'files/android-image-stand-in.sh',
                           'android-write-part.sh': 'files/android-write-part-stand-in.sh',
                           'android-write-free.sh': 'files/android-write-free-stand-in.sh',
                           'tf-install-worker.sh': 'files/tf-install-worker-stand-in.sh'}
    (directory / 'device.json').write_text(json.dumps(config, indent=2) + '\n', encoding='utf-8')
    return config
