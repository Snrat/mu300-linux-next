# Sourced after the real service and mock netifd/hostapd are ready: the Pro models' standby as a test the user switches on,
# its record and its report.
root="$base/root"; mkdir -p "$root/etc/mu300/battery" "$root/proc/sys/kernel"
printf 'u30pro\n' > "$root/etc/mu300/platform"; printf 'u30pro\n' > "$root/etc/mu300/model"; printf 'pro-test-image\n' > "$root/etc/mu300/image-version"
printf 80 > "$root/sys/class/power_supply/battery/capacity"; printf 'first-boot-0001' > "$root/proc/sys/kernel/random/boot_id"
printf '#!/bin/sh\necho off >> %s/off\n' "$base" > "$base/poweroff"; chmod +x "$base/poweroff"
log="$root/etc/mu300/standby-test/log"; lines="$base/dmesg.txt"; : > "$lines"
export WIFI_SLEEP_DMESG="cat $lines" WIFI_SLEEP_RISE=3 WIFI_SLEEP_INIT="$base/init"
# procd's part: the service runs when supported says so, and ends with its hotspot back
cat > "$base/init" <<EOF
#!/bin/sh
echo "\$1" >> $base/init-log
case \$1 in
start) ucode /policy/wifi-sleep supported || exit 0; ucode /policy/wifi-sleep daemon > $base/daemon.log 2>&1 & echo \$! > $base/pid ;;
stop) kill \$(cat $base/pid); while kill -0 \$(cat $base/pid) 2>/dev/null; do sleep 1; done ;;
esac
EOF
chmod +x "$base/init"
time=1000
at() { time=$1; printf '%s.00 0' "$time" > "$root/proc/uptime"; refresh; sleep 1; }
fails() { if "$@"; then echo "should have failed: $*"; exit 1; fi; }
cli() { ucode /policy/wifi-sleep "$@" > "$base/cli" || true; }
has() { grep -q -- "$2" "$1" || { cat "$1" "$base/daemon.log"; echo "missing in $1: $2"; exit 1; }; }
hasnt() { if grep -q -- "$2" "$1"; then cat "$1"; echo "unexpected in $1: $2"; exit 1; fi; }
told() { [ "$(sed 's/.*"e": *"\([a-z_]*\)".*/\1/' "$log" | tr '\n' ' ')" = "$1 " ] || { cat "$log" "$base/daemon.log"; echo "expected: $1"; exit 1; }; }
panel() { ubus call fixture set "{\"panel\":\"$1\"}" >/dev/null; sleep 1; }
touch_screen() { ubus send u30pro.panel.request '{"request":"wifi_wake"}'; sleep 1; }
kill -9 "$daemon"; wait "$daemon" 2>/dev/null || true; daemon=; panel dark
if [ "$WIFI_SLEEP_TEST_CASE" = trial-faults ]; then . /tests/wifi-sleep-trial-faults.sh; exit 0; fi

