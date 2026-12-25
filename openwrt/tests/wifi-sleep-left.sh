# Sourced after the real service and mock netifd/hostapd are ready: connections that departed clients leave behind.
root="$base/root"; time=1000
printf '#!/bin/sh\ncp "$2" %s/rules.$(ls %s | grep -c "^rules")\n[ ! -e %s/nft-fails ]\n' "$base" "$base" "$base" > "$base/nft"; chmod +x "$base/nft"
at() { time=$1; printf '%s 0' "$time" > "$root/proc/uptime"; refresh; }
same() { [ "$2" = "$3" ] || { cat "$base/daemon.log"; echo "$1: expected $3 got $2"; exit 1; }; }
# what nft was given so far, one letter each: w only notes new connections, c closes the older ones, r removes both
given() { for f in $(ls "$base" | grep '^rules' | sort -t. -k2n); do if grep -q 'reject with tcp reset' "$base/$f"; then printf c; elif grep -q opened "$base/$f"; then printf w; else printf r; fi; done; }
anew() { rm -f "$base"/rules.*; }
bytes() { mkdir -p "$root/sys/class/net/sipa_eth8/statistics"; printf '%s' "$1" > "$root/sys/class/net/sipa_eth8/statistics/rx_bytes"; printf 0 > "$root/sys/class/net/sipa_eth8/statistics/tx_bytes"; }
clients() { ubus call fixture set "{\"clients\":$1}" >/dev/null; sleep 1; }
key() { ubus send unisoc.wifi-wake '{}'; sleep 1; }
power_event() { ubus send unisoc.wifi-power '{}'; sleep 1; }
cellular='{"table":254,"type":1,"oif":"sipa_eth8"}'
printf '[%s]' "$cellular" > "$base/routes"; bytes 5000
printf '{"interface":[{"interface":"lan","up":true,"l3_device":"br-lan"},{"interface":"wan","up":true,"l3_device":"sipa_eth8"}]}' > "$base/dump"
ucode /tests/wifi-sleep-interfaces.uc "$base/dump" > "$base/interfaces.log" 2>&1 & interfaces=$!; sleep 1
printf ' option network lan\n' >> "$base/config/wireless"
clock() { [ ! -e "$base/ntpd-log" ] || tr '\n' ' ' < "$base/ntpd-log"; rm -f "$base/ntpd-log"; }
touch "$base/ntpd-runs"
rules="$base/run/left-behind.nft"; usb="$root/sys/bus/usb/devices/1-1"
ubus call unisoc.wifi-sleep set '{"poweroff":0,"low":false}' >/dev/null

# The hotspot falls asleep after five minutes: from then on new connections are noted, and 15 s later the others closed.
at 1301; check sleeping true; same 'asleep' "$(given)" w
bytes 9000; at 1315; same '14 seconds' "$(given)" w
at 1317; same '16 seconds' "$(given)" wc; test -s "$rules"
grep -q 'elements = { "sipa_eth8" }' "$base/rules.1"; grep -q '"sipa_eth8" timeout 60s' "$base/rules.1"; grep -q 'iifname != { "br-lan" } oifname != { "br-lan" } accept' "$base/rules.1"
same 'the log' "$(tail -n 1 "$base/daemon.log")" 'wifi-sleep: nobody is here: connections left behind on sipa_eth8 are closed'
at 9000; same 'once' "$(given)" wc; same 'the time service' "$(clock)" 'stop '
# A key: the rules are gone before the hotspot is back.
key; check sleeping false; same 'a key' "$(given)" wcr; [ ! -e "$rules" ]; refresh; sleep 1; same 'and the time, once' "$(clock)" 'start '; [ ! -e "$base/run/sysntpd-stopped" ]

# Somebody's data is still moving: not now, and again after ten minutes.
anew; at 9302; check sleeping true; bytes 200000; at 9318; same 'a transfer' "$(given)" wr; [ ! -e "$rules" ]; same 'needs the time' "$(clock)" ''
at 9917; same 'still waiting' "$(given)" wr; at 9919; bytes 210000; at 9935; same 'the transfer is over' "$(given)" wrwc
# Input power ends it, whoever wakes the hotspot.
mkdir -p "$root/sys/class/power_supply/usb"; printf USB > "$root/sys/class/power_supply/usb/type"; printf 1 > "$root/sys/class/power_supply/usb/online"
power_event; check state power; same 'power' "$(given)" wrwcr
at 20000; same 'on power' "$(given)" wrwcr
printf 0 > "$root/sys/class/power_supply/usb/online"; power_event

