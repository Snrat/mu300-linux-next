# The network and the tools of the sign-in scenarios (openwrt/tests/fusion-portal-emulator.py), sourced by each of them.
# The machine is the released system. Around it, in network namespaces: `inet` (the internet), `pc` (a computer on the USB
# port) and the stations c1, c2, c3 ..., which hang on a bridge behind wlan0. All ports are veth pairs, so wlan0 is a
# cable to the extension; real stations are in wifi.sh.
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
ip=/usr/libexec/ip-full bb=/opt/mu300/bin/busybox
IN4=203.0.113.10 IN6=2001:db8:100::10
G=http://192.168.77.1:8880
OKS=0 BAD=0

x() { local n=$1; shift; $ip netns exec $n "$@"; }
ck() { # ck WHAT EXPECTED(grep -E) ACTUAL
	if echo "$3" | grep -qE -- "$2"; then
		echo "PASS $1  [$(echo "$3" | tr '\n' ' ' | cut -c1-110)]"; OKS=$((OKS+1))
	else
		echo "FAIL $1  wanted /$2/ got [$(echo "$3" | tr '\n' ' ' | cut -c1-300)]"; BAD=$((BAD+1))
	fi
}
finish() {
	echo "== RESULT: $OKS passed, $BAD failed"; echo "TEST END"
	mount -t proc proc /proc 2>/dev/null; sync; poweroff -f; sleep 5
}

# ---- the network
cat > /tmp/lease.sh <<'X'
#!/bin/sh
case $1 in bound|renew)
	/usr/libexec/ip-full addr replace $ip/24 dev $interface; /usr/libexec/ip-full route replace default via $router
	echo "nameserver ${dns%% *}" > /etc/netns/$NS/resolv.conf; echo "lease $ip router $router dns $dns" ;;
esac
X
chmod 755 /tmp/lease.sh
dhcp() { NS=$1 x $1 $bb udhcpc -f -q -n -i $2 -s /tmp/lease.sh -t 6 -T 2 2>/dev/null; }
client() { # client NAME MAC: a station behind the hotspot port
	$ip netns add $1; mkdir -p /etc/netns/$1; echo nameserver 192.168.77.1 > /etc/netns/$1/resolv.conf
	$ip link add $1v type veth peer name wl0; $ip link set wl0 address $2; $ip link set wl0 netns $1
	$ip link set $1v netns air; x air ip link set $1v master ap up; x $1 ip link set lo up; x $1 ip link set wl0 up
}
internet() {
	$ip netns add inet; $ip link set inet0 netns inet
	x inet ip link set lo up; x inet ip link set inet0 up
	x inet ip addr add 10.9.0.1/24 dev inet0; x inet ip addr add 2001:db8:9::1/64 dev inet0 nodad
	x inet ip addr add $IN4/32 dev lo; x inet ip addr add $IN6/128 dev lo
	x inet ip addr add 8.8.8.8/32 dev lo; x inet ip addr add 2001:db8:8::8/128 dev lo
	x inet ip -6 route add 2001:db8:77::/64 via 2001:db8:9::2
	x inet python3 /t/inet.py >/dev/null 2>&1 & x inet python3 /t/rate.py serve 5201 >/dev/null 2>&1 &
}
computer() {
	$ip netns add pc; mkdir -p /etc/netns/pc; echo nameserver 192.168.77.1 > /etc/netns/pc/resolv.conf
	$ip link set pc0 netns pc; x pc ip link set lo up; x pc ip link set pc0 up
	x pc python3 /t/rate.py serve 5201 >/dev/null 2>&1 &
}
lan_up() {
	local n=0
	until [ -n "$(ubus call network.interface.lan status 2>/dev/null | jsonfilter -e '@["ipv4-address"][0].address')" ] && pidof dnsmasq >/dev/null; do
		n=$((n+1)); [ $n -gt 60 ] && break; sleep 1
	done
	sleep 3; /etc/init.d/firewall reload 2>/dev/null; sleep 2
	nft list flowtables | tr -d '\n\t'; echo
}
air() { $ip netns add air; $ip link set phone0 netns air; x air ip link add ap type bridge; x air ip link set phone0 master ap up; x air ip link set ap up; }
setup() {
	local n
	internet; air; computer
	client c1 4e:00:00:00:00:01; client c2 4e:00:00:00:00:02; client c3 4e:00:00:00:00:03
	lan_up
	for n in pc:pc0 c1:wl0 c2:wl0 c3:wl0; do echo "$n: $(dhcp ${n%:*} ${n#*:})"; done
	n=0; until x c1 ip -6 addr show dev wl0 scope global | grep -q 2001:db8:77; do n=$((n+1)); [ $n -gt 30 ] && break; sleep 1; done
	echo "c1: $(x c1 ip -br addr show dev wl0)"; echo "c1 v6 default: $(x c1 ip -6 route show default)"
}

