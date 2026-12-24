# what other settings mean for the page, a device with IPv6 only, a crowd at the page, and how many frames the gate sees
. /t/lib.sh
echo "== extra, kernel $(uname -r)"; setup; install_portal
fp account_set '{"name":"anna","password":"secret one"}' >/dev/null
echo "== 1 what the rest of the settings say"
warnings() { fp status | jf '@.warnings'; }
ck "LAN zone accepts" "true" "$(fp status | jf '@.lan_input')"
uci set firewall.@zone[0].input=REJECT; uci commit firewall
ck "LAN zone refuses" "false.*lan_input" "$(fp status | jf '@.lan_input') $(warnings)"
uci -q batch <<U
add firewall rule
set firewall.@rule[-1].src='lan'
set firewall.@rule[-1].proto='tcp'
set firewall.@rule[-1].dest_port='53 8880-8882'
set firewall.@rule[-1].target='ACCEPT'
U
uci commit firewall
ck "with a rule for the ports" "true" "$(fp status | jf '@.lan_input')"
uci delete firewall.@rule[-1]; uci set firewall.@zone[0].input=ACCEPT; uci commit firewall
cat > /etc/config/wireless <<U
config wifi-iface 'ap0'
	option mode 'ap'
	option network 'lan'
	option ssid 'Test "x"'
	option ifname 'wlan0'
	option encryption 'none'
U
hotspot() { fp status | jf "@.hotspots[0].$1"; }
ck "open hotspot" "true.*hotspot_open.*no_isolation" "$(hotspot open) $(warnings)"
uci set wireless.ap0.encryption=sae-mixed; uci set wireless.ap0.isolate=1; uci commit wireless
ck "WPA3, isolated" "^false true true" "$(hotspot open) $(hotspot wpa3) $(hotspot isolate)"
conf <<U
add_list fusion_portal.main.exempt_port='usb0'
set fusion_portal.main.enabled='1'
set fusion_portal.main.guest_time='99999999'
set fusion_portal.main.guest_down='0'
set fusion_portal.main.guest_up='0'
set fusion_portal.main.page_port='80; reboot'
U
apply; sleep 1
ck "a setting out of range: the usual one, and a line in the log" "10080.*out of range" "$(fp client '{"ip":"192.168.77.145"}' | jf '@.guest_limits.time') $(logread | grep 'out of range' | tail -1)"
ck "without a title the page has the name of the hotspot" '<h1[^>]*>Test &quot;x&quot;</h1>' "$(see c3 >/dev/null; cat /tmp/p.c3)"
uci set wireless.ap0.ssid='Another. One'; uci commit wireless; ck "and the new one when it changes" "^Another. One.*Sign in to use the internet" "$(see c3 | sed 's/^ *//')"
ck "and a port that is none" "^302 http://192.168.77.1:8880/" "$(probe c3)"
set_main() { uci set fusion_portal.main.$1; uci commit fusion_portal; apply; sleep 2; }
set_main guest_data=500MB
ck "a limit that cannot be read: no guests, not guests without a limit" "Guest access is off" "$(guest c3; text c3)"; set_main guest_data=0
set_main page_port=8880; set_main catch_port=8880
ck "the same port twice: the usual ones" "^302 http://192.168.77.1:8880/.*200.*000 *0\.[0-3]" "$(probe c3) $(web c3 -4 $G/) $(web c3 -4 https://$IN4/)"; set_main catch_port=8881
set_main bridge=br-wlan
ck "a bridge that is not there is said to be open" "^204.*error there is no bridge br-wlan" "$(probe c3) $(fp status | jf '@.gate') $(fp status | jf '@.error')"; set_main bridge=br-lan
ck "and closed again" "^302.*on" "$(probe c3) $(fp status | jf '@.gate')"

echo "== 2 a device with IPv6 only, and one with an address of its own choice"
x c3 ip -4 addr flush dev wl0
echo "nameserver $(x c3 ip -6 route show default | sed 's/.*via \([^ ]*\).*/\1/')%wl0" > /etc/netns/c3/resolv.conf
ck "probe" "^302 http://\[f[cd]" "$(probe6 c3)"
G4=$G; G=$(probe6 c3 | sed 's/^302 \(.*\)\/ .*/\1/')
ck "signs in there" 303 "$(guest c3)"
ck "online" "^204" "$(probe6 c3)"
ck "signs out there" "303 302" "$(logout c3) $(probe6 c3 | cut -c1-3)"; G=$G4
x c3 ip addr add 192.168.77.99/24 dev wl0; x c3 ip route replace default via 192.168.77.1; echo nameserver 8.8.8.8 > /etc/netns/c3/resolv.conf
ck "own address, own DNS server: the page" "^302" "$(probe c3)"
ck "signs in" "303 204" "$(guest c3) $(web c3 -4 http://$IN4/generate_204 | cut -c1-3)"; logout c3 >/dev/null

