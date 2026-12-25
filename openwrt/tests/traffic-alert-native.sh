#!/bin/sh
# Real accounting owner, ubusd subscriptions and policy events; isolated container.
set -eu
root=/tmp/alert-fixture
mkdir -p "$root/disk/sim1" "$root/ram/sim1" "$root/net" /var/run/ubus /etc/config /usr/libexec/unisoc-modem
printf 'config main main\n option sim_slots 2\n option data_sim 0\n option data_interface wan\n option sim0_device sipa_eth0\n option sim1_device sipa_eth8\n' > /etc/config/unisoc_modem
printf 0 > "$root/card"
for n in 0 8; do
 mkdir -p "$root/net/sipa_eth$n/statistics"
 printf 1000 > "$root/net/sipa_eth$n/statistics/rx_bytes"
 printf 1000 > "$root/net/sipa_eth$n/statistics/tx_bytes"
 printf '%s' "$((n+10))" > "$root/net/sipa_eth$n/ifindex"
done
export MU300_TRAFFIC_DIR="$root/disk" MU300_TRAFFIC_RUN="$root/ram" MU300_TRAFFIC_SYS="$root/net" MU300_TRAFFIC_CARD="$root/card"
ubusd > "$root/bus.log" 2>&1 & bus=$!
trap 'kill ${daemon:-} ${sub:-} ${rpc:-} ${http:-} "$bus" 2>/dev/null || true' EXIT
for i in 1 2 3 4 5; do [ ! -S /var/run/ubus/ubus.sock ] || break; sleep 1; done
# with the periodic collection, as /etc/init.d/unisoc-traffic starts it
ucode -g 1000 /policy/traffic > "$root/account.log" 2>&1 & daemon=$!
for i in 1 2 3 4 5; do ubus -t 1 call unisoc.traffic-alerts get '{}' > "$root/initial" 2>/dev/null && break; sleep 1; done
test -s "$root/initial" || { cat "$root/account.log"; exit 1; }
jsonfilter -i "$root/initial" -e '@.slot' | grep -qx 0
# Exercise native HTTP SSE with real session authorization and a single CGI slot.
mkdir -p "$root/www/cgi-bin"
printf '#!/bin/sh\nprintf "Content-Type: text/plain\\r\\n\\r\\nhealthy\\n"\n' > "$root/www/cgi-bin/health"
chmod 755 "$root/www/cgi-bin/health"
rpcd > "$root/rpc.log" 2>&1 & rpc=$!
for i in 1 2 3 4 5; do ubus call session create '{"timeout":60}' > "$root/session" 2>/dev/null && break; sleep 1; done
sid=$(jsonfilter -i "$root/session" -e '@.ubus_rpc_session')
test -n "$sid"
ubus call session grant "{\"ubus_rpc_session\":\"$sid\",\"scope\":\"ubus\",\"objects\":[[\"unisoc.traffic-alerts\",\"get\"],[\"unisoc.traffic-alerts\",\":subscribe\"]]}" >/dev/null
uhttpd -f -p 127.0.0.1:8080 -h "$root/www" -u /ubus -n 1 -N 32 > "$root/http.log" 2>&1 & http=$!
sleep 1
streams=
for n in 1 2 3 4 5 6; do
 wget -T 5 -qO "$root/sse$n" --header="Authorization: Bearer $sid" http://127.0.0.1:8080/ubus/subscribe/unisoc.traffic-alerts 2>/dev/null &
 streams="$streams $!"
