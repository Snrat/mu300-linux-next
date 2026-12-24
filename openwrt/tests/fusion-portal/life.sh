# what must not open the hotspot or lose a session: firewall reload, restart, stop, flushed rules, a crash, a restart of the
# service, new settings, ports that go and come, another LAN address; and what must open it: off, stop, forget
. /t/lib.sh
echo "== life cycle, kernel $(uname -r)"; setup; fake_hostapd; install_portal
for a in '"anna"' '"carl","data":900' '"chef","manage":true'; do fp account_set "{\"name\":$a,\"password\":\"secret one\"}" >/dev/null; done
conf <<U
add_list fusion_portal.main.exempt_port='usb0'
set fusion_portal.main.enabled='1'
set fusion_portal.main.guest_down='0'
set fusion_portal.main.guest_up='0'
U
apply; sleep 1
ALL="bridge.*inet.*netdev|netdev.*bridge"
listeners() { ps w | grep -c '[n]ft monitor'; }
three() { echo "$(probe c1) $(probe c2) $(probe c3)"; }           # c1 and c2 are signed in, c3 is not
# c3 asks the internet for answers all the time, until unleak
leak() { rm -f /tmp/st$1; x c3 python3 /t/leak.py /tmp/st$1 > /tmp/lk$1 2>&1 & $bb usleep 500000; }
unleak() { : > /tmp/st$1; $bb usleep 600000; cat /tmp/lk$1; }
daemon() { pgrep -f fusion-portald | head -1; }
back_again() { sleep 7; ubus -t 15 wait_for fusion.portal; }
stopped() { local a=$(rx $1); sleep 1; a=$(($(rx $1)-a)); [ $a -lt 50000 ] && echo yes || echo no $a; }
ck "anna c1" 303 "$(signin c1 anna)"
ck "carl c2" 303 "$(signin c2 carl)"
x c2 curl -s -o /dev/null http://$IN4/big?n=50000000
# the kernel's count is read when somebody looks, every ten minutes and at an end: what was read is not lost, the rest is
ck "50 MB counted" "^5[0-9]{7}$" "$(fp accounts | jf '@.accounts[@.name="carl"].used')"
ck "tables" "$ALL" "$(tables)"
ck "one listener on nft" "^1$" "$(listeners)"

echo "== 1 the firewall, while c3 tries"
leak 1
for a in reload restart; do
	/etc/init.d/firewall $a 2>/dev/null; sleep 1
	ck "firewall $a: c1, c2 online, c3 not" "^204.*204.*302" "$(three)"
done
ck "nothing got through" "^0 answers, sent [0-9]{2}" "$(unleak 1)"
leak 2; /etc/init.d/firewall stop; sleep 1; echo "tables after the stop: $(tables)"
ck "firewall stop: c3 at the page" "^302" "$(probe c3)"
/etc/init.d/firewall start 2>/dev/null; sleep 1
ck "started again" "^204.*204.*302" "$(three)"; echo "c3 in the moment of the stop: $(unleak 2)"
leak 3; nft flush ruleset; $bb usleep 500000; echo "tables after nft flush ruleset: $(tables)"
/etc/init.d/firewall restart 2>/dev/null; sleep 1
ck "nft flush ruleset" "^204.*204.*302" "$(three)"; echo "c3 in the moment of the flush: $(unleak 3)"
leak 4; fw4 flush; $bb usleep 500000; /etc/init.d/firewall start 2>/dev/null; sleep 1
ck "fw4 flush" "^204.*204.*302" "$(three)"; echo "c3 in the moment of the flush: $(unleak 4)"
ck "tables" "$ALL" "$(tables)"
u=$(fp accounts | jf '@.accounts[@.name="carl"].used')
ck "the use is not lost by a stop" "yes" "$([ "$u" -gt 50000000 ] && echo yes $u || echo no $u)"
ck "one listener on nft" "^1$" "$(listeners)"
nft delete table inet fusion_portal; $bb usleep 500000
ck "one of the tables taken" "bridge.*inet|inet.*bridge" "$(tables)"
nft delete table netdev fusion_portal; $bb usleep 500000
ck "the limits' table taken" "netdev" "$(tables)"

echo "== 2 crash and restart"
used() { fp accounts | jf '@.accounts[@.name="carl"].used'; }
u=$(used); x c2 curl -s -o /dev/null http://$IN4/big?n=20000000      # nobody looks at it before the crash
leak 5; kill -9 $(daemon)
ck "killed: c1 online, c3 not" "^204.*302" "$(probe c1) $(probe c3)"
ck "the page without the daemon" "did not work" "$(see c3)"; back_again
ck "back: everybody as before" "^204.*204.*302" "$(three)"
ck "what the kernel had counted is not given back" "yes" "$([ $(($(used)-u)) -ge 20000000 ] && echo yes $u $(used) || echo no $u $(used))"
ck "one listener on nft" "^1$" "$(sleep 3; listeners)"
/etc/init.d/fusion-portal restart; sleep 2; ubus -t 15 wait_for fusion.portal
ck "service restarted" "^204.*204.*302" "$(three)"
ck "nothing got through in all of this" "^0 answers, sent [0-9]{2}" "$(unleak 5)"
load c1; sleep 1; kill -9 $(daemon)
sed -i '/"mac": "4e:00:00:00:00:01"/s/"sessions": \[.*\]/"sessions": [ ]/' /etc/fusion-portal/state.json; back_again
ck "a session lost with the crash: its running download is cut at the start" "yes" "$(stopped c1)"
ck "and it is at the page" "^302" "$(probe c1)"; unload