# What works without the hotspot keeps them open: a USB network adapter here, Bluetooth and updates the same way.
anew; mkdir -p "$usb"; at 20301; check sleeping true; at 20317; same 'a USB adapter' "$(given)" ''
rmdir "$usb"; at 20902; at 20918; same 'the adapter is gone' "$(given)" wc
# One that comes later is noticed as well, and what it leaves behind is closed in its turn.
power_event; same 'only the battery' "$(given)" wc
mkdir "$usb"; power_event; same 'an adapter arrives' "$(given)" wcr; at 21519; same 'and stays' "$(given)" wcr
rmdir "$usb"; at 22120; at 22136; same 'and goes' "$(given)" wcrwc
# No way to the Internet: nothing to close, and the question comes again. Two ways: both, and UDP is not held back.
key; anew; printf '[]' > "$base/routes"
at 22437; check sleeping true; at 22453; same 'offline' "$(given)" ''
printf '[%s,{"table":254,"type":1,"oif":"wg0","dst":"::/0"},{"table":81,"type":1,"oif":"tun1"},{"table":254,"type":1,"oif":"tun2","dst":"10.0.0.0/8"},{"table":254,"type":7,"oif":"lo"}]' "$cellular" > "$base/routes"
at 23038; at 23054; same 'online again' "$(given)" wc; grep -q 'elements = { "sipa_eth8", "wg0" }' "$base/rules.1"; ! grep -q 'timeout 60s' "$base/rules.1"
printf '[%s]' "$cellular" > "$base/routes"

# A hotspot that never sleeps, one that sleeps later than that, and one switched off by hand: ten minutes.
key; ubus call unisoc.wifi-sleep set '{"minutes":0}' >/dev/null; sleep 1; clients 1; anew
at 30000; same 'a client' "$(given)" ''; clients 0; at 30599; same 'almost' "$(given)" ''
at 30601; at 30617; check sleeping false; check state idle; same 'never sleeps' "$(given)" wc; clock >/dev/null
clients 1; same 'a client is back' "$(given)" wcr; same 'with the time' "$(clock)" 'start '; clients 0; at 30900; clients 1; clients 0; at 31300; at 31320; same 'the wait starts anew' "$(given)" wcr
clients 1; anew; ubus call unisoc.wifi-sleep set '{"minutes":60}' >/dev/null; sleep 1; clients 0
at 31921; at 31937; check sleeping false; same 'before it sleeps' "$(given)" wc; at 34921; check sleeping true; same 'and not again' "$(given)" wc
key; clients 1; anew; printf " option disabled 1\n" >> "$base/config/wireless"
ubus call network.wireless down '{"device":"radio0"}' >/dev/null; ubus call unisoc.wifi-sleep manual '{}' >/dev/null; sleep 1; check state off
at 35522; at 35538; same 'switched off by hand' "$(given)" wc
sed -i '/option disabled/d' "$base/config/wireless"; ubus call network.wireless up '{"device":"radio0"}' >/dev/null; ubus call unisoc.wifi-sleep manual '{}' >/dev/null; sleep 1
same 'switched on again' "$(given)" wcr; clients 0
# A time service that does not run (the user switched it off) is left alone.
sleep 2; rm "$base/ntpd-runs"; clock >/dev/null
# A device that forwards messages keeps its UDP, too.
ubus call unisoc.wifi-sleep set '{"minutes":5}' >/dev/null; sleep 1; anew
mkdir -p "$root/etc/unisoc-modem/forward"; printf '{"enabled":1}' > "$root/etc/unisoc-modem/forward/config.json"
at 35839; check sleeping true; at 35855; same 'forwarding' "$(given)" wc; same 'no time service' "$(clock)" ''; ! grep -q 'timeout 60s' "$base/rules.1"; rm -r "$root/etc/unisoc-modem"

# nft refuses: said once, nothing else changes, and what may be left of it is removed later on.
key; anew; touch "$base/nft-fails"
at 36156; check sleeping true; at 36172; at 37000; same 'nft fails' "$(given)" wr; check sleeping true; test -e "$rules"
same 'and is told' "$(tail -n 1 "$base/daemon.log")" 'wifi-sleep: nft did not take the rules for connections left behind'
rm "$base/nft-fails"; key; same 'removed after all' "$(given)" wrr; [ ! -e "$rules" ]
# A service that died leaves them to the next one; stopping removes them.
touch "$base/ntpd-runs"; anew; at 37301; at 37317; same 'before the crash' "$(given)" wc; same 'stopped before it' "$(clock)" 'stop '
kill -9 "$daemon"; wait "$daemon" 2>/dev/null || true; start; same 'after the crash' "$(given)" wcr; [ ! -e "$rules" ]; same 'and started after it' "$(clock)" 'start '
at 37618; at 37634; same 'again' "$(given)" wcrwc
clock >/dev/null; kill "$daemon"; wait "$daemon"; daemon=; same 'stopped' "$(given)" wcrwcr; same 'the time goes on' "$(clock)" 'start '; [ ! -e "$base/run/sysntpd-stopped" ]
kill "$interfaces"
echo 'PASS left behind: asleep, never asleep, off by hand, transfers, adapters, two uplinks, offline, forwarding, the time service, failures and restarts'
