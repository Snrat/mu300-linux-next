#!/bin/sh
# measure-device.sh ADDRESS-OF-A-SIGNED-IN-DEVICE [ROUNDS] | measure-device.sh off [ROUNDS]
# What the sign-in costs on a real device; run it there as root. First with the feature switched on: a phone or laptop on
# the hotspot is signed in without limits and downloads something long; the script moves it between the fast and the
# limited lane (setting count_use) and puts the setting back at the end. Then switch the feature off on the page, start the
# same download and run it with `off`. Compare cycles per packet, not Mbit/s: the radio varies more than the rules do.
# The order fast, limited, fast, limited shows a change of the radio as a trend instead of a difference.
ip=${1:?address of the signed-in device, or off} rounds=${2:-4}
P=/sys/class/net/${PORT:-wlan0}/statistics
mac=-
if [ "$ip" != off ]; then
	mac=$(ubus call fusion.portal sessions | jsonfilter -e "@.sessions[@.ip='$ip'].mac")
	[ -n "$mac" ] || { echo "no session for $ip"; exit 1; }
fi
old=0; [ "$(uci -q get fusion_portal.main.count_use)" != 1 ] || old=1
lane() { uci set fusion_portal.main.count_use=$1; uci commit fusion_portal; ubus -t 10 call fusion.portal reload >/dev/null; sleep 3; }
[ "$ip" = off ] || trap 'lane $old; exit' INT TERM HUP

busy() { awk '/^cpu /{print $2+$3+$4+$7+$8, $2+$3+$4+$5+$6+$7+$8}' /proc/stat; }       # ticks at work, ticks in all
kilohertz() { # the mean of the processors
	local sum=0 n=0 f c
	for c in /sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_cur_freq; do
		[ -r $c ] && read -r f < $c && sum=$((sum+f)) n=$((n+1))
	done
	[ $n = 0 ] && echo 0 || echo $((sum/n))
}
packets() { echo $(($(cat $P/tx_packets)+$(cat $P/rx_packets))); }
run() { # 20 seconds
	local b0=$(cat $P/tx_bytes) p0=$(packets) s0="$(busy)" i=0 f=0
	while [ $i -lt 10 ]; do sleep 2; f=$((f+$(kilohertz))); i=$((i+1)); done
	echo "$1 $b0 $(cat $P/tx_bytes) $p0 $(packets) $s0 $(busy) $((f/10)) $(grep -c ^processor /proc/cpuinfo)" | awk '{
		packets = $5 - $4; load = ($8 - $6) / ($9 - $7)
		printf "%-8s %7.1f Mbit/s  %6d packets/s  busy %4.1f %%  %7d kHz  %d cycles per packet\n", $1, ($3 - $2) * 8 / 20e6,
			packets / 20, load * 100, $10, packets ? load * $11 * $10 * 1000 * 20 / packets : 0 }'
}
echo "kernel $(cat /proc/sys/kernel/osrelease), device $mac, flow offloading $(uci -q get firewall.@defaults[0].flow_offloading)"
echo "start a long download on it now"; sleep 8
r=0
while [ $r -lt $rounds ]; do
	if [ "$ip" = off ]; then run off; else lane 0; run fast; lane 1; run limited; fi
	r=$((r+1))
done
[ "$ip" = off ] || lane $old