echo "== 3 settings while people are online"
ck "guest c1" 303 "$(guest c1)"
ck "guest c2" 303 "$(guest c2)"
lanes() { echo "$(fp status | jf '@.lanes.fast') $(fp status | jf '@.lanes.limited')"; }
set_main() { uci set fusion_portal.main.$1; uci commit fusion_portal; apply; sleep 1; }
ck "both fast" "^2 0" "$(lanes)"
load c1; sleep 1; set_main guest_down=20000; a=$(rx c1); sleep 4; b=$(( ($(rx c1)-a)*8/4000 ))
ck "a new speed limit holds for a running download" "yes" "$([ $b -gt 12000 ] && [ $b -lt 30000 ] && echo yes $b kbit/s || echo no $b)"
ck "both limited" "^0 2" "$(lanes)"
set_main guest_down=0; a=$(rx c1); sleep 2; b=$(($(rx c1)-a))
ck "and goes again" "yes" "$([ $b -gt 50000000 ] && echo yes $((b*8/2000)) kbit/s)"
ck "no per-packet table" "^none$" "$(nft list tables | grep netdev || echo none)"
set_main guest=0
ck "guest access off: cut" "yes" "$(stopped c1)"
ck "at the page, no guest button" "^302.*ended.*User name Password Sign in *Manage" "$(probe c1) $(see c1)"; unload
conf <<U
set fusion_portal.main.guest='1'
set fusion_portal.t1=trusted
set fusion_portal.t1.mac='4E:00:00:00:00:03'
set fusion_portal.t1.name='TV'
U
apply; sleep 1
ck "exempt device" "^204" "$(probe c3)"
ck "the page says so" "needs no sign-in" "$(see c3)"
ck "exempt device may open LuCI" "^200" "$(web c3 -4 http://192.168.77.1/)"
load c3; sleep 1; uci delete fusion_portal.t1; uci commit fusion_portal; apply; sleep 1
ck "exemption taken away: its running download is cut" "yes" "$(stopped c3)"
ck "at the page" "^302" "$(probe c3)"; unload
load pc; sleep 1; uci del_list fusion_portal.main.exempt_port=usb0; uci commit fusion_portal; apply; sleep 1
a=$(x pc cat /sys/class/net/pc0/statistics/rx_bytes); sleep 1; a=$(($(x pc cat /sys/class/net/pc0/statistics/rx_bytes)-a))
ck "a port that needs a sign-in from now on" "yes.*302" "$([ $a -lt 50000 ] && echo yes || echo no $a) $(probe pc)"; unload
uci add_list fusion_portal.main.exempt_port=usb0; uci commit fusion_portal; apply; sleep 1
ck "and exempt again" "^204" "$(probe pc)"
guest c3 >/dev/null
ck "blocked" '"ok": true' "$(fp block '{"mac":"4e:00:00:00:00:03","on":true}')"
ck "cannot sign in" "blocked" "$(guest c3; see c3)"
ck "nor get out" "^302" "$(probe c3)"; fp block '{"mac":"4e:00:00:00:00:03","on":false}' >/dev/null
ck "until it is taken off" 303 "$(guest c3)"; logout c3 >/dev/null

signin c1 anna > /dev/null; cp /etc/config/fusion_portal /tmp/good; printf "config account\n\toption name 'x\n" >> /etc/config/fusion_portal; apply; sleep 2
ck "half a settings file does not mean off: c1 online, c3 at the page" "^204.*302.*Sign in" "$(probe c1) $(probe c3) $(see c3)"
ck "said so" "on the settings file cannot be read" "$(fp status | jf '@.gate') $(fp status | jf '@.error') $(logread | grep -c 'daemon.err.*cannot be read')"
kill -9 $(daemon); back_again
ck "nor after a crash" "^204.*302" "$(probe c1) $(probe c3)"
cat /tmp/good > /etc/config/fusion_portal; apply; sleep 2
ck "repaired: c1 still signed in" "^204.*302.*anna" "$(probe c1) $(probe c3) $(see c1)"

