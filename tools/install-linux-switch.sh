#!/bin/sh
# Install the "mu300-linux" root command on the connected device (rooted Android, adb + su; any root manager:
# Magisk, KernelSU or APatch). Nothing here is a Magisk module and nothing is mounted into the system.
#   tools/install-linux-switch.sh            install (or update) /data/adb/mu300/mu300-linux and its bootchain.sh
#   tools/install-linux-switch.sh --remove   remove /data/adb/mu300 again
#
# Afterwards, on the device:   su -c /data/adb/mu300/mu300-linux            switch to Linux now
#                              su -c '/data/adb/mu300/mu300-linux status'   what is on each slot, writes nothing
# The command only ever writes the 32-byte bootloader_control block in misc (see docs/ANDROID-LINUX-SWITCH.zh-CN.md).
#
# Nothing here is fatal for an installation: if the copy fails, this prints why and exits 0 (a failed removal exits 0
# too); ./install.sh from a computer still starts Linux.
set -u
TOP=$(cd "$(dirname "$0")/.." && pwd)
DEST=/data/adb/mu300
TMP=/data/local/tmp/mu300-linux-switch

su_do() { adb shell "su -c '$1'" </dev/null 2>/dev/null | tr -d '\r'; }
skip() { echo "on-device switch not installed: $*" >&2; exit 0; }

[ "$(su_do 'id -u')" = 0 ] || skip "no root (su) on this device"

if [ "${1:-}" = --remove ]; then
    su_do "rm -rf $DEST $TMP" >/dev/null
    # the old Magisk module of earlier releases: Magisk removes it on the next boot
    su_do "[ -d /data/adb/modules/mu300_linux_switch ] && touch /data/adb/modules/mu300_linux_switch/remove" >/dev/null
    echo "removed $DEST (and marked an old mu300_linux_switch Magisk module for removal)"
    exit 0
fi

SWITCH=$TOP/tools/android-linux-switch.sh
CHAIN=$TOP/tools/android-bootchain.sh
[ -f "$SWITCH" ] && [ -f "$CHAIN" ] || skip "$SWITCH or $CHAIN is missing"

adb shell "rm -rf $TMP; mkdir -p $TMP" </dev/null >/dev/null 2>&1
adb push "$SWITCH" "$TMP/mu300-linux" >/dev/null 2>&1 || skip "adb push failed"
adb push "$CHAIN" "$TMP/bootchain.sh" >/dev/null 2>&1 || skip "adb push failed"

# cp (not mv) so the files get the context of /data/adb, then rename within that directory
su_do "mkdir -p $DEST && chown 0:0 $DEST && chmod 700 $DEST && cp $TMP/mu300-linux $DEST/mu300-linux.new && cp $TMP/bootchain.sh $DEST/bootchain.sh.new && chown 0:0 $DEST/mu300-linux.new $DEST/bootchain.sh.new && chmod 700 $DEST/mu300-linux.new $DEST/bootchain.sh.new && mv $DEST/bootchain.sh.new $DEST/bootchain.sh && mv $DEST/mu300-linux.new $DEST/mu300-linux && sync; rm -rf $TMP" >/dev/null

want=$(sha256sum "$SWITCH" | cut -d' ' -f1)
have=$(su_do "sha256sum $DEST/mu300-linux" | cut -d' ' -f1)
[ "$want" = "$have" ] || skip "the copy in $DEST does not match (device answered '$have')"
echo "installed: su -c $DEST/mu300-linux starts Linux (status and --dry-run write nothing)"
