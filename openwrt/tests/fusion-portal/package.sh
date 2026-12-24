# the package on the system: refused without a signature, installed switched off, LuCI's permissions, a later build over it,
# removed, installed again
. /t/lib.sh
echo "== package, kernel $(uname -r)"; setup
echo "== 1 installation"
ck "a package without a signature is refused" "[1-9]" "$(mu300-ext install /t/portal.fusion-ext.zip >/dev/null 2>&1; echo $?)"
ck "the check changes nothing" "^0 none" "$(mu300-ext check --allow-unsigned /t/portal.fusion-ext.zip >/dev/null 2>&1; echo $?) $(ls /usr/libexec/fusion-portald 2>/dev/null || echo none)"
install_portal
ck "listed, one package, no group" "^fusion-portal.$(version_of /t/portal.fusion-ext.zip).Fusion Portal" "$(mu300-ext list)"; mu300-ext list
ck "started at boot before the network, stopped after hostapd and before umount" "K88fusion-portal S18fusion-portal" "$(ls /etc/rc.d | grep fusion-portal | tr '\n' ' ')"
ck "installed switched off: the hotspot is open" "off 204" "$(fp status | jf '@.gate') $(probe c3 | cut -c1-3)"
ck "nobody else's settings were touched" "^$" "$(uci changes; for f in dhcp firewall uhttpd wireless; do [ /etc/config/$f -nt /tmp/lease.sh ] && echo $f; done)"

