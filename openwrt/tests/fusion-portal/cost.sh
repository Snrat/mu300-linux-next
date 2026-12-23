# what the sign-in costs per forwarded packet: off, fast lane, fast lane while another device has a limit, limits
. /t/lib.sh
echo "== cost, kernel $(uname -r): instructions per packet, down and up, IPv4 and IPv6, three runs each"; setup; install_portal
x inet python3 /t/pps.py serve $IN4 6100 & x inet python3 /t/pps.py serve $IN6 6101 &
fp account_set '{"name":"fast","password":"secret one"}' >/dev/null
fp account_set '{"name":"wide","password":"secret one","down":9000000,"up":9000000}' >/dev/null
fp account_set '{"name":"both","password":"secret one","down":9000000,"up":9000000,"data":9000000}' >/dev/null
uci add_list fusion_portal.main.exempt_port=usb0; uci commit fusion_portal
three() { local i; for i in 1 2 3; do x c1 python3 /t/pps.py ask $1 $2 $3 20000; done; }
measure() { echo "$1: down4 $(three $IN4 6100 down) up4 $(three $IN4 6100 up) down6 $(three $IN6 6101 down) up6 $(three $IN6 6101 up)"; }
switch() { uci set fusion_portal.main.enabled=$1; uci commit fusion_portal; apply; sleep 2; }
measure warm-up >/dev/null
for i in 1 2; do
	switch 0; measure "off"
	switch 1; signin c1 fast >/dev/null; measure "fast lane"
	signin c2 wide >/dev/null; measure "fast lane, another device has a limit"; logout c1 >/dev/null; logout c2 >/dev/null
	signin c1 wide >/dev/null; measure "speed limit"; logout c1 >/dev/null
	signin c1 both >/dev/null; measure "speed and data limit"; logout c1 >/dev/null
done
finish