echo "== 3 a crowd at the page"
i=0; while [ $i -lt 60 ]; do x c3 curl -s -m 20 -o /dev/null -w '%{http_code}\n' $G/ & i=$((i+1)); done > /tmp/crowd
n=0; until [ $(wc -l < /tmp/crowd) -ge 60 ] || [ $n -gt 40 ]; do n=$((n+1)); sleep 1; done
ck "60 pages at once, one device" "^60" "$(grep -c 200 /tmp/crowd)"
ck "somebody else is still served" 303 "$(signin c1 anna)"
# a form that never arrives holds one of the page server's few places until its timeout
x c3 python3 -c "
import socket, time
held = []
for i in range(30):
    s = socket.create_connection(('192.168.77.1', 8880), 5); held.append(s)
    s.sendall(b'POST /login HTTP/1.1\r\nHost: 192.168.77.1:8880\r\nOrigin: http://192.168.77.1:8880\r\nContent-Length: 100\r\n\r\n')
time.sleep(40)" & sleep 2
echo "the page for somebody else while 30 forms never arrive: $(T=60 web c2 -4 $G/ | tr '\n' ' ')"
ck "who is signed in notices nothing" "^204" "$(probe c1)"

echo "== 4 reading by the user of the page"
ck "settings and state are root's" "^-rw------- .*fusion_portal.*-rw-------.*state" "$(ls -l /etc/config/fusion_portal /etc/fusion-portal/state.json | tr '\n' ' ')"
ck "private directory" "drwx------" "$(ls -ld /var/run/fusion-portal/private)"
ck "no password check left behind" "^0$" "$(ls /var/run/fusion-portal/private | grep -c check)"

echo "== 5 how many frames of a long download the gate sees"
nft insert rule bridge fusion_portal from_device iifname wlan0 counter; nft insert rule bridge fusion_portal to_device oifname wlan0 counter
a=$(rx c1); x c1 curl -s -o /dev/null http://$IN4/big?n=3000000000; a=$(( ($(rx c1)-a)/1000000 ))
n=$(nft list table bridge fusion_portal | sed -n 's/.*counter packets \([0-9]*\) .*/\1/p' | awk '{s+=$1} END{print s}')
ck "3 GB, fewer than 100 frames" "^yes" "$([ $a -gt 2900 ] && [ $n -lt 100 ] && echo yes || echo no) $a MB, $n frames"
logout c1 >/dev/null

echo "== 6 one device signs in and out all the time"
f=$(tok c2) i=0 bad=
while [ $i -lt 70 ]; do
	i=$((i+1)); for p in guest logout; do
		x c2 curl -s -m 5 -o /dev/null -H "Origin: $G" -d form=$f $G/$p
		[ $p = logout ] || case "$(T=3 probe c2) $(T=3 probe6 c2)" in 204*\ 204*) ;; *) bad="$bad $i";; esac
	done
done
ck "online after each of 70 sign-ins, IPv4 and IPv6" "^none$" "${bad:-none}"

echo "== 7 lists that somebody tries to fill"
R=$(cat /sys/class/net/br-lan/address)
entries() { nft -j list $1 bridge fusion_portal $2 | grep -o '"concat"' | wc -l; }
x c1 python3 /t/tricks.py syns 25 $R; n=$(entries map web4); sleep 2
ck "a flood of requests by devices without a sign-in does not fill the map" "^yes" "$([ $n -gt 5000 ] && [ $n -lt 16384 ] && echo yes || echo no) $n"
ck "a new device is led to the page right after it" "^302 http://192.168.77.1:8880/" "$(probe c3)"
ck "140 devices that nobody carries" "^140 guests" "$(ucode /t/crowd.uc 300 140)"
x c1 python3 /t/tricks.py invent 300 140 $R; sleep 1; n=$(entries set seen4)
ck "each writes down 20 of the 60 addresses it makes up" "^yes" "$([ $n -ge 2700 ] && [ $n -le 2900 ] && echo yes || echo no) $n"
ck "the next one who signs in is online" "303 204" "$(guest c3) $(web c3 -4 http://$IN4/generate_204)"
finish
