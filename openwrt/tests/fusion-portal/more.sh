# what strangers and other sites may try, passwords, managing from a phone, beside an extension that takes over names and
# TCP, strict verification on a cable, two hundred accounts, the last day of an account, rules the kernel refuses
. /t/lib.sh
echo "== more, kernel $(uname -r)"; setup; fake_hostapd; install_portal
for a in '"anna"' '"chef","manage":true' "\"<b>x</b> & Co\""; do fp account_set "{\"name\":$a,\"password\":\"secret one\"}" >/dev/null; done
conf <<U
add_list fusion_portal.main.exempt_port='usb0'
set fusion_portal.main.enabled='1'
set fusion_portal.main.guest_down='0'
set fusion_portal.main.guest_up='0'
set fusion_portal.main.title='<script>alert(1)</script> Cafe "Zur Post" & Söhne'
set fusion_portal.main.notice='Line one <img src=x>
line two'
U
apply; sleep 1
set_main() { uci set fusion_portal.main.$1; uci commit fusion_portal; apply; sleep 1; }

echo "== 1 what people and settings write stays text"
x c3 curl -s $G/ > /tmp/p.c3
ck "title and notice" "^0 [12]$" "$(grep -c '<script>\|<img' /tmp/p.c3) $(grep -c '&lt;script&gt;alert(1)&lt;/script&gt; Cafe &quot;Zur Post&quot; &amp; Söhne' /tmp/p.c3)"
ck "name with markup" 303 "$(signin c3 '<b>x</b> & Co')"; see c3 >/dev/null
ck "is text" "&lt;b&gt;x&lt;/b&gt; &amp; Co" "$(cat /tmp/p.c3)"
ck "and a name for nft" '"ok": true' "$(fp account_set '{"name":"<b>x</b> & Co","data":5,"down":1000}' | tr -d '\n')"; logout c3 >/dev/null

echo "== 2 forms from elsewhere"
f=$(tok c3); send() { x c3 curl -s -o /tmp/p.c3 -w '%{http_code}' "$@"; }
ck "another site's form" 403 "$(send -H 'Origin: http://evil.example' -d form=$f $G/guest)"
ck "Origin null" 403 "$(send -H 'Origin: null' -d form=$f $G/guest)"
ck "another site by Referer" 403 "$(send -H 'Referer: http://evil.example/' -d form=$f $G/guest)"
ck "a name that points here (rebinding)" 403 "$(send -H 'Host: evil.example:8880' -H 'Origin: http://evil.example:8880' -d form=$f $G/guest)"
ck "reading by such a name leads to the address" "^303 http://192.168.77.1:8880/" "$(x c3 curl -s -o /dev/null -w '%{http_code} %{redirect_url}' -H 'Host: evil.example:8880' $G/)"
ck "no token" "open for too long" "$(send -H "Origin: $G" -d x=1 $G/guest; text c3)"
ck "another device's token" "open for too long" "$(send -H "Origin: $G" -d form=$(tok c2) $G/guest; text c3)"
ck "nobody was signed in by all this" "^302" "$(probe c3)"
ck "right token, no Origin (old browsers)" 303 "$(send -d form=$f $G/guest)"
ck "logout needs it too" "open for too long|online" "$(send -H "Origin: $G" -d x=1 $G/logout; text c3)"
ck "still online" "^204" "$(probe c3)"; logout c3 >/dev/null
ck "a big form" "^(200|403|413)" "$(head -c 200000 /dev/zero | tr '\0' a | x c3 curl -s -o /dev/null -w '%{http_code}' -m 10 -H "Origin: $G" --data-binary @- $G/login)"
ck "a wrong length" "[0-9]" "$(x c3 curl -s -o /dev/null -w '%{http_code}' -m 25 -H 'Content-Length: 100' -H "Origin: $G" -d a=b $G/login)"
ck "paths outside" "^404|^403|^400|^000" "$(x c3 curl -s -o /dev/null -w '%{http_code}' --path-as-is $G/../../etc/passwd)"
cp /t/ask.uc /tmp/ask.uc; chmod 644 /tmp/ask.uc
ck "what the page's user may ask for" "^client=yes status=no accounts=no account_set=no disconnect=no save=no uci=no" "$(python3 -c "import os; os.setgid(65534); os.setuid(65534); os.execv('/usr/bin/ucode', ['ucode', '/tmp/ask.uc'])" 2>&1 | tail -1)"

