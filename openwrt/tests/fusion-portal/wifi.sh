# real stations: the image's own hostapd on simulated radios (mac80211_hwsim). Strict verification with a copied address,
# remembered browsers, hostapd restarted, the hotspot switched off and on, use from the driver's counters
. /t/lib.sh
echo "== Wi-Fi, kernel $(uname -r)"
$ip link del wlan0; rm -f /etc/hotplug.d/ieee80211/*
for m in libarc4 ctr ccm gcm; do $bb insmod /lib/modules/$(uname -r)/$m.ko 2>/dev/null; done
$bb insmod /modules/mac80211.ko && $bb insmod /modules/mac80211_hwsim.ko radios=4 || { echo "FAIL no simulated radios"; finish; }
sleep 1
cat > /etc/config/wireless <<U
config wifi-device 'radio0'
	option type 'mac80211'
	option phy 'phy0'
	option band '2g'
	option channel '6'
	option htmode 'HT20'
	option disabled '0'
config wifi-iface 'ap0'
	option device 'radio0'
	option network 'lan'
	option mode 'ap'
	option ifname 'wlan0'
	option ssid 'Fusion Test'
	option encryption '${WPA:-psk2}'
	option key 'twelve letters'
U
internet; computer; lan_up; dhcp pc pc0
hotspot_up() { # waits for the access point; $1: seconds
	local n=0
	until [ -e /sys/class/net/br-lan/brif/wlan0 ] && ubus list hostapd.wlan0 >/dev/null 2>&1; do n=$((n+1)); [ $n -gt ${1:-60} ] && return 1; sleep 1; done
}
wifi reload 2>&1 | head -5; hotspot_up; echo "$(ls /sys/class/net/br-lan/brif | tr '\n' ' ') $(ubus list | grep hostapd | tr '\n' ' ')"
A=02:aa:00:00:00:0a KEY='key_mgmt=WPA-PSK'; [ "${WPA:-psk2}" = sae ] && KEY='key_mgmt=SAE ieee80211w=2'
station() { # station NAME PHY MAC
	$ip netns add $1 2>/dev/null; mkdir -p /etc/netns/$1; echo nameserver 192.168.77.1 > /etc/netns/$1/resolv.conf; iw phy $2 set netns name $1
	x $1 ip link set lo up; x $1 iw phy $2 interface add wl0 type station addr $3
	{ echo "ctrl_interface=/tmp/wpa.$1"; echo 'network={'; echo ' ssid="Fusion Test"'; echo ' psk="twelve letters"'; printf ' %s\n' $KEY; echo '}'; } > /tmp/wpa.$1.conf
}
join() { x $1 wpa_supplicant -B -i wl0 -D nl80211 -c /tmp/wpa.$1.conf -P /tmp/wpa.$1.pid >/dev/null 2>&1; }
# as join, and the way out is there before the first frame can go
join_routed() { join $1; local n=0; until x $1 ip route replace default via 192.168.77.1 dev wl0 onlink 2>/dev/null; do n=$((n+1)); [ $n -gt 200 ] && break; $bb usleep 10000; done; }
part() { kill $(cat /tmp/wpa.$1.pid) 2>/dev/null; sleep 1; }
cli() { local n=$1; shift; wpa_cli -p /tmp/wpa.$n -i wl0 "$@" 2>/dev/null; }
joined() { local n=0; until cli $1 status | grep -q wpa_state=COMPLETED; do n=$((n+1)); [ $n -gt 100 ] && { echo "$1 did not join"; return 1; }; $bb usleep 200000; done; }
# joined, and the interface lets packets out: that comes a moment later, and a browser that asks before gets nothing
rejoin() {
	local n=0
	cli $1 disconnect >/dev/null; cli $1 reconnect >/dev/null; joined $1
	until x $1 $bb ping -c 1 -W 1 192.168.77.1 >/dev/null 2>&1; do n=$((n+1)); [ $n -gt 20 ] && break; $bb usleep 100000; done
}
joins() { logread | grep -c "AP-STA-CONNECTED $A"; }
# a new association of s1 while it is there. It may look around for some seconds first and says COMPLETED meanwhile
join_again() {
	local c=$(joins) n=0
	cli s1 reassociate >/dev/null
	until [ $(joins) -gt $c ]; do n=$((n+1)); [ $n -gt 100 ] && { echo "s1 did not join again"; return 1; }; $bb usleep 200000; done; joined s1
}
# the first station does not come back while the copy is there
copy_in() { kill -STOP $(cat /tmp/wpa.s1.pid); join_routed s2; joined s2 || { part s2; join_routed s2; joined s2; }; }
copy_out() { part s2; kill -CONT $(cat /tmp/wpa.s1.pid); }
online() { fp status | jf '@.online.total'; }
station s1 phy1 $A; station s2 phy2 $A; station s3 phy3 02:aa:00:00:00:0c
join s1; joined s1; join s3; joined s3; echo "s1 $(dhcp s1 wl0)"; echo "s3 $(dhcp s3 wl0)"
# in about half of the starts of this machine odhcpd has not sent a single router advertisement by now, whatever is installed
n=0; until x s1 ip -6 addr show dev wl0 scope global | grep -q inet6; do n=$((n+1)); [ $n = 5 ] && { echo "no IPv6 yet, odhcpd once more"; /etc/init.d/odhcpd restart; }; [ $n -gt 40 ] && break; sleep 1; done
install_portal
fp account_set '{"name":"anna","password":"secret one"}' >/dev/null; fp account_set '{"name":"carl","password":"secret one","data":10}' >/dev/null
conf <<U
add_list fusion_portal.main.exempt_port='usb0'
set fusion_portal.main.enabled='1'
U
apply; sleep 1

echo "== 1 without strict verification"
ck "the port is Wi-Fi, encrypted, not isolated" "wifi.*false.*no_isolation" "$(fp ports | jf '@.ports[@.name="wlan0"].kind') $(fp status | jf '@.hotspots[0].open') $(fp status | jf '@.warnings')"
ck "s1 blocked" "^302" "$(probe s1)"
ck "anna on s1" 303 "$(signin s1 anna)"
ck "s1 online" "^204" "$(probe s1)"
# a radio with a transmit queue for each kind of traffic keeps its own queues; the rule holds the limit there
fp account_set '{"name":"anna","down":20000}' >/dev/null; sleep 1; n=$(ls -d /sys/class/net/wlan0/queues/tx-* | wc -l); r=$(nft list table netdev fusion_portal | sed -n 's/.*rate over \([0-9]*\) .*/\1/p' | tail -1)
if [ $n -gt 1 ]; then ck "a speed limit on a radio with $n transmit queues: by the rule, exactly" "^none 2500000 1$" "$(queues) $r $(logread | grep -c 'without queues: wlan0 has several')"
else ck "a speed limit on a radio with one transmit queue" "^1 2500000 .* 3125000$" "$(queues) $r"; fi
fp account_set '{"name":"anna","down":0}' >/dev/null; sleep 1
x s1 curl -s -m 60 -o /dev/null http://$IN4/big?n=20000000
down() { local d=$(fp sessions | jf '@.sessions[0].down'); echo ${d:-0}; }
u=$(down)
ck "use comes from the driver" "yes" "$([ $u -gt 20000000 ] && [ $u -lt 25000000 ] && echo yes $u || echo no $u)"
cli s1 disconnect >/dev/null; sleep 2
ck "away: not present" "false" "$(fp sessions | jf '@.sessions[0].present')"; cli s1 reconnect >/dev/null; joined s1
ck "back: still signed in" "^204" "$(T=15 probe s1)"; u2=$(down)
ck "the use went on from there" "yes" "$([ $u2 -ge $u ] && echo yes $u2 || echo no $u2)"
fp disconnect "{\"mac\":\"$A\"}" >/dev/null; sleep 1; joined s1
ck "disconnected: sent away once, joins again" "COMPLETED" "$(cli s1 status)"
ck "and is at the page" "^302" "$(T=15 probe s1)"
wifi down; sleep 4
ck "hotspot off: the daemon stays" "true on" "$(fp status | jf '@.enabled') $(fp status | jf '@.gate')"
ck "s1 lost it" "SCANNING|DISCONNECTED|AUTHENTICATING|ASSOCIATING" "$(cli s1 status | grep wpa_state)"; wifi up; hotspot_up; joined s1; sleep 2
ck "hotspot on again: at the page, not open" "^302" "$(T=15 probe s1)"
ck "control: anna on s1" 303 "$(signin s1 anna)"; I1=$(address s1); part s1
x s2 ip addr add $I1/24 dev wl0; join s2; joined s2; x s2 ip route replace default via 192.168.77.1
ck "control: the copy is online without a password" "^204" "$(T=15 probe s2)"; part s2
joined s3; left() { fp sessions | jf '@.sessions[@.kind="guest"].left'; }
ck "a guest on s3" 303 "$(guest s3)"; l=$(left); cli s3 disconnect >/dev/null; sleep 5
ck "gone, and still known" "^false$" "$(fp sessions | jf '@.sessions[@.kind="guest"].present')"; cli s3 reconnect >/dev/null; joined s3
ck "back: online without signing in, and its time went on" "^204 yes" "$(T=15 probe s3 | cut -c1-3) $(went_on $l $(left))"; logout s3 >/dev/null

