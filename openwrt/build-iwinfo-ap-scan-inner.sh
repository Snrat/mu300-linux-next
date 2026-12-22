#!/bin/sh
set -eu
export FORCE_UNSAFE_CONFIGURE=1
cd /build/openwrt
[ "$(git rev-parse HEAD)" = "$(git rev-parse 'v25.12.6^{commit}')" ]
P=package/network/utils/iwinfo
# The release tag's package brought to the branch's b0bd55820 (iwinfo 2026-12-16), whose packages the feed carries.
# The buildroot is a reused volume that keeps what an earlier build changed there, so the package starts from the tag.
rm -rf "$P"
git checkout -q HEAD -- "$P"
git apply /src/openwrt-25.12-iwinfo.patch
grep -q '^PKG_SOURCE_VERSION:=fddb86425d7ac61b7366a43236647ab7756768cc$' "$P/Makefile"
sed -i 's/^PKG_RELEASE:=.*/PKG_RELEASE:=1001/' "$P/Makefile"
grep -q '^CONFIG_PACKAGE_libiwinfo=m$' .config || printf '\nCONFIG_PACKAGE_libiwinfo=m\n' >> .config
make defconfig
make "$P/prepare" V=s
source_dir=$(find build_dir/target-* -mindepth 1 -maxdepth 1 -type d -name 'libiwinfo-2026.12.16~fddb8642')
[ -n "$source_dir" ] && [ "$(printf '%s\n' "$source_dir" | wc -l)" = 1 ]
python3 /src/patch-iwinfo-ap-scan.py "$source_dir"
# A new backend revision edits the prepared C file. Invalidate the package's
# build dependency through its own prepare stamp, retaining source/tool caches.
for stamp in "$source_dir"/.prepared_*; do
    [ -f "$stamp" ] && touch "$stamp"
done
make -j"$JOBS" "$P/compile" V=s
apk=$(find bin -type f -name 'libiwinfo20230701-2026.12.16~fddb8642-r1001.apk')
[ -n "$apk" ] && [ "$(printf '%s\n' "$apk" | wc -l)" = 1 ]
# /out holds this step's one library: the one an earlier source version left there is replaced, not kept beside it
rm -f /out/libiwinfo20230701-*.apk
cp "$apk" /out/
(cd /out && sha256sum libiwinfo20230701-2026.12.16~fddb8642-r1001.apk > SHA256SUMS)
printf '%s\n' "$BUILD_ID" > /out/build-id
