#!/bin/sh
# apk dependency simulation for an extension, run in the aarch64 OpenWrt 25.12.6 rootfs image
# (u30pro-rootfs:25.12.6, which carries the target's apk-tools 3.0.5).
#   depcheck.sh resolve online|offline   simulate `add <world>` on the default image's apk database
#   depcheck.sh fetch                    download the listed packages (apk checks them against the signed indexes)
#   depcheck.sh closure                  simulate with the package's own APKs only, no feeds, no network
# /w holds root/ (the default image's lib/apk/db and etc/apk), feeds, world, local/ (packages.adb and the
# built APKs), cache/ (index cache), official/ and out/. /ext is openwrt/extensions (read-only).
set -eu
cd /w
mode=${1:?mode}
apk_base="apk --root /w/root --keys-dir /w/root/etc/apk/keys --arch aarch64_generic --cache-dir /w/cache"
# The default image's own feed list must not leak into the simulation; feeds are passed explicitly.
rm -rf /w/root/etc/apk/repositories.d /w/root/etc/apk/repositories
mkdir -p /w/out /w/cache
simulate() {
    # Output is kept for the caller whatever apk says.
    if "$@" > /w/out/simulate.txt 2>&1; then
        return 0
    fi
    cat /w/out/simulate.txt
    return 1
}
case $mode in
resolve)
    age=
    if [ "${2:-online}" = online ]; then
        $apk_base --repositories-file /w/feeds update
    else
        age="--cache-max-age 99999999"
    fi
    # shellcheck disable=SC2046,SC2086
    simulate $apk_base $age --allow-untrusted --repositories-file /w/feeds --repository /w/local/packages.adb \
        --no-scripts --simulate add $(cat /w/world)
    cat /w/out/simulate.txt
    ;;
fetch)
    mkdir -p /w/out/fetched
    # shellcheck disable=SC2046
    $apk_base --cache-max-age 99999999 --repositories-file /w/feeds fetch --output /w/out/fetched $(cat /w/fetch)
    ;;
closure)
    # shellcheck disable=SC2046
    simulate $apk_base --no-network --allow-untrusted --repository /w/local/packages.adb \
        --no-scripts --simulate add $(cat /w/world)
    cat /w/out/simulate.txt
    ;;
*)
    echo "unknown mode $mode" >&2
    exit 2
    ;;
esac
