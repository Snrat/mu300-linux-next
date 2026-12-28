# Sourced by wifi-sleep-trial.sh after its preparations: what may go wrong while the Pro models' test is on.
downs() { ubus call fixture get '{}' | grep -c 'down:radio0' || true; }
cli test 1; sleep 1; check state idle
# A relay hides how the hotspot is: one that works is not taken for lost, and no key interrupts it.
at $((time+301)); check sleeping true; ubus call fixture set '{"mute":true}' >/dev/null; touch_screen
printf 'config wifi-iface uplink\n option device radio0\n option mode sta\n option ssid upstream\n' >> "$base/config/wireless"; refresh; check state relay; told 'boot sleep wake'
ubus call fixture set '{"mute":false,"bss":true}' >/dev/null; sleep 1; check state relay; told 'boot sleep wake up'
before=$(downs); sleep 4; touch_screen; told 'boot sleep wake up'; [ "$(downs)" = "$before" ]
sed -i '/config wifi-iface uplink/,$d' "$base/config/wireless"; refresh; check state idle
# One that comes by itself after it had been given up is late, and is left alone from then on.
at $((time+301)); ubus call fixture set '{"mute":true}' >/dev/null; touch_screen; sleep 4; told 'boot sleep wake up sleep wake up_failed'
ubus call fixture set '{"mute":false,"bss":true}' >/dev/null; sleep 1; told 'boot sleep wake up sleep wake up_failed up'
[ "$(grep -c '"late": *true' "$log")" = 1 ]; before=$(downs); touch_screen; [ "$(downs)" = "$before" ]
# A sleep that netifd refuses is an error and nothing else, and the radio stays up.
"$base/init" stop; cli clear; "$base/init" start; sleep 2; ubus call fixture set '{"fail":"down"}' >/dev/null
at $((time+301)); sleep 4; check sleeping false; told 'boot error'; has "$log" sleep_failed
ubus call fixture get '{}' > "$base/hw"; has "$base/hw" '"up": *true'; touch_screen; told 'boot error'
ubus call fixture set '{"fail":""}' >/dev/null
# The service does not answer: the page still has to offer the test's end and its report.
kill -STOP "$(cat "$base/pid")"; cli get; kill -CONT "$(cat "$base/pid")"; has "$base/cli" service_unavailable; has "$base/cli" '"test": *true'
# Switched on once more, an M3 Pro that has shown its keys does not have to show them again.
"$base/init" stop; printf 'm3pro\n' > "$root/etc/mu300/device-model"; "$base/init" start; sleep 1; ubus send unisoc.wifi-wake '{}'; sleep 1
cli test 1 & sleep 2; has "$base/config/unisoc_modem" "standby_key '1'"; wait $!
# A page opened before the end cannot save, and is told so.
cli test 0; cli set 30 60 1; has "$base/cli" '"ok": *false'; has "$base/cli" '"test": *false'; hasnt "$base/config/unisoc_modem" "'30'"
echo 'PASS trial faults: relay, late return, refused sleep, silent service, switched on twice, set after the end'
