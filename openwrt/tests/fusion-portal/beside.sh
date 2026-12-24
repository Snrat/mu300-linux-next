# together with a published extension that takes over names and TCP for the whole LAN (the Nikki package, with a profile
# that sends everything out directly): who is not signed in gets nothing from it, who is goes through it
. /t/lib.sh
echo "== beside another extension, kernel $(uname -r)"; setup; fake_hostapd
mu300-ext install /t/other.fusion-ext.zip > /tmp/other.log 2>&1; echo "the other extension: rc=$?"; tail -2 /tmp/other.log
install_portal
ck "both are installed" "fusion-portal.*nikki" "$(mu300-ext list | sort | tr '\n' ' ')"; mu300-ext list
cat > /etc/nikki/profiles/direct.yaml <<U
proxies: []
proxy-groups: []
rules:
  - MATCH,DIRECT
dns:
  default-nameserver: [ 10.9.0.1 ]
  nameserver: [ 10.9.0.1 ]
U
other_on() { uci set nikki.config.profile=file:direct.yaml; uci set nikki.config.enabled=1; uci set nikki.proxy.tcp_mode=$1; uci set nikki.proxy.udp_mode=${2:-$1}; uci commit nikki; /etc/init.d/nikki restart; }
fp account_set '{"name":"anna","password":"secret one"}' >/dev/null
conf <<U
add_list fusion_portal.main.exempt_port='usb0'
set fusion_portal.main.enabled='1'
set fusion_portal.main.guest_down='0'
set fusion_portal.main.guest_up='0'
U
apply; sleep 1
total() { curl -s -m 5 -H "Authorization: Bearer $(uci -q get nikki.mixin.api_secret)" http://127.0.0.1:9090/connections | jf '@.downloadTotal'; }
ask_it() { x $1 curl -s -m 5 -o /dev/null -w '%{http_code}' -x http://192.168.77.1:7890 http://example.com/; }     # as its HTTP port is used
stopped() { local a=$(rx $1); sleep 1; a=$(($(rx $1)-a)); [ $a -lt 50000 ] && echo yes || echo no $a; }
for mode in "redirect tun" tproxy; do
	echo "== it takes over: $mode"
	other_on $mode; n=0; until nft list tables | grep -q nikki && $bb nslookup example.com 127.0.0.1:1053 2>/dev/null | grep -q 198.18; do n=$((n+1)); [ $n -gt 90 ] && break; sleep 1; done; sleep 3
	echo "running after $n s: $(pidof mihomo) $(nft list tables | tr '\n' ' ')"; [ $n -gt 90 ] && tail -20 /var/log/nikki/*.log
	ck "not signed in: names from it" "198.18" "$(x c3 $bb nslookup example.com 192.168.77.1 2>&1)"
	ck "not signed in: the page" "^302 http://192.168.77.1:8880/" "$(web c3 -4 http://example.com/)"
	ck "HTTPS refused" "^000" "$(web c3 -4 https://example.com/)"
	ck "its HTTP port answers the USB computer" "^[24]0" "$(ask_it pc)"
	ck "its own ports are closed for strangers" "^000.*000" "$(ask_it c3) $(web c3 -4 http://192.168.77.1:9090/ | cut -c1-20)"
	a=$(total)
	ck "account c1" 303 "$(signin c1 anna)"
	ck "guest c2" 303 "$(guest c2)"
	x c1 curl -s -m 30 -o /dev/null -w 'c1 got %{size_download}\n' http://example.com/big?n=20000000
	ck "signed in: through it" "yes" "$(b=$(total); [ $((b-a)) -gt 19000000 ] && echo yes $((b-a)) || echo no $a $b)"
	ck "UDP too" "echo hi" "$(x c1 python3 /t/udp.py $IN4 hi)"
	ck "guest: LuCI and its ports closed" "^000.*000.*000" "$(web c2 -4 http://192.168.77.1/ | cut -c1-20) $(web c2 -4 http://192.168.77.1:9090/ | cut -c1-20) $(ask_it c2)"
	x c1 curl -s -m 60 -o /dev/null http://example.com/big?n=900000000000 & sleep 3; logout c1 >/dev/null
	ck "signed out: a running download through it stops" "yes" "$(stopped c1)"
	ck "at the page" "^302" "$(web c1 -4 http://example.com/)"; unload
	/etc/init.d/firewall restart 2>/dev/null; sleep 3
	ck "firewall restarted: guest online, c3 not" "^204.*302" "$(probe c2) $(probe c3)"; logout c2 >/dev/null
done
echo "== a sign-in stays while it is stopped and started"
ck "guest c2" 303 "$(guest c2)"; /etc/init.d/nikki stop; sleep 3
ck "without it" "^204.*302" "$(probe c2) $(probe c3)"
echo "== each is removed without the other"
mu300-ext remove nikki > /tmp/other.log 2>&1; echo "remove: rc=$?"; sleep 2
ck "the other one is gone, the gate is not" "^fusion-portal 204.*302" "$(mu300-ext list | cut -f1) $(probe c2) $(probe c3)"
mu300-ext install /t/other.fusion-ext.zip > /tmp/other.log 2>&1; echo "installed again: rc=$?"; mu300-ext remove fusion-portal; sleep 1
ck "the extension is gone, the other one is not" "^nikki 204.*204" "$(mu300-ext list | cut -f1) $(probe c2) $(probe c3)"
finish
