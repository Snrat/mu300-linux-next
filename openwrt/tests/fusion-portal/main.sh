# installed and switched off, switched on, not signed in, guest and account, IPv4 and IPv6, the fast lane and its cut,
# limits, time, the record
. /t/lib.sh
echo "== main, kernel $(uname -r)"; setup; fake_hostapd
echo "== 1 installed, switched off"
install_portal
ck "no table" "^none$" "$(nft list tables | grep fusion_portal || echo none)"
ck "no page server" "^000" "$(web c3 -4 $G/)"
ck "c3 online" "^204" "$(probe c3)"
fp status | tr -d '\n\t'; echo; fp ports '{"ip":"192.168.77.143"}' | tr -d '\n\t'; echo
ck "status says off" "false off" "$(fp status | jf '@.enabled') $(fp status | jf '@.gate')"
ck "account anna made while off" '"ok": true' "$(fp account_set '{"name":"anna","password":"secret one"}')"
ck "the settings stay root's" "^600" "$($bb stat -c %a /etc/config/fusion_portal)"
ck "manager" '"ok": true' "$(fp account_set '{"name":"chef","password":"secret one","manage":true}')"
ck "limited account" '"ok": true' "$(fp account_set '{"name":"dora","password":"secret one","down":40000}')"
ck "data account" '"ok": true' "$(fp account_set '{"name":"carl","password":"secret one","data":10}')"
ck "one device" '"ok": true' "$(fp account_set '{"name":"solo","password":"secret one","devices":1}')"
ck "bad name" '"name"' "$(fp account_set '{"name":" x","password":"abc"}')"
ck "bad limit" 'down' "$(fp account_set '{"name":"anna","down":5}')"
ck "bad date" 'valid_until' "$(fp account_set '{"name":"anna","valid_until":"2026-02-30"}')"

echo "== 2 switched on, during a download of c3"
load c3; sleep 2; r0=$(rx c3); sleep 1; r1=$(rx c3)
conf <<U
add_list fusion_portal.main.exempt_port='usb0'
set fusion_portal.main.enabled='1'
set fusion_portal.main.guest_time='0'
set fusion_portal.main.guest_down='0'
set fusion_portal.main.guest_up='0'
U
apply; sleep 2
ck "tables" "bridge.*inet" "$(tables)"
r2=$(rx c3); sleep 2; r3=$(rx c3)
ck "it stops when the gate comes" "yes" "$([ $((r1-r0)) -gt 1000000 ] && [ $((r3-r2)) -lt 50000 ] && echo yes: $((r1-r0)) before, $((r3-r2)) after || echo no $((r1-r0)) $((r3-r2)))"
unload; fp status | tr -d '\n\t'; echo