echo "== 3 wrong passwords"
for i in 1 2 3 4 5; do signin c3 anna wrong$i >/dev/null; done
ck "the sixth has to wait, the right one too" "Too many wrong passwords.*s" "$(signin c3 anna; text c3)"
ck "another device may" 303 "$(signin c2 anna)"; logout c2 >/dev/null
greet() { x c3 $bb ping -c 1 -W 1 192.168.77.1 >/dev/null; }
n=0 i=0; while [ $i -lt 25 ]; do
	i=$((i+1)); x c3 ip link set wl0 address $(printf '4e:00:00:00:01:%02x' $i); greet; r=$(signin c3 user$i nope; text c3)
	case $r in *many*) break;; esac; n=$((n+1))
done
ck "a new address each time does not help for long" "^(1[0-9]|2[0-1])$" "$n"
ck "guests are not held up by it" 303 "$(guest c1)"; x c3 ip link set wl0 address 4e:00:00:00:00:03; greet
ck "one entry for the same refusal" "^[1-9]" "$(fp log '{"filter":"refused"}' | jf '@.entries[*].count' | sort -n | tail -1)"; sleep 95

echo "== 4 managing from a phone"
ck "refused with the default password" "still the default one" "$(post c3 manage --data-urlencode password=root; text c3)"
ck "status" "true.*default_password" "$(fp status | jf '@.default_password') $(fp status | jf '@.warnings')"
printf 'better one\nbetter one\n' | passwd root >/dev/null 2>&1; fp status > /dev/null; sleep 1
ck "status after the change" "false" "$(fp status | jf '@.default_password')"
ck "wrong" "Wrong password" "$(post c2 manage --data-urlencode password=nope; text c2)"
ck "right" 303 "$(post c2 manage --data-urlencode 'password=better one')"
ck "LuCI opens for it" "^200" "$(web c2 -4 http://192.168.77.1/)"
ck "SSH too" "SSH-2.0" "$(x c2 python3 -c "import socket; print(socket.create_connection(('192.168.77.1', 22), 2).recv(20))")"
ck "not the internet" "^302" "$(probe c2)"
ck "not for others" "^302" "$(web c3 -4 http://192.168.77.1/)"
ck "page" "open for 30 min" "$(x c2 curl -s $G/manage > /tmp/p.c2; text c2)"
ck "state" "manage" "$(fp client '{"ip":"192.168.77.144"}' | jf '@.state')"
ck "a guest beside it" 303 "$(guest c2)"
ck "both" "^204.*200" "$(probe c2) $(web c2 -4 http://192.168.77.1/)"
ck "\"lock them again\": only the pages, the guest stays online" "^303 204.*000" "$(post c2 logout -d only=manage) $(probe c2) $(web c2 -4 http://192.168.77.1/)"
post c2 manage --data-urlencode 'password=better one' >/dev/null
ck "no LuCI session left behind" "^[01]$" "$(ubus call session list | grep -c '"username": "root"')"; logout c2 >/dev/null
ck "locked again by signing out" "^302" "$(web c2 -4 http://192.168.77.1/)"

echo "== 5 tricks"
x c3 ip link add link wl0 name wl0.0 type vlan id 0; x c3 ip link set wl0.0 up; x c3 ip addr add 192.168.77.250/24 dev wl0.0
x c3 ip route add $IN4/32 via 192.168.77.1 dev wl0.0 src 192.168.77.250
ck "priority-tagged frames" "nothing" "$(x c3 python3 /t/udp.py $IN4 hi)"
ck "priority-tagged TCP" "^000|^302" "$(web c3 -4 https://$IN4/)"; x c3 ip link del wl0.0
ck "a server on the page's port" "^000" "$(web c3 -4 http://$IN4:8880/)"
ck "a server on the DHCP port" "nothing" "$(x c3 python3 /t/tricks.py port67 $IN4)"
ck "names are held to a rate" "^answers (6[0-9]|[7-9][0-9]) of 400" "$(x c3 python3 /t/tricks.py names)"
x c3 ip addr add 192.168.77.1/24 dev wl0; x c3 python3 /t/tricks.py arp 192.168.77.1; x c3 ip addr del 192.168.77.1/24 dev wl0
ck "a stranger who claims to be the router is not heard on another port" "^clean" "$(x pc ip neigh show 192.168.77.1 | grep 4e:00 || echo clean)"
for c in c1 c2; do x $c ip neigh flush dev wl0; done
S1=$(address c1); x c1 python3 /t/tricks.py hold 7777 $IN4 & sleep 1; x c3 ip addr add $S1/32 dev wl0
ck "sending into a signed-in device's flow, from its address and port: no answers" "^0 answers" "$(x c3 python3 /t/tricks.py steal $S1 7777 $IN4)"; x c3 ip addr del $S1/32 dev wl0

