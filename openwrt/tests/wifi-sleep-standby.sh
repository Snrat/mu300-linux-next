# Sourced after the real service and mock netifd/hostapd are ready: the device switches itself off in standby.
root="$base/root"; mkdir -p "$root/etc"
printf 80 > "$root/sys/class/power_supply/battery/capacity"
printf '#!/bin/sh\necho off >> %s/off\n[ ! -e %s/off-fails ]\n' "$base" "$base" > "$base/poweroff"
chmod +x "$base/poweroff"
time=1000
at() { time=$1; printf '%s 0' "$time" > "$root/proc/uptime"; refresh; sleep 2; }   # a wait that is over ends one second later
offs() { [ ! -e "$base/off" ] || wc -l < "$base/off"; }
same() { [ "$2" = "$3" ] || { cat "$base/status" "$base/daemon.log"; echo "$1: expected $3 got $2"; exit 1; }; }
null() { ubus -t 2 call unisoc.wifi-sleep get '{}' > "$base/status"; grep -Eq "\"$1\":[[:space:]]*null" "$base/status" || { cat "$base/status"; echo "$1 is not null"; exit 1; }; }
wake() { ubus call unisoc.wifi-sleep wake '{}' >/dev/null; sleep 1; }
sleeps() { wake; at $((time+301)); check sleeping true; }                          # a new standby from now on
again() { rm -f "$base/off"; kill -9 "$daemon"; wait "$daemon" 2>/dev/null || true; start; sleep 1; }
power_event() { ACTION=change sh /hooks/power_supply/90-unisoc-wifi-sleep; sleep 1; }

# A configuration from before this feature: two hours, and early below 15 %.
check poweroff 120; check low true; null off_in; null kept; null last
sleeps
check off_in 7200; check off_reason standby
at $((time+7199)); check off_in 1; same 'before the time' "$(offs)" ''
# A key within the last second: the hotspot is back and nothing switches off.
printf '%s 0' "$((time+1))" > "$root/proc/uptime"; ubus send unisoc.wifi-wake '{}'; sleep 3
check sleeping false; null off_in; same 'after a key' "$(offs)" ''
at $((time+299)); check sleeping false; same 'awake' "$(offs)" ''
# Nobody comes back: once, orderly, with the hotspot left down for the shutdown.
at $((time+2)); check sleeping true; at $((time+7200))
same 'two hours' "$(offs)" 1
ups=$(ubus call fixture get '{}' | grep -c 'up:radio0' || true)
ubus send unisoc.wifi-wake '{}'; ubus call unisoc.wifi-sleep wake '{}' >/dev/null; sleep 1; check sleeping true     # too late
at $((time+7200)); same 'only once' "$(offs)" 1
kill "$daemon"; wait "$daemon"
same 'hotspot stays down' "$(ubus call fixture get '{}' | grep -c 'up:radio0' || true)" "$ups"
same 'the log' "$(tail -n 1 "$base/daemon.log")" 'wifi-sleep: switching off (standby) after 120 minutes of standby, battery 80 %'
start; check last.reason standby; check last.capacity 80; rm "$base/off"

# Low battery: from the tenth minute of standby on, also when it falls later. 15 % is not below 15 %.
printf 15 > "$root/sys/class/power_supply/battery/capacity"
sleeps; check off_reason standby
printf 14 > "$root/sys/class/power_supply/battery/capacity"; power_event
check off_reason low_battery; check off_in 600
at $((time+599)); same 'low battery, not yet' "$(offs)" ''
at $((time+1)); same 'low battery' "$(offs)" 1
again; check last.reason low_battery; check last.capacity 14
printf 80 > "$root/sys/class/power_supply/battery/capacity"
sleeps; at $((time+3600)); same 'an hour' "$(offs)" ''
printf 9 > "$root/sys/class/power_supply/battery/capacity"; power_event; sleep 2
same 'falls below after an hour' "$(offs)" 1
again
# a mouse's battery is not the device's
mkdir "$root/sys/class/power_supply/aaa-hid"
printf Battery > "$root/sys/class/power_supply/aaa-hid/type"; printf Device > "$root/sys/class/power_supply/aaa-hid/scope"
printf 1 > "$root/sys/class/power_supply/aaa-hid/capacity"; printf 80 > "$root/sys/class/power_supply/battery/capacity"
sleeps; check off_reason standby; rm -r "$root/sys/class/power_supply/aaa-hid"