echo "== 3 not signed in"
ck "names from the router" "$IN4" "$(x c3 $bb nslookup example.com 192.168.77.1 2>&1)"
ck "names from 8.8.8.8" "$IN4" "$(x c3 $bb nslookup example.com 8.8.8.8 2>&1)"
ck "names from an IPv6 server" "$IN4" "$(x c3 $bb nslookup example.com 2001:db8:8::8 2>&1)"
ck "probe goes to the page" "^302 http://192.168.77.1:8880/" "$(probe c3)"
ck "IPv6 probe to an address a browser can open" "^302 http://\[f[cd]" "$(probe6 c3)"
A6=$(probe6 c3 | sed 's/^302 \(.*\):8880\/ .*/\1/'); L6="http://[$(x c3 ip -6 route show default | sed 's/.*via \([^ ]*\).*/\1/')%25wl0]"; echo "the router: $A6 $L6"
ck "and that page opens" "^200" "$(web c3 -6 "$A6:8880/" | cut -c1-40)"
ck "HTTPS refused at once" "^000 *0\.[0-3]" "$(web c3 -4 https://$IN4/)"
ck "IPv6 too" "^000 *0\.[0-3]" "$(web c3 -6 https://[$IN6]/)"
ck "port 8080 refused" "^000 *0\.[0-3]" "$(web c3 -4 http://$IN4:8080/)"
ck "UDP" "nothing" "$(x c3 python3 /t/udp.py $IN4 hi)"
ck "UDP IPv6" "nothing" "$(x c3 python3 /t/udp.py $IN6 hi)"
ck "ping outside" "100% packet loss" "$(x c3 $bb ping -c 2 -W 1 $IN4 2>&1)"
ck "ping outside, IPv6" "100% packet loss" "$(x c3 $bb ping -6 -c 2 -W 1 $IN6 2>&1)"
ck "ping the router" " 0% packet loss" "$(x c3 $bb ping -c 2 -W 1 192.168.77.1 2>&1)"
ck "LuCI leads to the page" "^302 http://192.168.77.1:8880/" "$(web c3 -4 http://192.168.77.1/)"
ck "LuCI by IPv6 leads to the page" "^302 http://\[f[cd]" "$(web c3 -6 "$A6/")"
ck "LuCI by the link-local address too" "^302" "$(web c3 -6 "$L6/")"
ck "LuCI over HTTPS" "^000" "$(web c3 -4 https://192.168.77.1/)"
knock() { x $1 python3 -c "import socket, sys
for a in sys.argv[1:]:
    h, p = a.rsplit('/', 1)
    try: socket.create_connection((h, int(p)), 2); print('open', a)
    except OSError as e: print('closed')" $2/22 $2/7681 $2/53 $2/443 | sort -u | tr '\n' ' '; }
ck "SSH, terminal, HTTPS and DNS over TCP of the router" "^closed $" "$(knock c3 192.168.77.1)"
ck "the same by IPv6" "^closed $" "$(knock c3 $(echo $A6 | tr -d '[]' | sed 's/http:..//'))"
ck "the computer on USB" "^000" "$(web c3 -4 http://192.168.77.200:5201/)"
ck "USB computer: internet" "^204" "$(probe pc)"
ck "USB computer: LuCI" "^200" "$(web pc -4 http://192.168.77.1/)"
ck "renewing the lease" "^lease" "$(dhcp c3 wl0)"
ck "it has connections to the router, and none in the fast lane" "^[1-9][0-9]* entries, 0 offloaded" "$(ucode /t/ctdump.uc $(address c3))"
ck "the page, in English: an account or a guest" "Sign in to use the internet.*Sign in with an account.*User name and password.*Continue as a guest.*No password.*Manage this device" "$(see c3)"
ck "no promise of speed while an account has a limit" "^0$" "$(grep -c 'no speed limit' /tmp/p.c3)"
ck "the form for accounts at its own address" "Back.*Sign in with an account.*User name *Password *Sign in.*Manage this device" "$(see c3 login)"
ck "with a field for the password, and no other way in" "^1 0$" "$(grep -c 'name="password"' /tmp/p.c3) $(grep -c 'action="/guest"' /tmp/p.c3)"
x c3 curl -s -m 9 -H 'Accept-Language: zh-CN,zh;q=0.9' $G/ > /tmp/p.c3; ck "in Chinese" "登录后即可上网.*账号登录.*用户名和密码.*访客上网" "$(text c3)"
x c3 curl -s -m 9 -H 'Accept-Language: tr-TR' $G/manage > /tmp/p.c3; ck "in Turkish" "Yönetici parolası" "$(text c3)"
ck "what phones may ask (RFC 8908)" 'application/captive.json.*"captive": true' "$(x c3 curl -s -i -m 9 $G/api | tr -d '\r' | tr '\n' ' ')"

echo "== 4 guest and account"
ck "guest c1" 303 "$(guest c1)"
ck "c1 IPv4" "^204" "$(probe c1)"
ck "c1 IPv6" "^204" "$(probe6 c1)"
ck "c1 HTTPS port" "^200" "$(web c1 -4 http://$IN4:443/)"
ck "c1 UDP" "echo hi" "$(x c1 python3 /t/udp.py $IN4 hi)"
ck "guest: no LuCI" "^000 *0\.[0-3]" "$(web c1 -4 http://192.168.77.1/)"
ck "guest: not by IPv6" "^000 *0\.[0-3]" "$(web c1 -6 "$A6/")"
ck "guest: not by the link-local address" "^000 *0\.[0-3]" "$(web c1 -6 "$L6/")"
ck "guest: not by the outer addresses" "^000.*000" "$(web c1 -4 http://10.9.0.2/) $(web c1 -6 'http://[2001:db8:9::2]/')"
ck "guest: no SSH, no terminal, no HTTPS" "^closed open 192.168.77.1/53 $" "$(knock c1 192.168.77.1)"
ck "guest: no USB computer" "^000" "$(web c1 -4 http://192.168.77.200:5201/)"
x c1 ip route add 192.168.77.200/32 via 192.168.77.1
ck "nor through the router" "^000" "$(web c1 -4 http://192.168.77.200:5201/)"; x c1 ip route del 192.168.77.200/32
ck "guest page" "online.*Guest" "$(see c1)"
ck "wrong password" "Wrong user name" "$(signin c2 anna nope; text c2)"
ck "the form again, with the name that was typed and not the password" "^1 0 0$" "$(grep -c 'value="anna"' /tmp/p.c2) $(grep -c nope /tmp/p.c2) $(grep -c 'action="/guest"' /tmp/p.c2)"
ck "unknown name" "Wrong user name" "$(signin c2 nobody nope; text c2)"
ck "account c2" 303 "$(signin c2 anna)"
ck "c2 online" "^204.*204" "$(probe c2) $(probe6 c2)"
ck "account: no LuCI" "^000" "$(web c2 -4 http://192.168.77.1/)"
ck "page names it" "anna.*30 d" "$(see c2)"
fp sessions | tr -d '\n\t'; echo; fp accounts | tr -d '\n\t' | cut -c1-600; echo
ck "both in the fast lane" "2 0" "$(fp status | jf '@.lanes.fast') $(fp status | jf '@.lanes.limited')"
ck "no per-packet table" "^none$" "$(nft list tables | grep netdev || echo none)"
ck "chef c3" 303 "$(signin c3 chef)"
ck "manager: LuCI opens" "^200" "$(web c3 -4 http://192.168.77.1/)"
ck "sign out" 303 "$(logout c3)"
ck "c3 out" "^302" "$(probe c3)"
ck "LuCI closed again" "^302" "$(web c3 -4 http://192.168.77.1/)"
ck "solo c3" 303 "$(signin c3 solo)"; logout c3 >/dev/null

echo "== 5 the end of a session in the fast lane: TCP and UDP, IPv4 and IPv6, both ways"
flood() {
	x inet python3 /t/flood.py serve $IN4 6001 & x inet python3 /t/flood.py serve $IN6 6002 & sleep 1
	x c2 python3 /t/flood.py both $IN4 6001 60 & x c2 python3 /t/flood.py both $IN6 6002 60 &
	x c2 python3 /t/rate.py down $IN4 5201 60 >/dev/null 2>&1 & x c2 python3 /t/rate.py up $IN4 5201 60 >/dev/null 2>&1 &
	x c2 curl -6 -s -m 60 -o /dev/null "http://[$IN6]/big?n=90000000000" & sleep 4
}
datagrams() { x inet cat /proc/net/snmp /proc/net/snmp6 | awk '/^Udp:/{v=$2} /Udp6InDatagrams/{w=$2} END{print v+w}'; }
arrived() { x inet cat /sys/class/net/inet0/statistics/rx_bytes; }
moved() { local a=$(rx c2) i=$(datagrams) u=$(arrived); sleep 2; echo "$(( $(rx c2)-a )) $(( $(datagrams)-i )) $(( $(arrived)-u ))"; }
flood; m=$(moved); ucode /t/ctdump.uc $(address c2)
ck "sign out" 303 "$(logout c2)"; m2=$(moved)
echo "in 2 s, before and after: bytes received by c2, datagrams and bytes that reached the internet: $m / $m2"
ck "all of it stops at once" "yes" "$(echo $m $m2 | awk '{print ($1>10000000 && $2>300 && $3>10000000 && $4<100000 && $5<5 && $6<100000) ? "yes" : "no"}')"
$bb pkill -f 'flood.py|rate.py (down|up)'; unload; sleep 1
ck "one's own sign-out sends nobody away" "^$" "$(cat /tmp/hostapd.calls)"

echo "== 6 the limited lane"
ck "dora c2" 303 "$(signin c2 dora)"
ck "lanes" "1 1" "$(fp status | jf '@.lanes.fast') $(fp status | jf '@.lanes.limited')"
ck "its download has a queue at the pace of 40 Mbit/s" "^1 5000000 fq_codel" "$(queues)"
out() { x inet cat /sys/class/net/inet0/statistics/tx_bytes; }
a=$(out) b=$(rx c2); m=$(mbit c2 down 15); sleep 1; a=$(( $(out)-a )); b=$(( $(rx c2)-b ))
ck "down limited to 40" "^(3[4-9]|4[01])\." "$m"
ck "by the queue, not by the backstop above it" "^1 5000000 fq_codel [0-9]{4,}" "$(queues)"
# what is thrown away here has crossed the mobile network already
# (the start, when the sender looks for the speed, costs most of it)
ck "and it takes next to nothing more than arrives (per mille)" "^(-?[0-9]|1[0-9]) of [0-9]{8}" "$(( (a-b)*1000/a )) of $a"
ck "up not limited" "^[0-9]{3}" "$(mbit c2 up 3)"; echo "c1 beside it: $(mbit c1 down 3)"
fp sessions | jf '@.sessions[@.name="dora"]'
ck "disconnected from LuCI" '"ok": true' "$(fp disconnect '{"mac":"4e:00:00:00:00:02"}')"
ck "c2 at the page" "^302" "$(probe c2)"
ck "page says why" "administrator ended" "$(see c2)"
ck "per-packet table and queues gone with the last one" "^none none$" "$(nft list tables | grep netdev || echo none) $(queues)"
ck "carl c2" 303 "$(signin c2 carl)"
ck "carl c3" 303 "$(signin c3 carl)"
x c2 curl -s -m 20 -o /dev/null -w 'c2 got %{size_download}\n' http://$IN4/big?n=6000000
x c3 curl -s -m 8 -o /dev/null -w '%{size_download}\n' http://$IN4/big?n=9000000 > /tmp/c3got; sleep 1
ck "c3 got what was left of 10 MB" "^[34][0-9]{6}$" "$(cat /tmp/c3got)"
ck "both at the page" "^302.*302" "$(probe c2) $(probe c3)"
ck "the page says why" "allowance is used up" "$(see c3)"
ck "signing in again does not renew it" "allowance of this account" "$(signin c3 carl; text c3)"
fp reset_use '{"name":"carl"}' >/dev/null
ck "until it is reset" 303 "$(signin c3 carl)"; logout c3 >/dev/null

echo "== 7 time"
now() { cut -d. -f1 /proc/uptime; }
fp account_set '{"name":"bob","password":"secret one","time":1}' > /dev/null
ck "bob c2" 303 "$(signin c2 bob)"; t0=$(now)
ck "a minute more" 'left' "$(fp extend '{"mac":"4e:00:00:00:00:02","seconds":60}' | tr -d '\n')"
load c2 150; while [ $(($(now)-t0)) -lt 140 ]; do a=$(rx c2); sleep 1; [ $(($(rx c2)-a)) -lt 100000 ] && break; done
ck "a running download stops after 120 s" "^1(19|20|21|22|23)$" "$(($(now)-t0))"
ck "at the page" "^302" "$(probe c2)"
ck "why" "time is used up" "$(see c2)"; unload

echo "== 8 the measuring script for a device"
signin c1 anna >/dev/null; load c1 100; sleep 1; sh /t/measure-device.sh $(address c1) 1
ck "the setting is as before" "^0$" "$(uci -q get fusion_portal.main.count_use)"
ck "c1 is in the fast lane again" "fast" "$(fp sessions | jf '@.sessions[@.name="anna"].lane')"; unload

echo "== 9 the record"
ck "refusals, ends and administration" "refused password.*login password.*end admin.*end data.*end time" "$(fp log | jf '@.entries[*]' | sed 's/.*"event": "\([a-z]*\)", "reason": "\([a-z_]*\)".*/\1 \2/' | $bb tac | tr '\n' ' ')"
ck "no error of the kernel or of the daemon" "^$" "$(logread | grep -E 'fusion-portal.*(nft|conntrack|cannot|unreadable)|portald.*[Ee]rror')"
finish
