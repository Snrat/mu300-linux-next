# not a test: the system stays up with LuCI on a forwarded port, for fusion-portal-browser.py or a look by hand
. /t/lib.sh
echo "== look, kernel $(uname -r)"; setup; fake_hostapd; install_portal
for m in failover net_failover virtio_net; do $bb insmod /lib/modules/$(uname -r)/$m.ko; done; sleep 1
# the outside world is the computer on the USB cable: its connections come from there
$ip link set eth0 netns pc; x pc ip addr add 10.0.2.15/24 dev eth0; x pc ip link set eth0 up
# a phone: a browser that comes from the station c1, by a proxy there. The way to the proxy is not the hotspot's
$ip link add way0 type veth peer name way1; $ip link set way0 netns pc; $ip link set way1 netns c1
x pc ip addr add 10.99.0.1/24 dev way0; x pc ip link set way0 up; x c1 ip addr add 10.99.0.2/24 dev way1; x c1 ip link set way1 up
x c1 python3 /t/look.py proxy & x pc python3 /t/look.py forward & echo "ready"; python3 /t/look.py scripts
finish
