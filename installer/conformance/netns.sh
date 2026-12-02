#!/bin/bash
# Run COMMAND... in the private user and network namespace the harness made (unshare --user
# --map-root-user --net): the device's OpenWrt address 192.168.77.1 exists only here, served by the fake
# SSH of the device directory FUSION_FAKEADB_STATE. Usage: netns.sh FAKESSH COMMAND...
set -eu
export PATH="$PATH:/usr/sbin:/sbin"
fakessh=$1
shift
ip link set lo up
ip addr add 192.168.77.1/32 dev lo
"$fakessh" >"$FUSION_FAKEADB_STATE/fakessh.out" 2>"$FUSION_FAKEADB_STATE/fakessh.err" &
server=$!
for _ in $(seq 200); do
    grep -q '^listening' "$FUSION_FAKEADB_STATE/fakessh.out" 2>/dev/null && break
    sleep 0.05
done
grep -q '^listening' "$FUSION_FAKEADB_STATE/fakessh.out" || { echo 'fake ssh did not start' >&2; exit 1; }
set +e
"$@"
code=$?
kill "$server" 2>/dev/null
exit $code
