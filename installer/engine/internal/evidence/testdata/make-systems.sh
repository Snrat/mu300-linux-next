#!/bin/sh
# Makes testdata/systems.img.gz, the root TestSystems lists (INSTALLER-MIGRATION 7.6): a 2 MiB ext4 with
# 4 KiB blocks holding
#   /etc/os-release                  a system in the root itself (an early upstream Ubuntu)
#   /openwrt                         OpenWrt: os-release a relative symlink, and openwrt_release
#   /ubuntu                          Ubuntu: os-release an absolute symlink, resolved inside /ubuntu
#   /long                            os-release a symlink of more than 60 bytes (kept in a block)
#   /plain                           only openwrt_release (an older OpenWrt)
#   /escape                          os-release a symlink out of its directory: missing, not a system
#   /boot                            no etc: not a system; boot/loop a symlink to itself
#   /.mu300/boot-os                  the boot selector
# Run it on Linux with e2fsprogs; the image is the test's input, not rebuilt by the test.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
tree=$(mktemp -d)
trap 'rm -rf "$tree" "$tree.img"' EXIT
nl='
'
mkdir -p "$tree/etc" "$tree/openwrt/etc" "$tree/openwrt/usr/lib" "$tree/ubuntu/etc" "$tree/ubuntu/usr/lib" \
    "$tree/long/etc" "$tree/plain/etc" "$tree/escape/etc" "$tree/boot" "$tree/.mu300"
long=usr/lib/a-directory-name-long-enough-to-need-a-block-of-its-own
mkdir -p "$tree/long/$long"
printf 'NAME="Ubuntu"\nVERSION_ID="20.04"\nID=ubuntu\n' > "$tree/etc/os-release"
printf 'NAME="OpenWrt"\nID="openwrt"\nVERSION_ID="25.12.6"\n' > "$tree/openwrt/usr/lib/os-release"
ln -s ../usr/lib/os-release "$tree/openwrt/etc/os-release"
printf "DISTRIB_ID='OpenWrt'\nDISTRIB_RELEASE='25.12.6'\n" > "$tree/openwrt/etc/openwrt_release"
printf '# Ubuntu\nPRETTY_NAME="Ubuntu 24.04.1 LTS"\nNAME="Ubuntu"\nVERSION_ID="24.04"\nID=ubuntu\n' > "$tree/ubuntu/usr/lib/os-release"
ln -s /usr/lib/os-release "$tree/ubuntu/etc/os-release"
printf "NAME='Long'\nID=long\nVERSION_ID=1\n" > "$tree/long/$long/os-release"
ln -s "../$long/os-release" "$tree/long/etc/os-release"
printf "DISTRIB_ID='OpenWrt'\nDISTRIB_RELEASE='19.07.10'\n" > "$tree/plain/etc/openwrt_release"
ln -s ../../../openwrt/usr/lib/os-release "$tree/escape/etc/os-release"
ln -s loop "$tree/boot/loop"
printf 'kernel\n' > "$tree/boot/kernel"
printf 'openwrt\n' > "$tree/.mu300/boot-os"
mke2fs -q -F -t ext4 -b 4096 -O ^metadata_csum -U 5e7e3a1c-0000-4000-8000-000000000001 \
    -E root_owner=0:0,nodiscard -L mu300root -d "$tree" "$tree.img" 512
gzip -9n < "$tree.img" > "$here/systems.img.gz"