# ---- the extension
install_portal() { # as an administrator does with a file: checked, simulated, installed and started by mu300-ext
	mu300-ext install --allow-unsigned ${1:-/t/portal.fusion-ext.zip} > /tmp/install.log 2>&1; echo "mu300-ext install: rc=$?"
	tail -n 3 /tmp/install.log
	ubus -t 20 wait_for fusion.portal || { cat /tmp/install.log; logread | tail -20; }
	sleep 1
}
version_of() { python3 -c "import json, sys, zipfile; print(json.load(zipfile.ZipFile(sys.argv[1]).open('extension.json'))['version'])" $1; }
fp() { local m=$1; shift; ubus -t 20 call fusion.portal $m "$@"; }
jf() { jsonfilter -e "$1"; }
conf() { uci -q batch; uci commit fusion_portal; }
apply() { /etc/init.d/fusion-portal reload; }
tables() { nft list tables | grep fusion_portal | sed 's/table //;s/ fusion_portal//' | tr '\n' ' '; }

# ---- what a browser does
web() { x $1 curl -s -m ${T:-6} -o /tmp/body.$1 -w '%{http_code} %{redirect_url} %{time_total}s exit=%{exitcode}' $2 "$3" 2>&1; }
probe() { web $1 -4 http://connectivitycheck.gstatic.com/generate_204; }
probe6() { web $1 -6 http://connectivitycheck.gstatic.com/generate_204; }
# the token of a form: of the guest's at / and, while a guest has to wait and there is none, of the one at /login
tok() {
	local p f
	for p in / /login; do
		f=$(x $1 curl -s -m 9 -b "${CK:-a=b}" ${2:-$G}$p | sed -n 's/.*name="form" value="\([0-9a-f]*\)".*/\1/p' | head -1)
		[ -z "$f" ] || { echo $f; return; }
	done
}
post() { # post NAME PATH DATA...: the status of a form sent as a browser does
	local n=$1 p=$2 f; shift 2; f=$(tok $n)
	x $n curl -s -m 20 -D /tmp/h.$n -o /tmp/p.$n -w '%{http_code}' -H "Origin: $G" --data-urlencode "form=$f" "$@" $G/$p
}
signin() { post $1 login --data-urlencode "user=$2" --data-urlencode "password=${3:-secret one}" $4 $5; }
guest() { post $1 guest; }
logout() { post $1 logout; }
NBSP=$(printf '\302\240')       # what a guest gets is not broken in the middle
text() { tr '\n' ' ' < /tmp/p.$1 | sed "s/<style>.*<\/style>//;s/<[^>]*>/ /g;s/$NBSP/ /g" | tr -s ' '; }
see() { x $1 curl -s -m 9 $G/$2 > /tmp/p.$1; text $1; }       # see NAME [PATH]
# went_on BEFORE AFTER: the seconds left of a session that was away for five of them
went_on() { [ "$2" -le $(($1-5)) ] && [ "$2" -gt $(($1-120)) ] && echo "yes $1 $2" || echo "no $1 $2"; }
queues() { python3 /t/queues.py ${1:-wlan0} | tr '\n' ' ' | sed 's/ $//'; }
address() { x $1 ip -4 -o addr show dev wl0 | sed 's/.*inet \([0-9.]*\).*/\1/'; }

# ---- traffic
mbit() { x $1 python3 /t/rate.py $2 ${4:-$IN4} 5201 ${3:-6}; }       # mbit NAME down|up [SECONDS] [ADDRESS]
rx() { x $1 cat /sys/class/net/wl0/statistics/rx_bytes; }
load() { x $1 curl -s -m ${2:-90} -o /dev/null http://$IN4/big?n=900000000000 & }
unload() { $bb pkill -x curl; }

# stands for hostapd on the bus: takes down what it is asked to do
fake_hostapd() {
	/etc/init.d/wpad stop; sleep 1; : > /tmp/hostapd.calls
	cat > /tmp/fake.uc <<'U'
import * as uloop from 'uloop'; import { connect } from 'ubus'; import * as fs from 'fs';
uloop.init();
let bus = connect(), args = { addr: '', reason: 0, deauth: true, ban_time: 0 };
bus.publish('hostapd.wlan0', { del_client: { args, call: r => { let f = fs.open('/tmp/hostapd.calls', 'a'); f.write(sprintf('%J\n', r.args)); f.close(); return { ok: true }; } } });
uloop.run();
U
	ucode /tmp/fake.uc & ubus -t 10 wait_for hostapd.wlan0
}
