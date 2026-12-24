# sessions of weeks and months, saving, a guest's pause, wake-ups while nothing happens, memory over many sign-ins
. /t/lib.sh
echo "== time, kernel $(uname -r)"; setup; fake_hostapd; install_portal
# the only changes to the daemon: its clock can be moved, and the timer says how long it waits
D=/usr/libexec/fusion-portald
sed -i 's/^function now() .*/function now() { return clock(true)[0] + int(fs.readfile("\/tmp\/shift") || 0); }/
s/^	if (next != null) timer = .*/&\n	info(`timer: next in ${next == null ? "-" : next - now()} s, waits ${timer?.remaining()} ms`);/' $D
ck "both changes are in" "^2$" "$(grep -c 'tmp/shift\|timer: next' $D)"
conf <<U
add_list fusion_portal.main.exempt_port='usb0'
set fusion_portal.main.enabled='1'
set fusion_portal.main.guest_down='0'
set fusion_portal.main.guest_up='0'
U
/etc/init.d/fusion-portal restart; ubus -t 20 wait_for fusion.portal; sleep 1
shift_clock() { echo $1 > /tmp/shift; }; clock_back() { rm -f /tmp/shift; }
wait_said() { logread | grep 'timer: next' | tail -1 | sed 's/.*timer: //'; }
account() { fp account_set "{\"name\":\"$1\",\"password\":\"secret one\",$2}" >/dev/null; }

echo "== 1 long sessions"
for d in 25 30 50 365; do
	clock_back; account d$d "\"time\":$((d*1440))"; signin c2 d$d >/dev/null
	ck "$d days: the timer is armed, for a day at most" "waits [1-9][0-9]{3,7} ms" "$(wait_said)"
	fp save >/dev/null; shift_clock $((d*86400+30)); nft delete element bridge fusion_portal by_mac '{ 4e:00:00:00:00:02 }'
	ck "$d days later: the page shows the form and why" "time is used up.*User name" "$(see c2)"
	ck "not counted any more" "^0$" "$(fp status | jf '@.online.total')"
	ck "not captive=false" "true" "$(x c2 curl -s $G/api | jf '@.captive')"
done
clock_back
echo "== 2 the timer alone, nobody looks"
account short '"time":1'; signin c2 short >/dev/null; sleep 63
ck "ended by itself" "end time" "$(logread | grep 'fusion-portal' | grep -v timer | tail -1)"

echo "== 3 saving"
account carl '"data":900'; signin c2 carl >/dev/null
ck "data account: a look every 10 minutes" "next in (59[0-9]|600)" "$(wait_said)"
shift_clock 650; signin c1 d30 >/dev/null; logout c1 >/dev/null; clock_back; logout c2 >/dev/null; signin c2 d30 >/dev/null
ck "30 days alone: every 10 minutes too, a power cut gives back no more" "next in (59[0-9]|600)" "$(wait_said)"; logout c2 >/dev/null
guests() { conf <<U
set fusion_portal.main.guest_time='$1'
set fusion_portal.main.guest_again='$2'
U
apply; }
guests 0 0; guest c1 >/dev/null
ck "a guest without limits: no timer" "next in - s" "$(wait_said)"

echo "== 4 a guest's pause"
guests 10 30; logout c1 >/dev/null; guest c1 >/dev/null; shift_clock 400
ck "6 min 40 s later" "Time left 4 min" "$(see c1)"; logout c1 >/dev/null
ck "out and in again" 303 "$(guest c1)"
ck "does not start a new period" "Time left 4 min" "$(see c1)"; shift_clock 640
ck "over" "time is used up" "$(see c1)"
ck "now the pause" "continue in 30 min" "$(guest c1; text c1)"; shift_clock 2500
ck "after it" 303 "$(guest c1)"; logout c1 >/dev/null; clock_back
guests 0 0; /etc/init.d/fusion-portal restart; sleep 1; ubus -t 20 wait_for fusion.portal; guest c1 >/dev/null; signin c2 d30 >/dev/null

echo "== 5 nothing to do: wake-ups in 60 s with two devices online and a running download"
pid=$(pgrep -f fusion-portald | head -1) mon=$(pgrep -f 'nft monitor' | head -1)
wakes() { sed -n 's/^voluntary_ctxt_switches:\s*//p' /proc/$1/status; }
load c1 70; sleep 3; a=$(wakes $pid); b=$(wakes $mon); sleep 60
ck "daemon and its listener sleep" "^[0-2] [0-2]$" "$(( $(wakes $pid)-a )) $(( $(wakes $mon)-b ))"; unload

echo "== 6 many sign-ins"
mem() { echo $(sed -n 's/^VmRSS:\s*\([0-9]*\).*/\1/p' /proc/$pid/status) $(ls /proc/$pid/fd | wc -l); }
cycle() {
	local i=0 f a='"ip":"192.168.77.145"'
	while [ $i -lt $1 ]; do
		f=$(fp client "{$a}" | jf '@.form')
		fp guest "{$a,\"form\":\"$f\"}" >/dev/null; fp logout "{$a,\"form\":\"$f\"}" >/dev/null; i=$((i+1))
	done
}
x c3 $bb ping -c 1 192.168.77.1 >/dev/null; cycle 30; m1=$(mem); cycle 120; m2=$(mem); cycle 120; m3=$(mem)
echo "kB and files after 30, 150, 270 sign-ins: $m1 / $m2 / $m3"
ck "memory and files stay level" "yes" "$(echo $m2 $m3 | awk '{print ($3-$1 < 300 && $2 == $4) ? "yes" : "no"}')"
ck "log ring" "^500$|^[1-4][0-9][0-9]$" "$(fp log | jf '@.entries[*].time' | wc -l)"
used() { grep -E 'VmRSS|RssAnon' /proc/$1/status | tr -s '\n\t ' ' '; }
echo "memory: daemon $(used $pid), listener $(used $(pgrep -f 'nft monitor' | head -1)), page server $(used $(pgrep -f 'uhttpd.*8880' | head -1))"
logread | grep -iE 'portald|fusion-portal.*(nft|conntrack|cannot|internal)' | cut -c17-300 | tail -20
finish
