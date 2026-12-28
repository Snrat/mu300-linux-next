# Sourced after the real service and mock netifd/hostapd are ready: the U30 Pro, whose keys reach the service through its
# screen program and whose standby power-off is off until the user has set it.
root="$base/root"; mkdir -p "$root/etc/mu300"
printf 'u30pro\n' > "$root/etc/mu300/platform"; printf 'u30pro\n' > "$root/etc/mu300/model"
printf 80 > "$root/sys/class/power_supply/battery/capacity"
printf '#!/bin/sh\necho off >> %s/off\n' "$base" > "$base/poweroff"; chmod +x "$base/poweroff"
# what every image's configuration holds: nobody has chosen these
printf " option standby_poweroff_minutes 120\n option standby_low_battery 1\n" >> "$base/config/unisoc_modem"
time=1000
at() { time=$1; printf '%s 0' "$time" > "$root/proc/uptime"; refresh; sleep 2; }
offs() { [ ! -e "$base/off" ] || wc -l < "$base/off"; }
same() { [ "$2" = "$3" ] || { cat "$base/status" "$base/daemon.log"; echo "$1: expected $3 got $2"; exit 1; }; }
null() { ubus -t 2 call unisoc.wifi-sleep get '{}' > "$base/status"; grep -Eq "\"$1\":[[:space:]]*null" "$base/status" || { cat "$base/status"; echo "$1 is not null"; exit 1; }; }
panel() { ubus call fixture set "{\"panel\":\"$1\"}" >/dev/null; sleep 1; }
wake() { ubus send u30pro.panel.request '{"request":"wifi_wake"}'; sleep 1; }
sleeps() { wake; at $((time+301)); check sleeping true; }
saved() { sed -n "s/.*option $1 '\{0,1\}\([^']*\)'\{0,1\}$/\1/p" "$base/config/unisoc_modem"; }
again() { rm -f "$base/off"; kill -9 "$daemon"; wait "$daemon" 2>/dev/null || true; start; sleep 1; }
printf " option standby_test 1\n" >> "$base/config/unisoc_modem"
again

# No program that reads the keys, or one that cannot: the hotspot would not come back, so it does not go.
check state unknown; at $((time+10000)); check sleeping false; null remaining
panel deaf; check state unknown; at $((time+10000)); check sleeping false
panel dark; check state idle; check remaining 300
at $((time+301)); check sleeping true
wake; check sleeping false; check state idle
# It ends while the hotspot sleeps: back at once. A restarted one begins a new wait.
at $((time+301)); check sleeping true; panel none; check sleeping false; check state unknown
panel dark; check state idle; check remaining 300; at $((time+301)); check sleeping true; wake; check sleeping false

# Off until the user has set it, whatever the image's configuration says.
check poweroff 0; check low false; sleeps; null off_in
printf 5 > "$root/sys/class/power_supply/battery/capacity"; ubus send unisoc.wifi-power '{}'; sleep 2
at $((time+200000)); check sleeping true; same 'never asked for' "$(offs)" ''
ubus call unisoc.wifi-sleep set '{"minutes":5}' >/dev/null; sleep 1          # the screen's menu names the minutes only
check poweroff 0; check low false; same 'not chosen' "$(saved standby_chosen)" ''
# One of the two switched on leaves the other off; the battery's percentage comes with the battery history's event.
printf 15 > "$root/sys/class/power_supply/battery/capacity"
ubus call unisoc.wifi-sleep set '{"low":true}' >/dev/null; sleep 1
check poweroff 0; check low true; same 'chosen' "$(saved standby_chosen)" 1; same 'the other one' "$(saved standby_poweroff_minutes)" 0
sleeps; at $((time+3600)); same '15 % is enough' "$(offs)" ''
printf 14 > "$root/sys/class/power_supply/battery/capacity"; ubus send unisoc.wifi-power '{}'; sleep 3
same 'low battery' "$(offs)" 1
again; printf 80 > "$root/sys/class/power_supply/battery/capacity"
check poweroff 0; check low true                                             # the choice is kept
ubus call unisoc.wifi-sleep set '{"poweroff":120,"low":false}' >/dev/null; sleep 1; check poweroff 120; check low false

# The hotspot does not go while somebody is before the lit, unlocked screen: it waits once more.
wake; panel lit; at $((time+301)); check sleeping false; check remaining 300
panel locked; at $((time+299)); check sleeping false; at $((time+2)); check sleeping true; panel dark

# Somebody before the lit, unlocked screen keeps the device on; a lit but locked one is a call or a notice.
sleeps; panel lit; at $((time+7200)); same 'at the screen' "$(offs)" ''; check off_in 7200
same 'why' "$(tail -n 1 "$base/daemon.log")" 'wifi-sleep: standby, but the device stays on: screen'
panel locked; at $((time+7200)); same 'locked' "$(offs)" 1
kill "$daemon"; wait "$daemon"; daemon=
echo 'PASS U30 Pro: keys through the screen program, power-off only when chosen, low battery, somebody at the screen'