# Off as delivered: nothing runs, and the page is told that there is a test.
fails ucode /policy/wifi-sleep supported
cli get; has "$base/cli" '"supported": *false'; has "$base/cli" '"test": *false'; has "$base/cli" '"records": *false'
cli set 10; has "$base/cli" '"supported": *false'; cli test yes; has "$base/cli" invalid_test
cli report; has "$base/cli" '测试没有打开'
# Switched on: the service runs, and says that it is a test.
cli test 1; has "$base/cli" '"test": *true'; has "$base/cli" '"state": *"\(unknown\|idle\)"'; has "$base/config/unisoc_modem" "standby_test '1'"
ucode /policy/wifi-sleep supported; sleep 1; check state idle; told boot
# Asleep, woken, and how long the hotspot took.
at $((time+301)); check sleeping true; touch_screen; sleep 1; check sleeping false
told 'boot sleep wake up'; has "$log" '"why": *"screen"'; has "$log" '"pct": *80'
at $((time+301)); ubus send unisoc.wifi-wake '{}'; sleep 2; told 'boot sleep wake up sleep wake up'
# A hotspot that does not come back is noted, and the next key starts it anew.
at $((time+301)); check sleeping true
printf '[  9.1] rwnx_open firmware does not answer after power on aa:bb:cc:dd:ee:0f\n[  9.2] aicwf_sdio mmc1:390b:1: SDIO TX wake failed: -110\n[  9.3] ramoops: WARNING: fine\n' > "$lines"
ubus call fixture set '{"mute":true}' >/dev/null; touch_screen; sleep 4; told 'boot sleep wake up sleep wake up sleep wake up_failed'
ubus call fixture set '{"mute":false}' >/dev/null; before=$(ubus call fixture get '{}' | grep -c 'down:radio0' || true)
touch_screen; sleep 1; told 'boot sleep wake up sleep wake up sleep wake up_failed error up'
[ "$(ubus call fixture get '{}' | grep -c 'down:radio0')" = $((before+1)) ]; check state idle
touch_screen; [ "$(ubus call fixture get '{}' | grep -c 'down:radio0')" = $((before+1)) ]          # and not once more
# What keeps the device on, and the power-off; then the device starts again.
ubus call unisoc.wifi-sleep set '{"poweroff":30}' >/dev/null; at $((time+301)); panel lit; at $((time+1801)); panel dark; at $((time+1801))
[ "$(wc -l < "$base/off")" = 1 ]; "$base/init" stop
told 'boot sleep wake up sleep wake up sleep wake up_failed error up sleep stay off stop'
printf 'second-boot-0002' > "$root/proc/sys/kernel/random/boot_id"; at 50 2>/dev/null || true; rm -f "$base/run/sleep.json"
ubus call network.wireless up '{"device":"radio0"}' >/dev/null                                       # the start of the device
"$base/init" start; sleep 2; kill -9 "$(cat "$base/pid")"; sleep 1; "$base/init" start; sleep 2
[ "$(tail -n 2 "$log" | sed 's/.*"e": *"\([a-z_]*\)".*/\1/' | tr '\n' ' ')" = 'boot restart ' ]
# The report: what happened, and nothing that names anybody.
cli report; ucode -e 'import * as fs from "fs"; print(json(fs.readfile(ARGV[0])).text);' "$base/cli" > "$base/report"
for text in 'pro-test-image' '休眠 4 次，热点恢复 3 次，没有恢复 1 次' '叫不醒（SDIO TX wake failed，本次开机）：至少 1 次' '出错：started_again 1' '服务异常重启 1 次' \
    '按键或屏幕，热点没有恢复，再按一次后恢复' '按键，0' '自动关机' '待机时间到，电量 80%' '后再次开机，电量 80%' '到时间但没有关机：有人在用屏幕 1' \
    'first-bo \[  9.1\] rwnx_open firmware does not answer after power on xx' '5 分钟后休眠，自动关机 30 分钟'; do has "$base/report" "$text"; done
for text in preserved-name preserved-password 'dd:ee' ramoops 02:00:00; do hasnt "$base/report" "$text"; done
# Switched off: a sleeping hotspot comes back, the service is gone, the record stays until it is cleared.
at 400; check sleeping true; cli test 0; has "$base/cli" '"supported": *false'; has "$base/cli" '"records": *true'
ubus call fixture get '{}' | grep -q '"up": *true'; fails ubus list unisoc.wifi-sleep
cli clear; fails test -e "$root/etc/mu300/standby-test"; cli get; has "$base/cli" '"records": *false'
# An M3 Pro has no screen program: it does not fall asleep before a key of its has arrived, and remembers that.
printf 'm3pro\n' > "$root/etc/mu300/device-model"; panel none; cli test 1; sleep 1; check state key
at 5000; at 6000; check sleeping false
ubus send unisoc.wifi-wake '{}'; sleep 1; check state idle; has "$base/config/unisoc_modem" "standby_key '1'"
at 6301; check sleeping true; ubus send unisoc.wifi-wake '{}'; sleep 1; check sleeping false
"$base/init" stop; "$base/init" start; sleep 2; check state idle
cli test 0; cli test 1; sleep 1; check state key                                                         # shown again
"$base/init" stop
echo 'PASS trial: off as delivered, switch, record, failed return, report, M3 Pro keys'