echo "== 2 strict"
join s1; joined s1; x s1 ip route replace default via 192.168.77.1
ck "s1 online before" "^204" "$(T=15 probe s1)"
conf <<U
set fusion_portal.main.strict='1'
set fusion_portal.main.remember='1'
set fusion_portal.main.guest_down='0'
set fusion_portal.main.guest_up='0'
U
apply; sleep 1
ck "everybody signs in again when it is switched on" "^302" "$(probe s1)"
x s1 curl -s "$G/login" > /tmp/p.s1
ck "the page says it" "again each time" "$(text s1)"
# with a cookie the page asks once more (?again), so the form is taken from there
strict_form() { x $1 curl -s "$G/?again" | sed -n 's/.*name="form" value="\([0-9a-f]*\)".*/\1/p' | head -1; }
strict_post() { local n=$1 p=$2 f=$(strict_form $1); shift 2; x $n curl -s -m 20 -D /tmp/h.$n -o /tmp/p.$n -w '%{http_code}' -H "Origin: $G" --data-urlencode "form=$f" "$@" $G/$p; }
cookie() { tr -d '\r' < /tmp/h.$1 | sed -n 's/^Set-Cookie: \(fusion_portal=[0-9a-f][0-9a-f]*\);.*/\1/p'; }
keep() { local k=$(cookie s1); [ -z "$k" ] || echo "$k" > /tmp/token; }
open_page() { x s1 curl -s -m 20 -D /tmp/h.s1 -o /tmp/p.s1 -b "$(cat /tmp/token)" $G/; keep; }     # the remembered browser
ck "anna, remembered" 303 "$(strict_post s1 login --data-urlencode user=anna --data-urlencode 'password=secret one' -d remember=1)"; keep; K1=$(cat /tmp/token)
ck "a token" "fusion_portal=[0-9a-f]{64}" "$K1"
ck "closed to scripts and other sites" "HttpOnly; SameSite=Strict" "$(grep -i set-cookie /tmp/h.s1)"
ck "online" "^204" "$(probe s1)"
ck "only its hash is kept" "^0$" "$(grep -c "${K1#*=}" /etc/fusion-portal/state.json)"
cli s1 disconnect >/dev/null; sleep 1
ck "leaving ends the session" "^0$" "$(online)"; cli s1 reconnect >/dev/null; joined s1
ck "after joining again: blocked" "^302" "$(T=15 probe s1)"
# IPv6 needs a moment longer after joining than IPv4
n=0; until p6=$(probe6 s1); case $p6 in 302*) true;; *) false;; esac; do n=$((n+1)); [ $n -gt 10 ] && break; echo "IPv6 not yet: $p6"; sleep 1; done
ck "led to the page by IPv6 it is sent on to the address that has its cookie" "^303 http://192.168.77.1:8880/" "$(web s1 -6 "$(echo "$p6" | sed 's/^302 \([^ ]*\) .*/\1/')")"; open_page
ck "the browser signs in by itself" "303" "$(head -1 /tmp/h.s1)"
ck "with a new token" "yes" "$([ "$(cat /tmp/token)" != "$K1" ] && echo yes)"
ck "online" "^204" "$(probe s1)"
join_again; r=$(x s1 curl -s $G/ | grep -o refresh | head -1); x s1 curl -s "$G/?again" > /tmp/p.s1
ck "a browser without the cookie is asked once more, then sees the ways to sign in" "refresh.*User name and password.*Continue as a guest" "$r $(text s1)"
ck "the form's own address shows it at once" "^0 1$" "$(x s1 curl -s $G/login > /tmp/p.s1; grep -c refresh /tmp/p.s1) $(grep -c 'name="remember"' /tmp/p.s1)"; open_page
ck "online again" "^204" "$(probe s1)"