echo "== 6 beside another extension that takes over names and TCP"
python3 /t/tricks.py other & $ip rule add fwmark 1 lookup 100; $ip route add local 0.0.0.0/0 dev lo table 100
nft -f - <<R
table inet other {
	set local4 { type ipv4_addr; flags interval; elements = { 127.0.0.0/8, 10.0.0.0/8, 192.168.0.0/16, 172.16.0.0/12 }; }
	chain nat { type nat hook prerouting priority dstnat - 1; policy accept; iifname "br-lan" udp dport 53 redirect to :1053; }
	chain mangle { type filter hook prerouting priority mangle - 1; policy accept; iifname != "br-lan" return
		ip daddr @local4 return
		meta l4proto tcp tproxy ip to 127.0.0.1:1602 meta mark set 1 accept
	}
}
R
sleep 1
ck "not signed in: names from it" "198.18.0.5" "$(x c3 $bb nslookup example.com 192.168.77.1 2>&1)"
ck "not signed in: the page" "^302 http://192.168.77.1:8880/" "$(web c3 -4 http://example.com/)"
ck "HTTPS refused" "^000" "$(web c3 -4 https://example.com/)"
ck "signed in: through it" "^299" "$(web c1 -4 http://example.com/)"
ck "its names" "198.18.0.5" "$(x c1 $bb nslookup example.com 192.168.77.1 2>&1)"
ck "guest: LuCI still closed" "^000" "$(web c1 -4 http://192.168.77.1/)"
ck "signed out: cut from it too" "^302" "$(logout c1 >/dev/null; web c1 -4 http://example.com/)"
nft delete table inet other; $ip rule del fwmark 1 lookup 100

echo "== 7 strict on a cable"
set_main title=; set_main strict=1
ck "account c2" 303 "$(signin c2 anna)"
$ip link set wlan0 down; $bb usleep 300000; $ip link set wlan0 up; sleep 3
ck "cable out and in" "^302.*unplugged" "$(probe c2) $(see c2)"
ck "account c2 once more" 303 "$(signin c2 anna)"; set_main strict=0
ck "strict off: goes on" "^204" "$(probe c2)"; logout c2 >/dev/null

echo "== 8 many accounts"
t0=$(cut -d. -f1 /proc/uptime); ubus -t 90 call fusion.portal accounts_create '{"count":200,"prefix":"gast-","digits":3,"time":60,"devices":1}' > /tmp/many
ck "200 accounts" "^200 200$" "$(jf '@.accounts[*].password' < /tmp/many | sort -u | wc -l) $(grep -c "option name 'gast-" /etc/config/fusion_portal)"; echo "in $(($(cut -d. -f1 /proc/uptime)-t0)) s"
u=$(jf '@.accounts[7].name' < /tmp/many) w=$(jf '@.accounts[7].password' < /tmp/many)
ck "one of them signs in" 303 "$(signin c2 "$u" "$w")"
ck "the passwords are nowhere" "^0$" "$(cat /etc/config/fusion_portal /etc/fusion-portal/* | grep -c "${w:-.}")"
ck "nor in the log" "^0$" "$(logread | grep -c "${w:-.}")"
uci set fusion_portal.main.notice='staged, not committed'; fp account_delete "{\"name\":\"$u\"}" >/dev/null
ck "deleted: out" "^302" "$(probe c2)"
ck "somebody's staged change stays staged" "staged.* 0$" "$(uci changes fusion_portal | head -1) $(grep -c 'staged, not' /etc/config/fusion_portal)"; uci revert fusion_portal