done
sleep 1
wget -T 2 -qO "$root/health" http://127.0.0.1:8080/cgi-bin/health
grep -qx healthy "$root/health"
wget -T 2 -qO "$root/denied" http://127.0.0.1:8080/ubus/subscribe/unisoc.traffic-alerts 2>/dev/null || true
! grep -q 'data:' "$root/denied"
ubus subscribe unisoc.traffic-alerts > "$root/events" 2>&1 & sub=$!
sleep 1
slot=0
if grep -q "args: { payload: '', slot:'' }" /policy/traffic; then slot='"0"'; fi
ubus call unisoc.traffic set "{\"slot\":$slot,\"payload\":\"{\\\"monthly_gb\\\":0.000001,\\\"used_gb\\\":0.000002}\"}" > "$root/set"
cat "$root/set"
ubus call unisoc.traffic get '{}' > "$root/ledger"
ubus call unisoc.traffic-alerts get '{}' > "$root/alert"
jsonfilter -i "$root/alert" -e '@.notice.kind' | grep -qx notice || { cat "$root/alert" "$root/ledger" "$root/account.log"; exit 1; }
sleep 1
test -s "$root/events"
grep -q 'data:' "$root/sse1" || { cat "$root/sse1" "$root/http.log" "$root/account.log"; exit 1; }
printf 1 > "$root/card"
ubus send mu300.sim-state '{"slot":1}'
sleep 1
ubus call unisoc.traffic-alerts get '{}' > "$root/other"
jsonfilter -i "$root/other" -e '@.slot' | grep -qx 1
test -z "$(jsonfilter -i "$root/other" -e '@.notice.kind')"
# Switch invalidates the previous alert before publishing the other slot.
grep -q '"available":false' "$root/events" || grep -q '"available": false' "$root/events"
printf 0 > "$root/card"
ubus send mu300.sim-state '{}'
sleep 1
ubus call unisoc.traffic-alerts get '{}' > "$root/restored"
jsonfilter -i "$root/restored" -e '@.notice.kind' | grep -qx notice
# The pages read the current alert through uhttpd's JSON-RPC, which adds ubus_rpc_session to the arguments; a
# method declaring no arguments answered UBUS_STATUS_INVALID_ARGUMENT (2) on the U30 Air.
printf '{"jsonrpc":"2.0","id":1,"method":"call","params":["%s","unisoc.traffic-alerts","get",{}]}' "$sid" > "$root/rpc-get"
wget -T 3 -qO "$root/rpc-reply" --header='Content-Type: application/json' --post-file="$root/rpc-get" http://127.0.0.1:8080/ubus
jsonfilter -i "$root/rpc-reply" -e '@.result[0]' | grep -qx 0 || { cat "$root/rpc-reply"; exit 1; }
jsonfilter -i "$root/rpc-reply" -e '@.result[1].notice.kind' | grep -qx notice
# Every subscriber leaves; a later one still gets the current state. The leave used to cancel the uloop timers,
# and ucode's cancel() releases the callback, so nothing was ever sent again until the owner restarted.
kill "$sub" $streams 2>/dev/null || true
sleep 2
wait_for() {  # wait_for FILE PATTERN: up to 12 s, longer than one accounting sample (10 s)
 for i in 1 2 3 4 5 6 7 8 9 10 11 12; do grep -q "$2" "$1" 2>/dev/null && return 0; sleep 1; done
 return 1
}
expect_push() {
 # one subscriber at a time: the first one of an object makes ubusd tell the owner
 ubus subscribe unisoc.traffic-alerts > "$root/$1.cli" 2>&1 & s=$!
 wait_for "$root/$1.cli" '"update"' || { echo "$1: no update for a new CLI subscriber"; cat "$root/account.log"; exit 1; }
 kill "$s" 2>/dev/null || true; sleep 1
 wget -T 15 -qO "$root/$1.sse" --header="Authorization: Bearer $sid" http://127.0.0.1:8080/ubus/subscribe/unisoc.traffic-alerts 2>/dev/null & w=$!
 wait_for "$root/$1.sse" 'data:' || { echo "$1: no data for a new SSE stream"; cat "$root/http.log"; exit 1; }
 kill "$w" 2>/dev/null || true; sleep 1
}
expect_push resubscribed
# Only the 30 s lease publishes the object anew. The last subscriber's leave does not: set(-1) in place of cancel()
# would, because it runs the lease's callback at once, and a page opening at that moment would hear nothing.
alert_id() { ubus -v list unisoc.traffic-alerts | sed -n '1s/.*@//p'; }
id=$(alert_id); test -n "$id"
for n in 1 2 3; do
 ubus subscribe unisoc.traffic-alerts > "$root/left$n.cli" 2>&1 & s=$!
 wait_for "$root/left$n.cli" '"update"' || { echo "no update for subscriber $n"; exit 1; }
 kill "$s" 2>/dev/null || true; sleep 1
 [ "$(alert_id)" = "$id" ] || { echo "the last subscriber's leave published the alert object anew: $id -> $(alert_id)"; exit 1; }
done
# Dedicated SSE object lease expires without replacing or blocking accounting; a stream opened after it gets data.
ubus subscribe unisoc.traffic-alerts > "$root/lease.cli" 2>&1 & sub=$!
sleep 32
ubus -t 2 call unisoc.traffic get '{}' >/dev/null || { echo 'the accounting owner is gone after the lease'; cat "$root/account.log"; exit 1; }
ubus -t 2 call unisoc.traffic-alerts get '{}' >/dev/null || { echo 'no alert object after the lease'; cat "$root/account.log"; exit 1; }
kill "$sub" 2>/dev/null || true
sleep 1
expect_push after-lease
kill "$daemon"; wait "$daemon"
ucode -g 1000 /policy/traffic > "$root/restart.log" 2>&1 & daemon=$!
sleep 1
ubus call unisoc.traffic-alerts get '{}' > "$root/again"
jsonfilter -i "$root/again" -e '@.notice.kind' | grep -qx notice || { cat "$root/again" "$root/restart.log"; exit 1; }
echo 'PASS real accounting RPC, authorized HTTP SSE, six streams with one CGI slot, denied anonymous, slot events, JSON-RPC get with a session, a new subscriber after every one left and after the auth lease, the same object after a leave, persisted restart'