# Each switch on its own, and both off: standby lasts until the battery guard ends it.
printf 5 > "$root/sys/class/power_supply/battery/capacity"
ubus call unisoc.wifi-sleep set '{"poweroff":30,"low":false}' > "$base/set"; sleep 1
check poweroff 30; check low false; check minutes 5
grep -q "standby_poweroff_minutes '30'" "$base/config/unisoc_modem"; grep -q "standby_low_battery '0'" "$base/config/unisoc_modem"
sleeps; check off_in 1800; check off_reason standby
ubus call unisoc.wifi-sleep set '{"poweroff":0}' >/dev/null; sleep 1
check sleeping true; null off_in; check low false
at $((time+200000)); check sleeping true; same 'both off' "$(offs)" ''
ubus call unisoc.wifi-sleep set '{"low":true}' >/dev/null; sleep 3
same 'low battery alone' "$(offs)" 1
again; check poweroff 0; check low true
for bad in '{"poweroff":45}' '{"poweroff":-1}' '{"minutes":7,"poweroff":60}' '{}'; do
    ubus call unisoc.wifi-sleep set "$bad" > "$base/invalid"; grep -q invalid_timeout "$base/invalid"
done
check poweroff 0; check minutes 5
for n in 30 60 120 240 480; do ubus call unisoc.wifi-sleep set "{\"poweroff\":$n}" >/dev/null; check poweroff "$n"; done
# the web page's call, and an older page's that names the minutes only
printf 'mu300_sms_pool() { echo /tmp/wifi-test-sms; }\n' > "$base/pool.sh"
export MU300_DASH_BIN=/policy MU300_SMS_POOL_LIB="$base/pool.sh"
page() { printf '%s' "$1" | sh /rpc/mu300dash call wifi_sleep_set > "$base/rpc-set" || true; }
page '{"minutes":"5","poweroff":"60","low":"0"}'; check poweroff 60; check low false
page '{"minutes":"10"}'; check minutes 10; check poweroff 60; check low false
for bad in '{"minutes":"5","poweroff":"61","low":"0"}' '{"minutes":"5","poweroff":"60","low":"yes"}' '{"minutes":"","poweroff":"","low":""}' '{}'; do
    page "$bad"; grep -q invalid_timeout "$base/rpc-set"
done
check minutes 10
page '{"minutes":"5","poweroff":"120","low":"1"}'; check minutes 5; check poweroff 120; check low true
printf 80 > "$root/sys/class/power_supply/battery/capacity"; power_event

