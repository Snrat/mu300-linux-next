"""Real netifd/kernel route selection, using isolated dummy bearers and AT stubs.

The configuration is the U30 Pro's shipped network after 90-mu300's first boot (real uci): mobile data's wan at the
images' metric 100 (decided 2026-12-17: the Wi-Fi uplinks win), the relay's wwan at its shipped 40. A configuration an
update keeps gets the same metric when it has none, and keeps one the user set; a wan that is not mu300cell gets
none. The carrier's resolvers keep host routes through the bearer for the device's own queries, so the Wi-Fi that wins
does not carry them: the IPv4 ones on the link, the IPv6 ones by the router of the carrier's RA, also while a Wi-Fi
uplink has the IPv6 default - in a table of their own that only the device's own traffic looks in, after the main
table's more specific routes: forwarded LAN traffic to those addresses, and the device's own to one inside the joined
network's subnet, go through the Wi-Fi. They go with the RA's router and at teardown, the rules with them."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import uuid

TOP = Path(__file__).resolve().parents[1]
PROTO = TOP/'openwrt/overlay/lib/netifd/proto'
DEFAULTS = TOP/'openwrt/overlay/etc/uci-defaults/90-mu300'
PRO_NETWORK = TOP/'platforms/ums9632/devices/u30pro/overlay/etc/config/network'
# An OpenWrt rootfs image that runs natively on this host (MU300_ROUTE_TEST_PLATFORM names its platform, arm64 by default):
# under qemu-user emulation netifd blocks for good in a recvmsg on its rtnetlink socket after the bearer's first update,
# while the same steps pass in seconds on docker.io/openwrt/rootfs:x86-64-25.12.6 with MU300_ROUTE_TEST_PLATFORM=linux/amd64.
IMAGE = os.environ.get('MU300_ROUTE_TEST_IMAGE')


class ProtocolScripts(unittest.TestCase):
    """netifd runs both directly: the protocol, and the monitor that proto_run_command starts (a monitor that cannot be
    executed ends at once, and netifd redials without end). MU300's rootfs copies the overlay with the checkout's modes,
    so they are the git index's (a Windows checkout keeps none on disk) or, in an exported tree, the files'."""
    def test_both_are_executable(self):
        for script in (PROTO/'mu300cell.sh', PROTO/'mu300cell-v6.sh'):
            with self.subTest(script.name):
                index = subprocess.run(['git', '-C', str(TOP), 'ls-files', '-s', '--', script.relative_to(TOP).as_posix()],
                                       capture_output=True, text=True).stdout.split() if shutil.which('git') else []
                if index:
                    self.assertEqual(index[0], '100755')
                elif os.name == 'posix':
                    self.assertTrue(script.stat().st_mode & 0o111, oct(script.stat().st_mode))
                else:
                    self.skipTest('no git index and no file modes here')


@unittest.skipUnless(IMAGE and shutil.which('docker'), 'explicit OpenWrt test image required')
class RouteMetrics(unittest.TestCase):
    def test_real_setup_reload_bearer_report_and_uplink_failover(self):
        with tempfile.TemporaryDirectory(prefix='cell-route-metric-') as d:
            root=Path(d)
            def write(name, text):
                p=root/name; p.write_text(text); p.chmod(0o755)
            write('mu300cell.sh', (PROTO/'mu300cell.sh').read_text())
            write('mobile-data', '''#!/bin/sh
echo "$*" >> /tmp/mobile-calls
[ "$1" = up ] || exit 0
printf '%s\\n' IP=192.0.2.2 IFACE=sipa_test PREFIX=24 DNS1=10.0.0.9 DNS2=198.51.100.53 PDP_TYPE=IP
''')
            write('sim-env', '''mu300_sim_env() {
MU300_SIM_SLOT=0; MU300_SIM_DEVICE=sipa_test; MU300_SIM_URC=/tmp/test.urc
}
''')
            write('monitor.sh', '''#!/bin/sh
case "${1:-}-${2:-}" in *-dump|dump-*) exit 0;; esac
exec sleep 300
''')
            monitor=(PROTO/'mu300cell-v6.sh').read_text()
            functions=monitor[monitor.index('current_v6() {'):monitor.index('\nread_bearer() {')]
            write('report.sh', '''#!/bin/sh
. /lib/functions.sh
. /lib/netifd/netifd-proto.sh
config=wan; ifname=sipa_test; ip4=192.0.2.3; prefix4=24; peerdns=1; dns1=10.0.0.9; dns2=; dns6_extra=
'''+functions+'\nreport\n')
            # and with the carrier's IPv6 resolvers (a CGCONTRDP one, and the extra ones it lists, the same one again)
            write('report6.sh', '''#!/bin/sh
. /lib/functions.sh
. /lib/netifd/netifd-proto.sh
config=wan; ifname=sipa_test; ip4=192.0.2.3; prefix4=24; peerdns=1; dns1=10.0.0.9; dns2=2001:db8:53::1
dns6_extra='2001:db8:53::2 2001:db8:53::1'
'''+functions+'\nreport\n')
            # and once the bearer's RA route has gone: what ip-full's current_v6_route then finds (the image's busybox ip
            # ignores the proto filter and would find netifd's own default)
            write('report6-lost.sh', (root/'report6.sh').read_text().replace('\nreport\n', '\ncurrent_v6_route() { :; }\nreport\n'))
            # the monitor's own refresh after the kernel lost the address: the AT answers are the address it holds
            refresh=monitor[monitor.index('refresh_bearer() {'):monitor.index('\n# Retain an unresolved event')]
            write('refresh.sh', '''#!/bin/sh
. /lib/functions.sh
. /lib/netifd/netifd-proto.sh
config=wan; ifname=sipa_test; ip4=192.0.2.3; prefix4=24; dns1=; dns2=; dns6_extra=; peerdns=0; logtag=test
context_active() { :; }
read_bearer() { BEARER_IP4=192.0.2.3; BEARER_PREFIX4=24; BEARER_DNS1=; BEARER_DNS2=; BEARER_DNS6_EXTRA=; }
# PLAN: what becomes of each report to netifd, the other calls pass
ubus() { case "$*" in *notify_proto*) step=${PLAN%% *}; PLAN=${PLAN#* }; [ "$step" != fail ] || return 4 ;; esac; command ubus "$@"; }
'''+functions+'\n'+refresh+'''
for PLAN; do refresh_bearer test; echo "refresh $?"; done
''')
            # 90-mu300 as the images run it at their first boot, with its helpers stubbed (the LAN address, the model)
            write('90-mu300', DEFAULTS.read_text())
            (root/'pro-network').write_text(PRO_NETWORK.read_text())
            write('run.sh', r'''#!/bin/sh
set -eu
mkdir -p /tmp/metric-config /run /var/run/ubus /opt/mu300/lib
printf '#!/bin/sh\necho 192.168.77.1\n' >/opt/mu300/bin/mu300-lan-ip
printf '#!/bin/sh\necho u30pro\n' >/opt/mu300/bin/mu300-device
chmod 755 /opt/mu300/bin/mu300-lan-ip /opt/mu300/bin/mu300-device
echo 'mu300_model_name_or_id() { echo U30Pro; }' >/opt/mu300/lib/model-name.sh
cp /fixture/pro-network /etc/config/network
# (config_generate's system section: without it 90-mu300 cannot record the first setup, and every run is one)
printf 'config system\n\toption hostname OpenWrt\n' >/etc/config/system
sh /fixture/90-mu300
[ "$(uci get system.mu300_leds)" = mu300_leds ]
[ "$(uci get network.wan.metric)" = 100 ]
[ "$(uci get network.wwan.metric)" = 40 ]
echo PASS_FIRST_BOOT_METRICS
# an update keeps the configuration and runs 90-mu300 again: none gets 100, the user's stays
uci delete network.wan.metric; uci commit network
sh /fixture/90-mu300
[ "$(uci get network.wan.metric)" = 100 ]
for kept in 0 30; do
 uci set network.wan.metric=$kept; uci commit network
 sh /fixture/90-mu300
 [ "$(uci get network.wan.metric)" = $kept ]
done
# a wan that is not mobile data (the user's own uplink in its place) gets none
uci set network.wan.proto=dhcp; uci delete network.wan.metric; uci commit network
sh /fixture/90-mu300
if uci -q get network.wan.metric; then exit 1; fi
uci set network.wan.proto=mu300cell; uci set network.wan.metric=100; uci commit network
echo PASS_KEPT_CONFIGURATION_METRICS
# that configuration for netifd, with the test's bearer and a static stand-in for the relay's DHCP
cp /etc/config/network /tmp/metric-config/network
uci -c /tmp/metric-config batch <<'EOF'
delete network.loopback
delete network.lan
delete network.@device[0]
set network.wan.device='sipa_test'
set network.wan.pdptype='IP'
set network.wwan.proto='static'
set network.wwan.device='wifi_test'
set network.wwan.ipaddr='198.51.100.2'
set network.wwan.netmask='255.255.255.0'
set network.wwan.gateway='198.51.100.1'
commit network
EOF
ip link add sipa_test type dummy
ip link add wifi_test type dummy
ip link set sipa_test up
ip link set wifi_test up
# a LAN client's side, for the lookups of forwarded traffic
ip link add lan_test type dummy
ip link set lan_test up
ip addr add 192.168.77.1/24 dev lan_test
ip -6 addr add 2001:db8:77::1/64 dev lan_test
ubusd >/tmp/ubusd.log 2>&1 &
until ubus list >/dev/null 2>&1; do :; done   # netifd exits without it
netifd -S -c /tmp/metric-config >/tmp/netifd.log 2>&1 &
wait_up() {
 for i in $(seq 1 20); do
  [ "$(ubus call network.interface.wan status 2>/dev/null | jsonfilter -e @.up 2>/dev/null)" != true ] || return 0
  sleep 1
 done
 cat /tmp/netifd.log; return 1
}
reload() {
 uci -c /tmp/metric-config commit network
 ubus call network reload
 sleep 1
}
route_is() {
 ip -4 route get 203.0.113.9 | grep -q "dev $1"
}
wait_up
sleep 1
ip -4 route show default
ip -4 route show default dev sipa_test | grep -q 'metric 100'
route_is wifi_test
echo PASS_WIFI_PREFERRED
# the carrier's resolver (outside the bearer's subnet) through the bearer, not through the Wi-Fi that won
ip -4 route show table 530 10.0.0.9 | grep -q 'dev sipa_test'
route_is_for() { ip -4 route get "$1" | grep -q "dev $2"; }
route_is_for 10.0.0.9 sipa_test
echo PASS_RESOLVER_THROUGH_THE_BEARER
# for the device's own traffic only: not in the main table, forwarded LAN traffic to it goes through the Wi-Fi, and so
# does the device's own to a resolver inside the joined network's subnet
[ -z "$(ip -4 route show 10.0.0.9)" ]
ip -4 route get 10.0.0.9 from 192.168.77.10 iif lan_test | grep -q 'dev wifi_test'
ip -4 route show table 530 198.51.100.53 | grep -q 'dev sipa_test'
route_is_for 198.51.100.53 wifi_test
ip -4 rule | grep -q '^30052:.*iif lo lookup main suppress_prefixlength 0'
ip -6 rule | grep -q '^30053:.*iif lo lookup 530'
echo PASS_RESOLVER_FOR_THE_DEVICE_ONLY
uci -c /tmp/metric-config set network.wwan.metric=300
reload
route_is sipa_test
echo PASS_WIFI_METRIC_RELOAD
before=$(wc -l </tmp/mobile-calls)
uci -c /tmp/metric-config set network.wan.metric=400
reload
route_is wifi_test
ip -4 route show default dev sipa_test | grep -q 'metric 400'
[ "$(wc -l </tmp/mobile-calls)" = "$before" ]
echo PASS_CELL_METRIC_RELOAD_WITHOUT_REDIAL
ip -4 addr replace 192.0.2.3/24 dev sipa_test
/fixture/report.sh
route_is wifi_test
ip -4 route show default dev sipa_test | grep -q 'metric 400'
route_is_for 10.0.0.9 sipa_test
echo PASS_EVENT_REPORT_PRESERVES_PRIORITY
# the carrier's IPv6 resolvers through the bearer as well, by the router of its RA once there is one (a route as the
# kernel takes it from the carrier's RA), while the Wi-Fi uplink holds the IPv6 default route ahead of the bearer's
ip -6 route add default via fe80::1 dev sipa_test proto ra metric 1024
ip -6 route add default via fe80::2 dev wifi_test metric 50
/fixture/report6.sh
ip -6 route show table 530 2001:db8:53::1 | grep -q 'via fe80::1 dev sipa_test'
ip -6 route show table 530 2001:db8:53::2 | grep -q 'via fe80::1 dev sipa_test'
ip -6 route get 2001:db8:53::1 | grep -q 'dev sipa_test'
ip -6 route get 2001:db8:53::2 | grep -q 'dev sipa_test'
ip -6 route get 2001:db8:99::1 | grep -q 'dev wifi_test'
ip -6 route get 2001:db8:53::1 from 2001:db8:77::10 iif lan_test | grep -q 'dev wifi_test'
route_is_for 10.0.0.9 sipa_test
echo PASS_IPV6_RESOLVERS_THROUGH_THE_BEARER
# the bearer's RA route gone: the next report has no router for them, and netifd takes them away
ip -6 route del default via fe80::1 dev sipa_test proto ra metric 1024
/fixture/report6-lost.sh
[ -z "$(ip -6 route show table 530)" ]
ip -6 route get 2001:db8:53::1 | grep -q 'dev wifi_test'
route_is_for 10.0.0.9 sipa_test
echo PASS_IPV6_RESOLVERS_GO_WITH_THE_RA_ROUTE
ip -4 addr flush dev sipa_test
[ -z "$(ip -4 route show default dev sipa_test)" ]
/fixture/refresh.sh 'ok ok'
sleep 1
restored() {
 ip -4 addr show dev sipa_test | grep -q '192.0.2.3/24' && ip -4 route show default dev sipa_test | grep -q 'metric 400' &&
  [ "$(ip -4 route show default dev sipa_test | wc -l)" = 1 ]
}
restored
[ "$(wc -l </tmp/mobile-calls)" = "$before" ]
echo PASS_LOST_ADDRESS_BRINGS_THE_ROUTE_BACK
for first in 'fail ok' 'fail fail' 'ok fail'; do
 ip -4 addr flush dev sipa_test
 /fixture/refresh.sh "$first" 'ok ok' >/tmp/refresh.log
 [ "$(tr '\n' ' ' </tmp/refresh.log)" = 'refresh 1 refresh 0 ' ]
 sleep 1
 restored
done
echo PASS_A_REFUSED_REPORT_IS_RETRIED
ubus call network.interface.wwan down
sleep 1
route_is sipa_test
echo PASS_FALLBACK_TO_CELL
uci -c /tmp/metric-config set network.wan.metric=0
reload
ip -4 route show default dev sipa_test | grep -q default
if ip -4 route show default dev sipa_test | grep -q 'metric '; then exit 1; fi
echo PASS_EXPLICIT_ZERO
uci -c /tmp/metric-config set network.wan.defaultroute=0
reload
[ -z "$(ip -4 route show default dev sipa_test)" ]
echo PASS_DEFAULTROUTE_DISABLED
uci -c /tmp/metric-config set network.wan.defaultroute=1
uci -c /tmp/metric-config set network.wan.ip4table=100
reload
ip -4 route show table 100 default dev sipa_test | grep -q default
[ -z "$(ip -4 route show default dev sipa_test)" ]
echo PASS_CONFIGURED_TABLE
# the carrier's resolvers of both families there before the end (the bearer's RA route back, the monitor's report)
ip -6 route replace default via fe80::1 dev sipa_test proto ra metric 1024
/fixture/report6.sh
ip -6 route show table 530 | grep -q 2001:db8:53::1
ip -4 route show table 530 | grep -q 10.0.0.9
ubus call network.interface.wan down
# (teardown runs after the call returns: up to 20 s for netifd to report it down and take the bearer's routes away)
gone() {
 [ "$(ubus call network.interface.wan status | jsonfilter -e @.up)" = false ] &&
  [ -z "$(ip -4 route show table 100 default dev sipa_test)$(ip -4 route show table 530)$(ip -6 route show table 530)" ] &&
  ! ip -4 rule | grep -q '^3005[23]:' && ! ip -6 rule | grep -q '^3005[23]:'
}
for i in $(seq 1 20); do gone && break; sleep 1; done
[ "$(ubus call network.interface.wan status | jsonfilter -e @.up)" = false ]
[ -z "$(ip -4 route show table 100 default dev sipa_test)" ]
echo PASS_TEARDOWN
[ -z "$(ip -4 route show table 530)" ] && [ -z "$(ip -6 route show table 530)" ]
if ip -4 rule | grep -q '^3005[23]:' || ip -6 rule | grep -q '^3005[23]:'; then exit 1; fi
echo PASS_TEARDOWN_TAKES_THE_RESOLVERS_AND_THEIR_RULES
''')
            name='pro-route-test-'+uuid.uuid4().hex[:10]
            args=['docker','run','--rm','--name',name,'--network','none','--cap-add','NET_ADMIN',
                  '--sysctl','net.ipv4.ip_forward=1','--sysctl','net.ipv6.conf.all.forwarding=1',
                  '--platform',os.environ.get('MU300_ROUTE_TEST_PLATFORM','linux/arm64'),
                  '-v',str(root)+':/fixture:ro',
                  '-v',str(root/'mu300cell.sh')+':/lib/netifd/proto/mu300cell.sh:ro',
                  '-v',str(root/'monitor.sh')+':/lib/netifd/proto/mu300cell-v6.sh:ro',
                  '-v',str(root/'mobile-data')+':/opt/mu300/bin/mobile-data:ro',
                  '-v',str(root/'sim-env')+':/opt/mu300/bin/mu300-sim-env:ro',
                  '--entrypoint','/bin/sh',IMAGE,'/fixture/run.sh']
            try:
                result=subprocess.run(args,capture_output=True,text=True,timeout=60)
            finally:
                subprocess.run(['docker','rm','-f',name],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertEqual(result.stdout.count('PASS_'),18,result.stdout)
            print(result.stdout,end='')


if __name__=='__main__':
    unittest.main()