echo "== 4 ports"
ck "c1" "^204" "$(probe c1)"
ck "c2: guest" 303 "$(guest c2)"
fp account_set '{"name":"anna","down":30000}' >/dev/null; q=$(queues)
$ip link del wlan0; sleep 1; $ip link add wlan0 type veth peer name phone0; $ip link set wlan0 address 02:50:00:00:77:11
$ip link set phone0 netns air; x air ip link set phone0 master ap up; leak 6; $ip link set wlan0 up; n=0
until [ -e /sys/class/net/br-lan/brif/wlan0 ]; do n=$((n+1)); [ $n = 20 ] && $ip link set wlan0 master br-lan; $bb usleep 200000; done; sleep 4
ck "the hotspot port went and came back" "^204.*204.*302" "$(three)"
ck "nothing got through" "^0 answers, sent [0-9]{2}" "$(unleak 6)"
ck "the queues are on the new port too" "^1 3750000 fq_codel.*/ 1 3750000 fq_codel" "$q / $(queues)"
x c1 curl -s -m 9 -o /dev/null http://$IN4/big?n=6000000; ck "and used" "^1 3750000 fq_codel [0-9]{4,}" "$(queues)"
p=$(daemon); kill -9 $p; ubus -t 10 wait_for fusion.portal; n=0; until [ "$(daemon)" != "$p" ] && fp status >/dev/null 2>&1; do n=$((n+1)); [ $n -gt 40 ] && break; $bb usleep 250000; done; sleep 1
ck "and there again after a crash of the daemon" "^1 3750000 fq_codel" "$(queues)"; fp account_set '{"name":"anna","down":0}' >/dev/null
ck "none is left when the limit is lifted" "^none$" "$(queues)"
p=$(daemon); kill -STOP $p
$ip link add eth9 type veth peer name far9; $ip netns add d9; mkdir -p /etc/netns/d9; $ip link set far9 netns d9; $ip link set eth9 master br-lan up
x d9 ip link set far9 up; x d9 ip addr add 192.168.77.240/24 dev far9; x d9 ip route add default via 192.168.77.1; sleep 1
ck "a new port while the daemon stands still: closed" "^000|^302" "$(web d9 -4 http://$IN4/ | cut -c1-60)"
ck "UDP too" "nothing" "$(x d9 python3 /t/udp.py $IN4 hi)"; kill -CONT $p; sleep 1
ports() { fp status | jf '@.ports[*]' | tr '\n' ' '; }
ck "listed" "eth9" "$(ports)"
$ip link set wlan0 nomaster; sleep 1
ck "wlan0 used elsewhere: no rule of ours sees it" "^eth9 $" "$(ports)"; $ip link set wlan0 master br-lan; sleep 1
ck "back" "^204.*302" "$(probe c1) $(probe c3)"

echo "== 5 the LAN gets another address"
# on the Pro kernel netifd leaves the veth out of the bridge after this, also without the extension
put_back() {
	local p
	for p in usb0 wlan0; do
		[ -e /sys/class/net/br-lan/brif/$p ] || { echo "(the test machine has lost $p, put back)"; $ip link set $p master br-lan; $ip link set $p up; sleep 3; }
	done
}
move_lan() {
	local c
	uci set network.lan.ipaddr=$1/24; uci commit network; /etc/init.d/network reload; sleep 6; put_back
	for c in c1 c2 c3; do x $c ip addr flush dev wl0; echo "$c $(dhcp $c wl0)"; done; G=http://$1:8880
}
move_lan 192.168.50.1
ck "c1 online with a new address, c3 at the page there" "^204.*302 http://192.168.50.1:8880/" "$(probe c1) $(probe c3)"
ck "page opens" "Sign in" "$(see c3)"
ck "old address of the router: nothing of it is left" "^192.168.50.1 *$" "$(nft list set bridge fusion_portal own4 | sed -n 's/.*{ \(.*\) }/\1/p')"
move_lan 192.168.77.1
ck "and back" "^204.*302 http://192.168.77.1:8880/" "$(probe c1) $(probe c3)"

echo "== 6 off, on, stop, forget"
gone() { nft list tables | grep fusion_portal || echo none; }
set_main enabled=0
ck "off: open, no table, no listener, no page" "^204 none 0 000" "$(probe c3 | cut -c1-3) $(gone) $(listeners) $(web c3 -4 $G/ | cut -c1-3)"
set_main enabled=1; sleep 1
ck "on: everybody signs in again" "^302.*302" "$(probe c1) $(probe c3)"; fp account_set '{"name":"anna","down":30000}' >/dev/null; signin c1 anna >/dev/null; q=$(queues)
/etc/init.d/fusion-portal stop; sleep 1
ck "stopped: open" "^204 none" "$(probe c3 | cut -c1-3) $(gone)"
ck "without queues" "^1 3750000 fq_codel.*/ none$" "$q / $(queues)"
/etc/init.d/fusion-portal start; ubus -t 10 wait_for fusion.portal; sleep 1
ck "started: c1 still signed in" "^204.*302" "$(probe c1) $(probe c3)"
/etc/init.d/fusion-portal forget
ck "forgotten: open, off, accounts kept" "^204 0 3 about" "$(probe c3 | cut -c1-3) $(uci get fusion_portal.main.enabled) $(grep -c 'config account' /etc/config/fusion_portal) $(ls /etc/fusion-portal | tr '\n' ' ')"
ck "nothing running" "^$" "$(ps w | grep -E '[f]usion-portal|[n]ft monitor')"
logread | grep -iE 'portald|fault|fusion-portal.*(nft|conntrack|cannot)' | cut -c17-300 | tail -30
finish
