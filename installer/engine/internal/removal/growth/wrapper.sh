#!/system/bin/sh
set -eu
base=@BASE@
name=${0##*/}
case "$name" in fsck.f2fs|resize.f2fs) ;; *) exit 70 ;; esac
# Preserve stock invocation for other filesystems/devices. The real program
# lives under its original basename, including separate resize executables.
device=
for arg do device=$arg; done
case "$device" in /*) device=$(readlink -f "$device") ;; esac
node=${device##*/}
if [ @MAPPING@ = raw ]; then
    [ "$node" = @NODE@ ] || exec "$base/$name" "$@"
else
    if ! [ -d "/sys/class/block/$node/dm" ] ||
       [ "$(ls /sys/class/block/$node/slaves)" != @NODE@ ]; then
        exec "$base/$name" "$@"
    fi
fi
exec >>"$base/worker.log" 2>&1
echo "Android pre-mount: $name $node"
fail() { echo "FAILED: $*" > "$base/result"; exit 71; }
[ "$(blockdev --getsize64 "$device")" = @TARGET@ ] || fail mapper-size
number=$(cat "/sys/class/block/$node/dev")
for mounts in /proc/self/mountinfo /proc/1/mountinfo; do
    ! awk -v n="$number" '$3==n {found=1} END {exit !found}' "$mounts" || fail mapper-mounted
done
measure() {
    dd if="$device" of="$base/super" bs=1024 skip=1 count=1 2>/dev/null
    [ "$(wc -c < "$base/super")" = 1024 ] || fail short-super
    [ "$(od -An -tx1 -N4 "$base/super" | tr -d ' \n')" = 1020f5f2 ] || fail magic
    [ "$(od -An -tx1 -j108 -N16 "$base/super" | tr -d ' \n')" = @UUID@ ] || fail filesystem-identity
    [ "$(od -An -tu4 -j16 -N4 "$base/super" | tr -d ' \n')" = 12 ] || fail block-size
    set -- $(od -An -tu4 -j36 -N8 "$base/super")
    bytes=$(( ($1 + ($2 << 32))*4096 ))
    [ "$bytes" -ge @BEFORE@ ] && [ "$bytes" -le @TARGET@ ] || fail filesystem-size
}
measure
if [ "$name" = fsck.f2fs ]; then
    "$base/fsck.f2fs" "$@" || { rc=$?; fail "stock-fsck-$rc"; }
fi
measure
if [ "$bytes" -lt @MINIMUM@ ]; then
    # Explicit size; never inherit a caller's safe-shrink or reserved-size flags.
    sector=$(blockdev --getss "$device")
    case "$sector" in 512|4096) ;; *) fail logical-sector-size ;; esac
    [ "$((@TARGET@ % sector))" = 0 ] || fail target-alignment
    "$base/resize.f2fs" -t "$((@TARGET@ / sector))" "$device" </dev/null || { rc=$?; fail "stock-resize-$rc"; }
fi
measure
[ "$bytes" -ge @MINIMUM@ ] || fail filesystem-not-grown
sync
echo GROWTH_VERIFIED > "$base/result"
