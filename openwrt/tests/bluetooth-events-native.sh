#!/bin/sh
# The Bluetooth event bridge (events.uc) against a fake daemon socket; isolated container, no Bluetooth.
# The lease and the poll deadline are shortened in a copy; everything else is the shipped script.
set -eu
root=/tmp/bt-fixture
mkdir -p "$root" /var/run/ubus
sed -e 's/^const AUTH_LEASE = 30000;$/const AUTH_LEASE = 4000;/' \
    -e 's/^const POLL_DEADLINE = 27000;$/const POLL_DEADLINE = 1500;/' /bt/events.uc > "$root/events.uc"
grep -qx 'const AUTH_LEASE = 4000;' "$root/events.uc"
grep -qx 'const POLL_DEADLINE = 1500;' "$root/events.uc"
ubusd > "$root/bus.log" 2>&1 & bus=$!
trap 'kill ${bridge:-} ${feed:-} ${sub:-} "$bus" 2>/dev/null || true' EXIT
for i in 1 2 3 4 5; do [ ! -S /var/run/ubus/ubus.sock ] || break; sleep 1; done
ucode /tests/bluetooth-feed.uc "$root/control.sock" "$root/requests" > "$root/feed.log" 2>&1 & feed=$!
for i in 1 2 3 4 5; do [ ! -S "$root/control.sock" ] || break; sleep 1; done
test -S "$root/control.sock" || { cat "$root/feed.log"; exit 1; }
UNISOC_BT_EVENTS_SOCKET="$root/control.sock" ucode "$root/events.uc" > "$root/bridge.log" 2>&1 & bridge=$!
for i in 1 2 3 4 5 6 7 8 9 10; do ! ubus list unisoc-bluetooth-events >/dev/null 2>&1 || break; sleep 1; done
requests() { if [ -f "$root/requests" ]; then wc -l < "$root/requests"; else echo 0; fi; }
updates() { n=$(grep -c '"update"' "$1" 2>/dev/null) || true; echo "${n:-0}"; }
wait_updates() {  # wait_updates FILE N: up to 8 s
 for i in 1 2 3 4 5 6 7 8; do [ "$(updates "$1")" -ge "$2" ] && return 0; sleep 1; done
 echo "$1: $(updates "$1") updates, expected $2"; cat "$root/bridge.log" "$root/requests" 2>/dev/null; exit 1
}
[ "$(requests)" -eq 0 ] || { echo 'polled the daemon without a subscriber'; exit 1; }
# A subscriber gets the first answer; the daemon holds the second poll, the deadline ends it and the third answer
# arrives as well. The first answer used to disable the deadline, and the bridge waited on poll 2 for good.
ubus subscribe unisoc-bluetooth-events > "$root/one" 2>&1 & sub=$!
wait_updates "$root/one" 2
kill "$sub"; sub=
# Nobody subscribed: the daemon is not polled.
sleep 2; before=$(requests); sleep 3
[ "$(requests)" -eq "$before" ] || { echo 'kept polling after the last subscriber left'; exit 1; }
# A subscriber after every one left gets events again. The leave used to disable the feed and the lease, and
# no later page got an event until the bridge restarted (seen on the U30 Air).
ubus subscribe unisoc-bluetooth-events > "$root/two" 2>&1 & sub=$!
wait_updates "$root/two" 1
# The auth lease republishes the object; a subscriber after it gets events, and the bridge is still running.
sleep 5
kill "$sub"; sub=
kill -0 "$bridge" 2>/dev/null || { echo 'the bridge exited'; cat "$root/bridge.log"; exit 1; }
ubus subscribe unisoc-bluetooth-events > "$root/three" 2>&1 & sub=$!
wait_updates "$root/three" 1
kill "$sub"; sub=
# The daemon answers every poll at once here, and every answer is one more wait that ends. ucode keeps nothing of it: a
# copy of the bridge reports the number of objects it holds, gc('count'), five times a second.
{ echo "import * as fs from 'fs';"
  sed -e 1d -e 's/const AUTH_LEASE = 4000;/const AUTH_LEASE = 600000;/' -e '/^uloop.run();$/d' "$root/events.uc"
  echo "let probe; probe = uloop.timer(200, function() { fs.writefile('$root/objects', gc('count')); probe.set(200); });"
  echo 'uloop.run();'
} > "$root/counted.uc"
kill "$bridge"; wait "$bridge" 2>/dev/null || true
UNISOC_BT_EVENTS_SOCKET="$root/control.sock" ucode "$root/counted.uc" > "$root/bridge.log" 2>&1 & bridge=$!
for i in 1 2 3 4 5 6 7 8 9 10; do ! ubus list unisoc-bluetooth-events >/dev/null 2>&1 || break; sleep 1; done
ubus subscribe unisoc-bluetooth-events > /dev/null 2>&1 & sub=$!
objects_after() {  # objects_after N: the objects once the daemon has had N more requests, up to 60 s
 want=$(($(requests) + $1)) i=0
 while [ "$(requests)" -lt "$want" ]; do i=$((i + 1)); [ $i -le 60 ] || { echo 'the polls are too slow' >&2; cat "$root/bridge.log" >&2; exit 1; }; sleep 1; done
 sleep 1; cat "$root/objects"
}
first=$(objects_after 100); last=$(objects_after 1000)
echo "objects: $first, after 1000 more events $last"
[ $((last - first)) -lt 50 ] || { echo 'the bridge keeps something for every event'; exit 1; }
kill "$sub"; sub=
echo 'PASS bridge: a held poll ends at the deadline, no polling without subscribers, resubscribe, auth lease, memory'
