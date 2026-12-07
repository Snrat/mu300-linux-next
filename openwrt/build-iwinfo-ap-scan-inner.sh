#!/bin/sh
set -eu
export FORCE_UNSAFE_CONFIGURE=1
cd /build/openwrt
[ "$(git rev-parse HEAD)" = "$(git rev-parse 'v25.12.6^{commit}')" ]
P=package/network/utils/iwinfo
# The openwrt-25.12 branch's a262c82c74 (2026-12-05): iwinfo 2026-11-28, whose packages the feed carries since.
# Upstream changed only devices.txt (device ids) after 66bdd1a0; the C sources the AP scan patch edits are the same.
# The buildroot is a reused volume and keeps this edit: a later run finds the Makefile already on c67b30a5.
if grep -q '^PKG_SOURCE_VERSION:=66bdd1a071895d91babc9b9228bb84626bbce226$' "$P/Makefile"; then
    grep -q '^PKG_SOURCE_DATE:=2026-05-26$' "$P/Makefile"
    grep -q '^PKG_MIRROR_HASH:=e58dab2e33c52b0c217134e81b3ba5376b7a3b57dc1885edf62826573d9f6292$' "$P/Makefile"
    sed -i -e 's/^PKG_SOURCE_DATE:=2026-05-26$/PKG_SOURCE_DATE:=2026-11-28/' \
        -e 's/^PKG_SOURCE_VERSION:=66bdd1a071895d91babc9b9228bb84626bbce226$/PKG_SOURCE_VERSION:=c67b30a5bcc2c57ba2d7c6ade3b45f63a562fe10/' \
        -e 's/^PKG_MIRROR_HASH:=e58dab2e33c52b0c217134e81b3ba5376b7a3b57dc1885edf62826573d9f6292$/PKG_MIRROR_HASH:=4b14c2df1e273acf187558ac847a7327da7a1be895b685c04adb9dcaf44ae7cf/' \
        "$P/Makefile"
fi
grep -q '^PKG_SOURCE_DATE:=2026-11-28$' "$P/Makefile"
grep -q '^PKG_SOURCE_VERSION:=c67b30a5bcc2c57ba2d7c6ade3b45f63a562fe10$' "$P/Makefile"
grep -q '^PKG_MIRROR_HASH:=4b14c2df1e273acf187558ac847a7327da7a1be895b685c04adb9dcaf44ae7cf$' "$P/Makefile"
sed -i 's/^PKG_RELEASE:=.*/PKG_RELEASE:=1001/' "$P/Makefile"
grep -q '^CONFIG_PACKAGE_libiwinfo=m$' .config || printf '\nCONFIG_PACKAGE_libiwinfo=m\n' >> .config
make defconfig
make "$P/prepare" V=s
source_dir=$(find build_dir/target-* -mindepth 1 -maxdepth 1 -type d -name 'libiwinfo-2026.11.28~c67b30a5')
[ -n "$source_dir" ] && [ "$(printf '%s\n' "$source_dir" | wc -l)" = 1 ]
python3 /src/patch-iwinfo-ap-scan.py "$source_dir"
# A new backend revision edits the prepared C file. Invalidate the package's
# build dependency through its own prepare stamp, retaining source/tool caches.
for stamp in "$source_dir"/.prepared_*; do
    [ -f "$stamp" ] && touch "$stamp"
done
make -j"$JOBS" "$P/compile" V=s
apk=$(find bin -type f -name 'libiwinfo20230701-2026.11.28~c67b30a5-r1001.apk')
[ -n "$apk" ] && [ "$(printf '%s\n' "$apk" | wc -l)" = 1 ]
# /out holds this step's one library: the one an earlier source version left there is replaced, not kept beside it
rm -f /out/libiwinfo20230701-*.apk
cp "$apk" /out/
(cd /out && sha256sum libiwinfo20230701-2026.11.28~c67b30a5-r1001.apk > SHA256SUMS)
printf '%s\n' "$BUILD_ID" > /out/build-id