# What needs the device keeps it on for another whole wait: asked at the deadline, whatever arrived since.
stays() { # stays REASON: it would have switched off now
    sleeps; at $((time+7200))
    same "$1 keeps it on" "$(offs)" ''
    check sleeping true; check off_in 7200; same "$1 is why" "$(tail -n 1 "$base/daemon.log")" "wifi-sleep: standby, but the device stays on: $1"
}
put() { mkdir -p "$(dirname "$root/$1")"; printf '%s' "$2" > "$root/$1"; }
put etc/unisoc-modem/forward/config.json '{"enabled":1}'
sleeps; check kept forward; stays forward
put etc/unisoc-modem/forward/mode per_sim; sleeps; null kept                         # the shared profile is not in use
put etc/unisoc-modem/forward/config.sim1.json '{"enabled":true}'; stays forward
put etc/unisoc-modem/forward/config.sim1.json '{"enabled":0}'
put etc/unisoc-bluetooth/config.json '{"autostart":true,"gateway":{"enabled":true}}'
sleeps; null kept                                                                    # Bluetooth was never on
mkdir -p "$root/sys/class/bluetooth/hci0" "$root/run/unisoc-bluetooth"; null kept     # its service does not run
printf on > "$base/bluetooth"
ucode /tests/wifi-sleep-bluetooth.uc "$root/run/unisoc-bluetooth/control.sock" "$base/bluetooth" > "$base/bluetooth.log" 2>&1 & bluetooth=$!
sleep 1; stays bluetooth; check kept bluetooth
printf starting > "$base/bluetooth"; check kept bluetooth
printf silent > "$base/bluetooth"; check kept bluetooth                              # no answer: it may be at work
for state in off failed unavailable; do printf $state > "$base/bluetooth"; null kept; done
put etc/unisoc-bluetooth/config.json '{"autostart":true,"gateway":{"enabled":false}}'; sleeps; null kept
mkdir "$root/sys/class/bluetooth/hci0:11"; stays bluetooth; null kept; rmdir "$root/sys/class/bluetooth/hci0:11"
mkdir -p "$root/sys/bus/usb/devices/usb1" "$root/sys/bus/usb/devices/1-0:1.0" "$root/sys/bus/usb/devices/1-1"; stays usb
rmdir "$root/sys/bus/usb/devices/1-1"
put proc/4711/cmdline 'python3 /opt/mu300/lib/fusion-update/fusion_update.py apply'; stays update
put proc/4711/cmdline '/bin/sh /opt/mu300/bin/mu300-user-packages run'; stays update
printf 'apk\000add\000tcpdump' > "$root/proc/4711/cmdline"; stays update
printf '/usr/bin/ucode\000/usr/libexec/other\000apk' > "$root/proc/4711/cmdline"
put etc/unisoc-modem/forward/mode shared; put etc/unisoc-modem/forward/config.json '{ damaged'; null kept
put etc/unisoc-bluetooth/config.json '{"autostart":true,"gateway":{"enabled":true}}'; null kept
# all of it gone (a root hub, a gateway whose Bluetooth is off and unreadable settings keep nothing on)
sleeps; at $((time+7200)); same 'nothing left that needs it' "$(offs)" 1
kill "$bluetooth"; again
# input power without an event is seen at the deadline as well
sleeps; put sys/class/power_supply/usb/online 1; printf USB > "$root/sys/class/power_supply/usb/type"
printf '%s 0' "$((time+7200))" > "$root/proc/uptime"; time=$((time+7200)); ubus send unisoc.wifi-power '{}'; sleep 3
same 'on input power' "$(offs)" ''; check state power; check sleeping false; null off_in
printf 0 > "$root/sys/class/power_supply/usb/online"; power_event

# A power-off that fails is told, and tried again after another wait.
sleeps; touch "$base/off-fails"; at $((time+7200))
same 'tried' "$(offs)" 1; check error poweroff_failed; check sleeping true; check off_in 7200; null last
[ ! -e "$root/etc/unisoc-standby.json" ]
rm "$base/off-fails"; at $((time+7200)); same 'tried again' "$(offs)" 2
again
# A hotspot that does not come back had somebody at its keys: the wait starts anew.
sleeps; at $((time+7000)); ubus call fixture set '{"fail":"up"}' >/dev/null; wake
check error wake_failed; check off_in 7200; ubus call fixture set '{"fail":""}' >/dev/null
# A hotspot the user switched off is not standby.
wake; printf " option disabled 1\n" >> "$base/config/wireless"
ubus call network.wireless down '{"device":"radio0"}' >/dev/null; ubus call unisoc.wifi-sleep manual '{}' >/dev/null
at $((time+100000)); check state off; check sleeping false; null off_in; same 'switched off by hand' "$(offs)" ''
kill "$daemon"; wait "$daemon"; daemon=
echo 'PASS standby: two hours, low battery, both switches, keys, what keeps the device on, failures and manual off'
