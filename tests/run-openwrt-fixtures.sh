#!/bin/sh
# Run host tests with OpenWrt-style ownership and xattrs in temporary storage.
set -eu
[ "$#" -gt 0 ] || { echo "Usage: sh tests/run-openwrt-fixtures.sh TEST_COMMAND ..." >&2; exit 2; }

# Keep UNIX socket paths short and leave the caller's real /tmp untouched.
scratch=$(mktemp -d /tmp/openwrt-test.XXXXXXXX)
cleanup() {
    rm -f "$scratch/root.ext4"
    rmdir "$scratch/root" "$scratch"
}
mkdir "$scratch/root"
trap cleanup EXIT
truncate -s 2G "$scratch/root.ext4"
mkfs.ext4 -q -m 0 -O ^has_journal "$scratch/root.ext4"

# A mapped UID 0 can exercise real chown(). The fresh ext4 image does not
# inherit the host's SELinux labels and still supports real user xattrs.
unshare --user --map-root-user --mount sh -eu -c '
    scratch=$1
    shift
    fuse2fs -o fakeroot "$scratch/root.ext4" "$scratch/root"
    trap '\''fusermount3 -u "$scratch/root"'\'' EXIT
    export TMPDIR="$scratch/root"
    "$@"
' sh "$scratch" "$@"
