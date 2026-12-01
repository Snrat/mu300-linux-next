#!/bin/sh
# Build a host ucode for the tests: ucode with its fs, math, struct, socket, uloop, ubus and uci modules, plus ubusd
# and the ubus CLI, from the commits the OpenWrt 25.12.6 image ships (lib/apk/db/installed of
# localhost/u30pro-rootfs:25.12.6). The tests then run the production .uc code instead of skipping it.
# Needs git, cmake, a C compiler and json-c (Debian/Ubuntu: libjson-c-dev).
# usage: build-test-ucode.sh PREFIX
# Afterwards: PATH=PREFIX/bin:$PATH MU300_TEST_UBUSD=PREFIX/sbin/ubusd MU300_TEST_UBUS=PREFIX/bin/ubus
set -eu
[ "$#" -eq 1 ] || { echo "usage: $0 PREFIX" >&2; exit 2; }
mkdir -p "$1"
prefix=$(cd "$1" && pwd)
work=$prefix/src
mkdir -p "$work"

# name, repository, commit (package versions in the image)
set -- \
    libubox https://github.com/openwrt/libubox 7dd127841e82eb1cfb61185da37dde7b9bd9ba6d \
    ubus https://github.com/openwrt/ubus 24864e7840b3a02a9ef76284a373f6b2f00b8a9b \
    uci https://github.com/openwrt/uci 66127cd76c5d0bd46d5a90302cc6110f53a4e2f8 \
    ucode https://github.com/jow-/ucode 85922056ef7abeace3cca3ab28bc1ac2d88e31b1

while [ "$#" -ge 3 ]; do
    name=$1 url=$2 commit=$3
    shift 3
    src=$work/$name
    if [ "$(git -C "$src" rev-parse HEAD 2>/dev/null)" != "$commit" ]; then
        rm -rf "$src"
        git init -q "$src"
        git -C "$src" fetch -q --depth 1 "$url" "$commit"
        git -C "$src" checkout -q FETCH_HEAD
    fi
    cflags=
    case $name in
        # glibc 2.42's C23 strrchr() returns const char * for a const argument; ucode of January 2026 assigns it to
        # char * under -Werror (OpenWrt's toolchain uses an older libc). Keep it a warning.
        ucode) extra='-DNL80211_SUPPORT=OFF -DRTNL_SUPPORT=OFF -DDIGEST_SUPPORT=OFF -DZLIB_SUPPORT=OFF'
               cflags=-Wno-error=discarded-qualifiers ;;
        *) extra='-DBUILD_LUA=OFF -DBUILD_EXAMPLES=OFF' ;;
    esac
    # shellcheck disable=SC2086
    cmake -S "$src" -B "$src/build" -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$prefix" \
        -DCMAKE_PREFIX_PATH="$prefix" -DCMAKE_INSTALL_RPATH="$prefix/lib" -DCMAKE_BUILD_RPATH="$prefix/lib" \
        -DCMAKE_INSTALL_LIBDIR=lib -DCMAKE_C_FLAGS="$cflags" $extra >/dev/null
    cmake --build "$src/build" -j "$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 2)" >/dev/null
    cmake --install "$src/build" >/dev/null
done

for module in fs math struct socket uloop ubus uci; do
    "$prefix/bin/ucode" -e "import * as m from '$module'; print('$module ', type(m), '\n');" | grep -q object ||
        { echo "build-test-ucode: the $module module does not load" >&2; exit 1; }
done
echo "ucode in $prefix/bin"