echo "== 9 the last day of an account"
date -s '2026-12-23 12:00:00' >/dev/null; mkdir -p /var/state; : > /var/state/dnsmasqsec; ACTION=stratum sh /etc/hotplug.d/ntp/60-fusion-portal
fp account_set '{"name":"anna","valid_until":"2026-12-24"}' >/dev/null
ck "anna" 303 "$(signin c2 anna)"
ck "ends with that day" "^1[23][0-9]{4}" "$(fp sessions | jf '@.sessions[0].left')"
# the end that the page shows and the one at which the kernel shuts the gate by itself
ends() { echo "$(fp sessions | jf '@.sessions[0].left') $(nft -j list set bridge fusion_portal by_mac | jf '@.nftables[*].set.elem[*].elem.expires' | sort -n | tail -1)"; }
date -s '2026-12-22 12:00:00' >/dev/null; ACTION=step sh /etc/hotplug.d/ntp/60-fusion-portal
ck "the clock is put back a day: a day more, in the kernel too" "^21[56][0-9]{3} 21[56][0-9]{3}$" "$(ends)"
uci set system.@system[0].timezone=UTC12; uci set system.@system[0].zonename=Test; /etc/init.d/system reload; ACTION=stratum sh /etc/hotplug.d/ntp/60-fusion-portal
ck "twenty hours to the west the day ends twenty hours later" "^28[78][0-9]{3} 28[78][0-9]{3}$" "$(ends)"; uci revert system; /etc/init.d/system reload
ck "two forms at once, a double click" "^303 303$" "$(logout c2 >/dev/null; f=$(tok c2); for i in 1 2; do x c2 curl -s -m 20 -o /dev/null -w '%{http_code}\n' -H "Origin: $G" -d form=$f -d user=anna --data-urlencode 'password=secret one' $G/login & done | sort | tr '\n' ' ' | sed 's/ $//')"
date -s '2026-12-25 00:00:05' >/dev/null; ACTION=step sh /etc/hotplug.d/ntp/60-fusion-portal
ck "the clock is set: over" "^302.*expired" "$(probe c2) $(see c2)"
ck "and no new sign-in" "expired" "$(signin c2 anna; text c2)"

echo "== 10 rules that the kernel refuses"
R=/usr/share/ucode/fusion-portal/rules.uc; cp $R /tmp/rules.good; sed -i 's/type filter hook prerouting priority/type filter hook nonsense priority/' $R
/etc/init.d/fusion-portal stop; /etc/init.d/fusion-portal start; ubus -t 20 wait_for fusion.portal; sleep 1
ck "daemon stays, says so" "error.*rules" "$(fp status | jf '@.gate') $(fp status | jf '@.warnings')"; fp status | jf '@.error' | head -3
ck "nobody is told to be signed in" "did not work" "$(guest c3; text c3)"
cp /tmp/rules.good $R; /etc/init.d/fusion-portal restart; ubus -t 20 wait_for fusion.portal; sleep 1
ck "repaired" "on 302" "$(fp status | jf '@.gate') $(probe c3 | cut -c1-3)"

echo "== 11 a device that becomes exempt while it is signed in"
guest c3 >/dev/null; conf <<U
set fusion_portal.t1=trusted
set fusion_portal.t1.mac='4e:00:00:00:00:03'
U
apply; sleep 1
ck "its page leads to the settings, without a password" 'href="http://192.168.77.1/"' "$(x c3 curl -s $G/manage | grep -v 'name="password"')"
ck "without the limits of its session" "^204.*200.*trusted" "$(probe c3) $(web c3 -4 http://192.168.77.1/) $(fp client '{"ip":"192.168.77.145"}' | jf '@.state')"

echo "== 12 the USB port to a computer is known by its bus, not by its name"
if $bb insmod /modules/dummy_hcd.ko; then
	mount -t configfs none /sys/kernel/config 2>/dev/null; g=/sys/kernel/config/usb_gadget/t; mkdir -p $g/configs/c.1 $g/functions/ncm.x
	echo 0x1d6b > $g/idVendor; echo 0x0104 > $g/idProduct; ln -s $g/functions/ncm.x $g/configs/c.1/; ls /sys/class/udc | tail -1 > $g/UDC; sleep 1
	d=$(cat $g/functions/ncm.x/ifname); $ip link set $d master br-lan; $ip link set $d up; sleep 1
	ck "exempt whatever its name" "gadget.*$d" "$(fp ports | tr -d '\n\t' | grep -o "\"$d\",\"kind\": \"[a-z]*\"") $(nft list set bridge fusion_portal exempt | tr -d '\n\t')"
else echo "SKIP no dummy_hcd for this kernel"; fi
logread | grep -iE 'portald|fusion-portal.*(nft|conntrack|cannot|internal)' | cut -c17-300 | tail -20
finish
