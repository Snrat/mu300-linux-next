#!/bin/sh
# Exercise the actual uloop deadline, without refresh requests at expiry.
set -eu
base=/tmp/wifi-sleep-timers
mkdir -p "$base/root/sys/class/power_supply/battery" "$base/root/proc/sys/kernel/random" "$base/config" "$base/run" "$base/policy" /var/run/ubus
printf Battery > "$base/root/sys/class/power_supply/battery/type"
printf timer-test > "$base/root/proc/sys/kernel/random/boot_id"
ln -s /proc/uptime "$base/root/proc/uptime"
sed 's/^const LEAVE=60000;/const LEAVE=5000;/; s/^const LEFT_WAIT=600, LEFT_WATCH=15,/const LEFT_WAIT=4, LEFT_WATCH=2,/' /policy/wifi-sleep > "$base/policy/wifi-sleep"
grep -q '^const LEAVE=5000;' "$base/policy/wifi-sleep"; grep -q '^const LEFT_WAIT=4, LEFT_WATCH=2,' "$base/policy/wifi-sleep"
cp /policy/wifi-sleep.uc /policy/wifi-sleep-input.uc /policy/left-behind.uc /policy/standby-test.uc "$base/policy/"
# Speed up only this private test copy. Production keeps the full minute.
sed -i 's/now+delay\*60/now+delay*0.2/; s/since+delay\*60/since+delay*0.1/' "$base/policy/wifi-sleep.uc"
printf '#!/bin/sh\necho off >> %s/off\n' "$base" > "$base/poweroff"
printf '#!/bin/sh\ngrep -q "tcp reset" "$2" && echo closed >> %s/nfts\ngrep -q opened "$2" || grep -q "tcp reset" "$2" || echo removed >> %s/nfts\n' "$base" "$base" > "$base/nft"; chmod +x "$base/poweroff" "$base/nft"
cat > "$base/config/unisoc_modem" <<'EOF'
config core main
 option wifi_sleep_minutes 5
 option standby_poweroff_minutes 0
EOF
cat > "$base/config/wireless" <<'EOF'
config wifi-device radio0
 option type mac80211
config wifi-iface ap
 option device radio0
 option mode ap
EOF
export WIFI_SLEEP_ROOT="$base/root" WIFI_SLEEP_CONFIG="$base/config" WIFI_SLEEP_RUN="$base/run" WIFI_SLEEP_POWEROFF="$base/poweroff" WIFI_SLEEP_NFT="$base/nft" WIFI_SLEEP_ROUTES="$base/routes" WIFI_SLEEP_NTPD=/bin/false
ubusd > "$base/bus.log" 2>&1 & bus=$!
trap 'kill ${daemon:-} ${fixture:-} "$bus" 2>/dev/null || true' EXIT
sleep 1
ucode /tests/wifi-sleep-fixture.uc > "$base/fixture.log" 2>&1 & fixture=$!
sleep 1
ucode "$base/policy/wifi-sleep" daemon > "$base/daemon.log" 2>&1 & daemon=$!
check() {
 ubus -t 2 call unisoc.wifi-sleep get '{}' > "$base/status" || { cat "$base/daemon.log"; exit 1; }
 value=$(jsonfilter -i "$base/status" -e "@.$1")
 [ "$value" = "$2" ] || { cat "$base/status" "$base/daemon.log"; echo "$1 expected $2 got $value"; exit 1; }
}
wake() { ubus call unisoc.wifi-sleep wake '{}' >/dev/null; }
# Startup cancels before first arm; no subsequent bus event may be required.
sleep 3
check sleeping true
# Wake cancels the expired timer. The next deadline must still fire.
wake
sleep 3
check sleeping true
# Client arrival cancels an active deadline; departure must arm a working one.
wake
ubus call fixture set '{"clients":1}' >/dev/null
sleep 3
check sleeping false
check state clients
ubus call fixture set '{"clients":0}' >/dev/null
sleep 3
check sleeping true
# Explicit disable and re-enable must not reuse a cancelled callback.
ubus call unisoc.wifi-sleep set '{"minutes":0}' >/dev/null
sleep 3
check sleeping false
check minutes 0
ubus call unisoc.wifi-sleep set '{"minutes":5}' >/dev/null
sleep 3
check sleeping true
# Input power cancels; unplug starts a fresh, automatically expiring deadline.
mkdir -p "$base/root/sys/class/power_supply/usb"
printf USB > "$base/root/sys/class/power_supply/usb/type"
printf 1 > "$base/root/sys/class/power_supply/usb/online"
wake
ubus send unisoc.wifi-power '{}'
sleep 3
check sleeping false
check state power
printf 0 > "$base/root/sys/class/power_supply/usb/online"
ubus send unisoc.wifi-power '{}'
sleep 3
check sleeping true
# The power-off's own timer: cancelled by a wake, fresh for the next standby, and nothing but the clock fires it.
[ ! -e "$base/off" ]
ubus call unisoc.wifi-sleep set '{"poweroff":30}' >/dev/null
wake
sleep 2
check sleeping true
check off_reason standby
[ ! -e "$base/off" ]
wake
sleep 2
check sleeping true
[ ! -e "$base/off" ]
sleep 4
[ "$(cat "$base/off")" = off ]
# The command was taken, but no shutdown came: told, and keys and the next wait work again.
wake
check sleeping true
sleep 5
check error poweroff_failed
check sleeping true
wake
check sleeping false
sleep 6
[ "$(wc -l < "$base/off")" = 2 ]
# Connections left behind: with a way to the Internet from now on. Nothing but the clock closes them, asleep or not.
[ ! -e "$base/nfts" ]
ubus call unisoc.wifi-sleep set '{"minutes":0,"poweroff":0}' >/dev/null
sleep 5
check sleeping false   # asked for while the device was switching off
ubus call fixture set '{"clients":1}' >/dev/null
printf '[{"table":254,"type":1,"oif":"sipa_eth8"}]' > "$base/routes"
sleep 1
ubus call fixture set '{"clients":0}' >/dev/null
sleep 5
[ ! -e "$base/nfts" ]
sleep 4
[ "$(cat "$base/nfts")" = closed ]
ubus call fixture set '{"clients":1}' >/dev/null
ubus call unisoc.wifi-sleep set '{"minutes":5}' >/dev/null
sleep 1
[ "$(tail -n 1 "$base/nfts")" = removed ]
ubus call fixture set '{"clients":0}' >/dev/null
sleep 5
check sleeping true
[ "$(tail -n 1 "$base/nfts")" = closed ]
cat "$base/daemon.log"
echo 'PASS real uloop expiry after startup, wake, clients, settings and power cancellation, and for connections left behind; no deadline refresh'
