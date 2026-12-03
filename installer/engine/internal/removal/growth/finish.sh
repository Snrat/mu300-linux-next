#!/system/bin/sh
set -eu
base=@BASE@
[ "$(getprop ro.boot.slot_suffix)" = _@SLOT@ ]
# Preserve the actual pre-mount result across the return to original Android.
dir=/data/local/tmp/openwrt-@OPERATION@-@ID@-android-growth
mkdir -p "$dir"
chmod 700 "$dir"
for file in setup.log worker.log result; do
    [ ! -f "$base/$file" ] || cp "$base/$file" "$dir/$file"
done
[ -f "$dir/result" ] || echo 'FAILED: stock pre-mount wrapper was not invoked' > "$dir/result"
# Restore the original Android image even when growth failed; keep the
# maintenance receipts. Only our exact installed image may be replaced.
[ "$(sha256sum "$dir/android.img" | cut -d' ' -f1)" = @ANDROID_SHA@ ]
current=$(sha256sum /dev/block/by-name/@BOOT_PART@ | cut -d' ' -f1)
wanted=$(sha256sum "$dir/maintenance.img" | cut -d' ' -f1)
[ "$current" = "$wanted" ] || [ "$current" = @ANDROID_SHA@ ]
if [ "$current" != @ANDROID_SHA@ ]; then
    dd if="$dir/android.img" of=/dev/block/by-name/@BOOT_PART@ bs=1048576 conv=fsync
fi
[ "$(sha256sum /dev/block/by-name/@BOOT_PART@ | cut -d' ' -f1)" = @ANDROID_SHA@ ]
sync
setprop sys.powerctl reboot
