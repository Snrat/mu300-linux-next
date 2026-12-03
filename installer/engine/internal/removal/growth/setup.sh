#!/system/bin/sh
set -eu
base=@BASE@
mkdir -p "$base"
chmod 700 "$base"
exec >>"$base/setup.log" 2>&1
@STORAGE@
@UFS_ENV@
[ "$(e5_storage_identity @DISK@)" = @CID@ ]
[ "$(getprop ro.boot.slot_suffix)" = _@SLOT@ ]
[ "$(cat /sys/class/block/@NODE@/size)" = @SECTORS@ ]
@GPT_CHECKS@
# Copy both native executables before binding either target. They can be the
# same symlink target; distinct inodes are handled too. Never modify /system.
cp /system/bin/fsck.f2fs "$base/fsck.f2fs"
cp /system/bin/resize.f2fs "$base/resize.f2fs"
[ "$(sha256sum "$base/fsck.f2fs" | cut -d' ' -f1)" = @FSCK_SHA@ ]
[ "$(sha256sum "$base/resize.f2fs" | cut -d' ' -f1)" = @RESIZE_SHA@ ]
cp "$1" "$base/wrapper"
chmod 755 "$base/fsck.f2fs" "$base/resize.f2fs" "$base/wrapper"
chcon u:object_r:magisk_file:s0 "$base/wrapper" "$base/fsck.f2fs" "$base/resize.f2fs"
fsck=$(readlink -f /system/bin/fsck.f2fs)
resizer=$(readlink -f /system/bin/resize.f2fs)
mount -o bind "$base/wrapper" "$fsck"
[ "$fsck" = "$resizer" ] || mount -o bind "$base/wrapper" "$resizer"
echo 'Wrapper installed; waiting for stock decrypted pre-mount check'