echo "== 3 a copied address, 4 times, while the first station downloads"
leaks=0 runs=0 ended=0 before=0
for i in 1 2 3 4; do
	load s1; sleep 1; on=$(probe s1 | cut -c1-3); rm -f /tmp/stop; x s2 python3 /t/leak.py /tmp/stop > /tmp/leak 2>&1 & L=$!
	copy_in || break; sleep 2; : > /tmp/stop; wait $L; runs=$((runs+1)); r=$(cat /tmp/leak); echo "run $i: s1 before $on; the copy: $r"
	[ "$on" = 204 ] && before=$((before+1)) || fp log '{"limit":12}' | jf '@.entries[*]' | cut -c1-160
	case $r in 0\ answers*) ;; *) leaks=$((leaks+1));; esac; [ "$(online)" = 0 ] && ended=$((ended+1))
	copy_out; unload; rejoin s1; open_page
done
ck "4 runs with a session to steal, nothing for the copy, the session ended each time" "^4 4 0 4$" "$runs $before $leaks $ended"

echo "== 3b the same beside 60 guests with an allowance, while LuCI is open: hostapd waits only a tenth of a second for the daemon"
uci set fusion_portal.main.guest_data=500; uci commit fusion_portal; apply; sleep 1; rejoin s1; open_page
ck "60 guests that nobody carries" "^60 guests" "$(ucode /t/crowd.uc 300 60)"
# what the list of devices asks every five seconds, here without a break
cat > /tmp/luci.uc <<'U'
import { connect } from 'ubus'; import * as fs from 'fs';
let bus = connect(null, 100), took = [];
while (!fs.access('/tmp/luci.stop')) {
	let a = clock(true), b; bus.call('fusion.portal', 'status', {}); bus.call('fusion.portal', 'sessions', {}); b = clock(true);
	push(took, int((b[0] - a[0]) * 1000 + (b[1] - a[1]) / 1000000));
}
print(length(took), ' times status and sessions, ', max(...took), ' ms at the most\n');
U
rm -f /tmp/luci.stop; ucode /tmp/luci.uc > /tmp/luci.said & Q=$!
leaks=0 runs=0 before=0
for i in 1 2 3 4; do
	# the page's answer comes between two of those questions: without the pause the copy would always join at the same point of one
	rejoin s1; open_page; $bb usleep $((i*1100000)); on=$(probe s1 | cut -c1-3); rm -f /tmp/stop; x s2 python3 /t/leak.py /tmp/stop > /tmp/leak 2>&1 & L=$!
	copy_in || break; sleep 5; : > /tmp/stop; wait $L; runs=$((runs+1)); r=$(cat /tmp/leak); echo "run $i: s1 before $on; the copy: $r"
	[ "$on" = 204 ] && before=$((before+1)); case $r in 0\ answers*) ;; *) leaks=$((leaks+1));; esac
	copy_out