echo "== 2 LuCI's permissions over HTTP, as the browser asks"
rpc() { x pc curl -s -m 9 http://192.168.77.1/ubus -d "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"call\",\"params\":[\"$1\",\"$2\",\"$3\",$4]}"; }
S=$(rpc 00000000000000000000000000000000 session login '{"username":"root","password":"root"}' | jf '@.result[1].ubus_rpc_session'); ck "root signs in to LuCI" "^[0-9a-f]{32}$" "$S"
for m in status sessions accounts ports log; do ck "may read $m" '"result":\[0,\{"ok":true' "$(rpc $S fusion.portal $m '{}' | tr -d ' ')"; done
ck "may make an account" '"result":\[0,\{"ok":true' "$(rpc $S fusion.portal account_set '{"name":"anna","password":"secret one"}' | tr -d ' ')"
ck "may make several" '"name":"g-01".*"name":"g-02"' "$(rpc $S fusion.portal accounts_create '{"count":2,"prefix":"g-"}' | tr -d ' ')"
ck "an unknown field is refused" '"result":\[2\]' "$(rpc $S fusion.portal account_set '{"name":"anna","colour":1}' | tr -d ' ')"
for m in client save reload; do ck "has no business with $m" '-32002|"result":\[6\]' "$(rpc $S fusion.portal $m '{}' | tr -d ' ')"; done
ck "nobody without a session" '-32002|"result":\[6\]' "$(rpc 00000000000000000000000000000000 fusion.portal status '{}' | tr -d ' ')"
C=$(x pc curl -s -m 20 -o /dev/null -D - -d 'luci_username=root&luci_password=root' http://192.168.77.1/cgi-bin/luci/ | tr -d '\r' | sed -n 's/^[Ss]et-[Cc]ookie: \(sysauth[^;]*\);.*/\1/p')
menu() { x pc curl -s -m 20 -b "$C" http://192.168.77.1/cgi-bin/luci/admin/menu | tr -d ' \n\t' > /tmp/menu; echo "$(wc -c < /tmp/menu) $(grep -o '"fusion-portal":{[^}]*' /tmp/menu)"; }
ck "the menu entry" '^[0-9]{4,} "fusion-portal":\{.*"satisfied":true' "$(menu)"
served() { x pc curl -s -o /dev/null -w '%{http_code} ' http://192.168.77.1/luci-static/resources/$1.js; }
ck "the view and its modules are served" "^200 200" "$(served view/fusion-portal/main)$(served fusion-portal/i18n)"

echo "== 3 switched on, a later build over it"
conf <<U
add_list fusion_portal.main.exempt_port='usb0'
set fusion_portal.main.enabled='1'
set fusion_portal.main.title='My hotspot'
U
apply; sleep 1
ck "anna c1" 303 "$(signin c1 anna)"
three() { echo "$(probe c1) $(probe c2) $(probe c3)"; }
ck "guest c2" 303 "$(guest c2)"
left() { fp sessions | jf '@.sessions[@.kind="guest"].left'; }
arrived() { x inet cat /sys/class/net/inet0/statistics/rx_bytes; }
# what a guest has after an installation, with settings that nobody has touched
if [ "$(uci get fusion_portal.main.guest_down)" = 0 ]; then
	echo "SKIP a build of before 1.0.0-4, which gave a guest two hours and no speed limit"
else
	ck "a week for the guest" "^604[678][0-9]{2}$" "$(left)"
	ck "and 20 Mbit/s each way, counted" 'limit_up": *20000.*limit_down": *20000.*lane": *"limited"' "$(fp sessions | jf '@.sessions[@.kind="guest"]')"
	ck "its page says so" "You are online.*Guest.*Time left 7 d.*20 Mbps" "$(see c2)"
	ck "the choice too, and that an account has no limit" "User name and password.*no speed limit.*Continue as a guest.*No password.*20 Mbps up and down.*7 d" "$(see c3)"
	if [ -e /usr/share/ucode/fusion-portal/shaper.uc ]; then ck "its download, through its queue" "^(1[6-9]|20)\..*/ 1 2500000 fq_codel [0-9]{4,}" "$(mbit c2 down 6) / $(queues)"
	else ck "its download" "^(1[4-9]|2[0-3])\." "$(mbit c2 down 6)"; fi      # before 1.0.0-5 the rules alone
	x c2 python3 /t/rate.py up $IN4 5201 9 >/dev/null & U=$!; sleep 3; a=$(arrived); sleep 4; a=$(($(arrived)-a)); wait $U
	ck "its upload, as it arrives, in Mbit/s" "^(1[4-9]|2[0-3])$" "$((a/500000))"
	load c2; ck "the account beside it is not slowed down" "^[0-9]{3}" "$(mbit c1 down 3)"; unload
	l=$(left); x c2 ip link set wl0 down; sleep 5; x c2 ip link set wl0 up; dhcp c2 wl0 >/dev/null
	ck "it leaves and comes back: online without signing in, and its time went on" "^204 yes" "$(probe c2 | cut -c1-3) $(went_on $l $(left))"
fi
if [ -e /t/update.fusion-ext.zip ]; then
	x c3 python3 /t/leak.py /tmp/st > /tmp/lk 2>&1 & p=$(pgrep -f fusion-portald | head -1)
	install_portal /t/update.fusion-ext.zip; : > /tmp/st; sleep 1
	ck "listed" "$(version_of /t/update.fusion-ext.zip)" "$(mu300-ext list)"
	ck "the new daemon runs" "yes" "$([ "$p" != "$(pgrep -f fusion-portald | head -1)" ] && echo yes)"
	ck "everybody as before" "204.*204.*302" "$(three)"
	ck "nothing got through meanwhile" "^0 answers, sent [0-9]{2}" "$(cat /tmp/lk)"
	ck "settings and accounts are the user's" "My hotspot 3 1 600" "$(uci get fusion_portal.main.title) $(grep -c 'config account' /etc/config/fusion_portal) $(uci get fusion_portal.main.enabled) $($bb stat -c %a /etc/config/fusion_portal)"
	ck "no file of the package manager is left beside them" "^$" "$(find /etc /usr/share/fusion-portal -name '*.apk-new')"
fi

echo "== 4 removed"
load c3; sleep 1; mu300-ext remove fusion-portal; echo "remove: rc=$?"; unload; sleep 1
ck "open, no table" "^204 none" "$(probe c3 | cut -c1-3) $(nft list tables | grep fusion_portal || echo none)"
ck "no process, no bus object, no start link" "^0 0 0" "$(ps w | grep -cE '[f]usion-portal|[n]ft monitor') $(ubus list | grep -c fusion.portal) $(ls /etc/rc.d | grep -c fusion-portal)"
ck "left: settings, switched off, only for root" "^/etc/config/fusion_portal $" "$(find / -xdev \( -name '*fusion-portal*' -o -name '*fusion_portal*' \) ! -path '/t/*' ! -path '/proc/*' ! -path '/tmp/*' 2>/dev/null | tr '\n' ' ')"
ck "with the accounts" "0 3 600" "$(uci get fusion_portal.main.enabled) $(grep -c 'config account' /etc/config/fusion_portal) $($bb stat -c %a /etc/config/fusion_portal)"
ck "signed in or not, everybody is online" "204.*204.*204" "$(three)"
ck "LuCI's menu has no entry" "^[0-9]{4,} $" "$(menu)"

echo "== 5 installed again"
install_portal
ck "switched off, open" "off 204" "$(fp status | jf '@.gate') $(probe c3 | cut -c1-3)"
ck "the accounts are there" "3" "$(fp status | jf '@.accounts')"
uci set fusion_portal.main.enabled=1; uci commit fusion_portal; apply; sleep 1
ck "switched on: nobody of before is signed in" "302.*302.*302" "$(three)"
ck "the old password still works" 303 "$(signin c1 anna)"
ck "online" "^204" "$(probe c1)"
logread | grep -iE 'portald|fusion-portal.*(nft|conntrack|cannot|internal)' | cut -c17-300 | tail
finish