done
rejoin s1; open_page
: > /tmp/luci.stop; wait $Q; cat /tmp/luci.said
ck "4 runs with a session to steal, nothing for the copy" "^4 4 0$" "$runs $before $leaks"
uci set fusion_portal.main.guest_data=0; uci set fusion_portal.main.guest=0; uci commit fusion_portal; apply; sleep 2; uci set fusion_portal.main.guest=1; uci commit fusion_portal; apply; sleep 1

echo "== 4 is it hostapd's waiting that keeps the copy out? The daemon made slow, and only one of the two notices left on"
copy() {
	rejoin s1; open_page; on=$(probe s1 | cut -c1-3); rm -f /tmp/stop; x s2 python3 /t/leak.py /tmp/stop > /tmp/leak 2>&1 & L=$!
	copy_in; sleep 2; : > /tmp/stop; wait $L; echo "$on $(cat /tmp/leak)"; copy_out
}
cp /usr/libexec/fusion-portald /tmp/daemon.good
changed() { # changed MILLISECONDS SED
	sed "s/^	shut(\[s\]);/	for (let n = clock(true), m = n; (m[0] - n[0]) * 1000 + (m[1] - n[1]) \/ 1000000 < $1; m = clock(true)) ;\n	shut([s]);/; $2" /tmp/daemon.good > /usr/libexec/fusion-portald
	/etc/init.d/fusion-portal restart; ubus -t 20 wait_for fusion.portal; sleep 1
	ck "both changes are in" "^2$" "$(grep -vxFf /tmp/daemon.good /usr/libexec/fusion-portald | wc -l)"
}
NO_KERNEL='s/^	if (cfg.strict) return associated(mac, .reconnect.);/	if (cfg.strict) return;/' NO_HOSTAPD="s/if (req.type in STATION) associated/if (false) associated/"
changed 60 "$NO_KERNEL"
ck "60 ms late, hostapd's question only: nothing for the copy" "^204 0 answers.*204 0 answers" "$(copy) $(copy)"
changed 60 "$NO_HOSTAPD"; echo "60 ms late, the kernel's events only: $(copy) $(copy)"
changed 5000 "$NO_KERNEL"
ck "control: 5 s late something gets through, so the test can see it" "^204 [1-9]" "$(copy)"
cat /tmp/daemon.good > /usr/libexec/fusion-portald; /etc/init.d/fusion-portal restart; ubus -t 20 wait_for fusion.portal; rejoin s1; open_page

echo "== 5 other ends"
ck "s1 online" "^204" "$(probe s1)"
ck "s3: guest" 303 "$(strict_post s3 guest)"
/etc/init.d/wpad restart; sleep 1
ck "hostapd restarted: nobody is signed in" "^0$" "$(online)"
hotspot_up 5 || { wifi up; hotspot_up 40; }; joined s1
ck "and events come again" "^ok" "ok $(fp status | jf '@.warnings' | grep strict_events && echo missing)"; open_page
ck "signed in by the token" "^204" "$(T=15 probe s1)"; join_again
ck "watched again: a new association ends it" "^302" "$(T=15 probe s1)"
fp revoke_tokens '{"name":"anna"}' >/dev/null; x s1 curl -s -m 20 -D /tmp/h.s1 -o /tmp/p.s1 -b "$(cat /tmp/token)" $G/
ck "revoked: the form, and the cookie is taken back" "User name.*Max-Age=0" "$(text s1) $(grep -i set-cookie /tmp/h.s1)"

echo "== 6 a data limit on the air: the station is sent away once"
ck "carl" 303 "$(strict_post s1 login -d user=carl -d 'password=secret one')"
c=$(joins); x s1 curl -s -m 30 -o /dev/null -w '%{size_download} bytes\n' http://$IN4/big?n=90000000; sleep 3; joined s1
ck "one new association" "^1$" "$(($(joins)-c))"
logread | grep -iE 'portald|fusion-portal.*(nft|conntrack|cannot|internal)' | cut -c17-170 | tail -25
finish
