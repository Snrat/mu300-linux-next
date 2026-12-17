"""wifi-client's sharing with the LAN, checked with packets in OpenWrt 25.12.6 itself: the image boots in a container
(procd, netifd, fw4 and nft as they are), and the networks around it are namespaces of the host's kernel:

    LAN client (L)  192.168.77.50 --usb0-- br-lan  [device]  wlan0 -- the Wi-Fi side (W): a hotspot client, or the
                                                                      network wifi-client joins (198.51.100.0/24)
                                                     sipa_eth0 -- mobile data (C): 192.0.2.1

On both uplinks "the internet" is 203.0.113.9. The radio parts of wifi-client (iw, wpa_supplicant, wpa_cli, udhcpc)
are stubs; the rest is the real script, the real fw4 and the real kernel path. The test checks, with TCP connections:

  * the hotspot, before wifi-client is ever used: a hotspot client and a LAN client reach the device and the internet
    (through mobile data, NATed);
  * joined: a LAN client reaches the internet through the Wi-Fi, NATed to the device's address there; the network's
    own subnet (a public range here, so only the subnet rule catches it), its router and private addresses behind it
    are refused, and so is IPv6 through it; from that network nothing new reaches the device (SSH, DNS: refused) or
    the LAN (dropped). Also with the zone defaults opened (input and forward ACCEPT): the rules do not lean on them -
    and, as the control, without wifi-client's rules the same connections do get through;
  * the boot join, before the firewall's own start: wifi-client starts it, with the rules;
  * fw4's ruleset while joined is the one before plus wifi-client's rules and nothing else (mobile data and the LAN
    as they were), and after "disconnect" it is the one before again; the hotspot and mobile data work as before.

fw4 is ours: the image's, with tools/stage-flow-offload.py's change, as build-rootfs.sh stages it. The configuration is
the one the images ship: the image's own, as config_generate makes it, and the real openwrt/overlay/etc/uci-defaults/90-mu300
at the first boot (the LAN, wan masq6, the earlyusb zone, mobile data's route metric 100 behind the Wi-Fi's 50). Two
things differ: mobile data is a static stand-in for the modem's bearer (mu300cell needs the modem), and software flow
offloading is on only where the host's kernel has flowtables.

Needs root (namespaces, and the container's interfaces are made from the host), docker or podman, iproute2, nsenter
and an OpenWrt image native to this host: MU300_ROUTE_TEST_IMAGE and MU300_ROUTE_TEST_PLATFORM, as for
test_cellular_route_metric (tools' ext-run.sh sets both to docker.io/openwrt/rootfs:x86-64-25.12.6, pinned)."""
import importlib.util
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import uuid

from helpers import BIN, TOP, requires

IMAGE = os.environ.get('MU300_ROUTE_TEST_IMAGE')
PLATFORM = os.environ.get('MU300_ROUTE_TEST_PLATFORM', 'linux/arm64')
PORT = 8080

# the image's network as config_generate makes it for an armsr board; 90-mu300 makes the device's of it at the first boot
NETWORK = """config interface 'loopback'
	option device 'lo'
	option proto 'static'
	list ipaddr '127.0.0.1/8'

config globals 'globals'
	option ula_prefix 'fd12:3456:789a::/48'

config device
	option name 'br-lan'
	option type 'bridge'
	list ports 'eth0'

config interface 'lan'
	option device 'br-lan'
	option proto 'static'
	option ipaddr '192.168.1.1'
	option netmask '255.255.255.0'
	option ip6assign '60'

config interface 'wan'
	option device 'eth1'
	option proto 'dhcp'

config interface 'wan6'
	option device 'eth1'
	option proto 'dhcpv6'
"""
DEFAULTS = TOP / 'openwrt/overlay/etc/uci-defaults/90-mu300'
# what 90-mu300 asks of the device: its LAN address, its board and its model's name
DEVICE = {
    'bin/mu300-lan-ip': '#!/bin/sh\necho 192.168.77.1\n',
    'bin/mu300-device': '#!/bin/sh\necho u30air\n',
    'lib/model-name.sh': 'mu300_model_name_or_id() { echo U30Air; }\n',
}
# after it: mobile data a static stand-in for the modem's bearer, the rest of wan (its metric) as 90-mu300 left it; flow
# offloading only once the kernel is known to have flowtables
BEARER = """uci set network.wan.proto='static'
uci set network.wan.device='sipa_eth0'
uci set network.wan.ipaddr='192.0.2.2'
uci set network.wan.netmask='255.255.255.0'
uci set network.wan.gateway='192.0.2.1'
uci -q delete network.wan.apn
uci -q delete network.wan.pdptype
uci commit network
uci set firewall.@defaults[0].flow_offloading='0'
uci commit firewall
exit 0
"""
# the radio, as wifi-client sees it: a supplicant that joins at once, and a DHCP server that answers with this lease
STUBS = {
    'iw': """case "$*" in
  *" info") printf '\\ttype managed\\n' ;;
  *" link") [ -e /tmp/wcs/supplicant ] && echo 'Connected to 02:00:00:00:00:01 (on wlan0)' || echo 'Not connected.' ;;
esac""",
    'wpa_supplicant': ': > /tmp/wcs/supplicant',
    'wpa_cli': """case "$3" in
  status) [ -e /tmp/wcs/supplicant ] || exit 1; printf 'wpa_state=COMPLETED\\nssid=TestNet\\n' ;;
  terminate) [ -e /tmp/wcs/supplicant ] || exit 1; rm /tmp/wcs/supplicant ;;
esac""",
    'udhcpc': """while [ $# -gt 0 ]; do [ "$1" = -s ] && s=$2; shift; done
exec env interface=wlan0 ip=198.51.100.61 mask=24 router=198.51.100.1 dns=198.51.100.1 "$s" bound""",
    # busybox ip has no -br (the device has ip-full): the one listing wifi-client reads
    'ip': """if [ "$1 $2 $3 $4" = "-4 -br addr show" ]; then
  a=$(/sbin/ip -4 addr show dev "$5" | awk '$1 == "inet" { print $2; exit }')
  [ -z "$a" ] || echo "$5 UP $a"
  exit 0
fi
exec /sbin/ip "$@\"""",
}
PROBE = r'''
import errno, socket, sys, threading, time
def family(a):
    return socket.AF_INET6 if ':' in a else socket.AF_INET
def serve(log, *addrs):
    def run(s, a):
        while True:
            c, peer = s.accept()
            with open(log, 'a') as f:
                f.write(a + ' ' + peer[0] + '\n')
            c.close()
    for a in addrs:
        s = socket.socket(family(a), socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((a, PORT))
        s.listen(16)
        threading.Thread(target=run, args=(s, a), daemon=True).start()
    print('ready', flush=True)
    while True:
        time.sleep(60)
def connect(addr, port, timeout):
    s = socket.socket(family(addr), socket.SOCK_STREAM)
    s.settimeout(float(timeout))
    try:
        s.connect((addr, int(port)))
        print('ok')
    except socket.timeout:
        print('timeout')
    except OSError as e:
        print(errno.errorcode.get(e.errno, str(e.errno)))
'''


def run(*args, check=True, timeout=60):
    r = subprocess.run([str(a) for a in args], capture_output=True, text=True, timeout=timeout)
    if check and r.returncode:
        raise AssertionError(f'{" ".join(map(str, args))}: {r.returncode}\n{r.stdout}{r.stderr}')
    return r


def normal(ruleset):
    """fw4's live table without counter values and blank lines."""
    text = re.sub(r'counter packets \d+ bytes \d+', 'counter', ruleset)
    return '\n'.join(line for line in text.splitlines() if line.strip())


def without_sharing(ruleset):
    text = re.sub(r'\n\tset mu300_wifi_client_deny \{\n.*?\n\t\}', '', normal(ruleset), flags=re.S)
    return '\n'.join(line for line in text.splitlines() if 'ubus:wifi-client' not in line)


@unittest.skipUnless(IMAGE, 'MU300_ROUTE_TEST_IMAGE (an OpenWrt image native to this host) not set')
@requires('root', 'linux', 'docker', 'ip', 'nsenter', why='namespaces around an OpenWrt container')
class InternetOnly(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='wifi-share-'))
        self.name = 'wifi-share-' + uuid.uuid4().hex[:10]
        self.ns = {k: f'{self.name}-{k}' for k in 'LWC'}
        self.servers = []
        self.addCleanup(self.cleanup)
        (self.tmp / 'probe.py').write_text(f'PORT = {PORT}\n' + PROBE + '\nglobals()[sys.argv[1]](*sys.argv[2:])\n')
        stubs = self.tmp / 'stub'
        stubs.mkdir()
        for name, body in STUBS.items():
            (stubs / name).write_text('#!/bin/sh\n' + body + '\n')
            (stubs / name).chmod(0o755)
        (self.tmp / 'network').write_text(NETWORK)
        (self.tmp / '91-test-bearer').write_text(BEARER)
        for name, body in DEVICE.items():
            path = self.tmp / 'device' / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body)
            path.chmod(0o755)

    def cleanup(self):
        for p in self.servers:
            p.kill()
            p.wait()
        subprocess.run(['docker', 'rm', '-f', self.name], capture_output=True)
        for ns in self.ns.values():
            subprocess.run(['ip', 'netns', 'del', ns], capture_output=True)
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---------------------------------------------------------------------------------------------- the plumbing
    def dexec(self, script, check=True):
        return run('docker', 'exec', self.name, 'sh', '-c', script, check=check).stdout

    def wifi_client(self, *args):
        return run('docker', 'exec', self.name, 'env', 'PATH=/stub:/usr/sbin:/usr/bin:/sbin:/bin',
                   '/opt/mu300/bin/wifi-client', *args, check=False)

    def nsip(self, ns, *args):
        run('ip', '-n', self.ns[ns], *args)

    def device_ip(self, *args):
        run('nsenter', '-t', self.pid, '-n', 'ip', *args)

    def probe(self, ns, addr, port=PORT, timeout=2):
        """A TCP connection from namespace NS: ok, timeout or the errno's name (ECONNREFUSED for a reject)."""
        return run('ip', 'netns', 'exec', self.ns[ns], sys.executable, self.tmp / 'probe.py', 'connect', addr, port,
                   timeout, timeout=30).stdout.strip()

    def serve(self, ns, *addrs):
        log = self.tmp / f'{ns}.log'
        p = subprocess.Popen(['ip', 'netns', 'exec', self.ns[ns], sys.executable, self.tmp / 'probe.py', 'serve', log,
                              *addrs], stdout=subprocess.PIPE, text=True)
        self.servers.append(p)
        self.assertEqual(p.stdout.readline().strip(), 'ready')
        return log

    def seen(self, log):
        return log.read_text().splitlines() if log.exists() else []

    def wait(self, what, check, seconds=40):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if check():
                return
            time.sleep(0.5)
        self.fail(f'{what}: not within {seconds} s\n' + self.dexec('logread | tail -40; ip addr; ip route', check=False))

    def ruleset(self):
        return self.dexec('nft list table inet fw4')

    def connects(self, ns, addr, want, what, port=PORT):
        """A TCP connection from NS to ADDR ends as WANT (ok, timeout, ECONNREFUSED for a reject); on a failure the
        device's addresses, routes and live ruleset go with the message."""
        got = self.probe(ns, addr, port)
        if got != want:
            self.fail(f'{what}: {got}, not {want}\n' + self.dexec('ip addr; ip route; nft list ruleset', check=False))

    def hotspot_client(self):
        """W as a client of the hotspot: wlan0 a port of br-lan (as netifd puts the access point)."""
        self.dexec('ip link set wlan0 master br-lan && ip link set wlan0 up')
        self.nsip('W', 'addr', 'flush', 'dev', 'eth0')
        self.nsip('W', 'addr', 'flush', 'dev', 'lo', 'scope', 'global')
        self.nsip('W', 'addr', 'add', '192.168.77.60/24', 'dev', 'eth0')
        self.nsip('W', 'route', 'replace', 'default', 'via', '192.168.77.1')

    # ------------------------------------------------------------------------------------------------- the test
    def test_internet_only(self):
        run('docker', 'create', '--name', self.name, '--network', 'none', '--cap-add', 'NET_ADMIN', '--cap-add',
            'NET_RAW', '--platform', PLATFORM, '-v', f'{self.tmp / "stub"}:/stub:ro',
            '-v', f'{BIN / "wifi-client"}:/opt/mu300/bin/wifi-client:ro',
            *(a for name in DEVICE for a in ('-v', f'{self.tmp / "device" / name}:/opt/mu300/{name}:ro')),
            IMAGE, '/sbin/init')
        run('docker', 'cp', self.tmp / 'network', f'{self.name}:/etc/config/network')
        # our fw4, as build-rootfs.sh stages it
        spec = importlib.util.spec_from_file_location('flow_stage', TOP / 'tools/stage-flow-offload.py')
        flow = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(flow)
        run('docker', 'cp', f'{self.name}:/usr/share/ucode/fw4.uc', self.tmp / 'fw4.uc')
        fw4 = self.tmp / 'fw4.uc'
        fw4.write_text(flow.transform(fw4.read_text(encoding='utf-8')), encoding='utf-8')
        run('docker', 'cp', fw4, f'{self.name}:/usr/share/ucode/fw4.uc')
        # the shipped first boot: 90-mu300, and then the test's bearer
        run('docker', 'cp', DEFAULTS, f'{self.name}:/etc/uci-defaults/90-mu300')
        run('docker', 'cp', self.tmp / '91-test-bearer', f'{self.name}:/etc/uci-defaults/91-test-bearer')
        run('docker', 'start', self.name)
        self.pid = run('docker', 'inspect', '-f', '{{.State.Pid}}', self.name).stdout.strip()
        for k, ns in self.ns.items():
            run('ip', 'netns', 'add', ns)
            self.nsip(k, 'link', 'set', 'lo', 'up')
        # (usb0 with the lowest address: the kernel gives a bridge its lowest port's address unless it was set, and
        # this netifd does not set it - a random wlan0 below usb0 would move br-lan's address in and out with it and
        # leave the LAN client's ARP entry pointing at nothing)
        for dev, k, mac in (('usb0', 'L', '02:00:00:00:77:01'), ('wlan0', 'W', '02:00:00:00:77:02'),
                            ('sipa_eth0', 'C', '02:00:00:00:77:03')):
            run('ip', 'link', 'add', dev, 'netns', self.pid, 'address', mac, 'type', 'veth', 'peer', 'name', 'eth0',
                'netns', self.ns[k])
            self.nsip(k, 'link', 'set', 'eth0', 'up')
        # what OpenWrt's sysctl.d sets, which a container's read-only /proc/sys does not let it
        run('nsenter', '-t', self.pid, '-n', 'sysctl', '-qw', 'net.ipv4.ip_forward=1', 'net.ipv6.conf.all.forwarding=1')
        self.nsip('L', 'addr', 'add', '192.168.77.50/24', 'dev', 'eth0')
        self.nsip('L', 'route', 'add', 'default', 'via', '192.168.77.1')
        self.nsip('L', '-6', 'addr', 'add', 'fd66:1126:7956::50/64', 'dev', 'eth0', 'nodad')
        self.nsip('L', '-6', 'route', 'add', 'default', 'via', 'fd66:1126:7956::1')
        self.nsip('C', 'addr', 'add', '192.0.2.1/24', 'dev', 'eth0')
        self.nsip('C', 'addr', 'add', '203.0.113.9/32', 'dev', 'lo')
        self.wait('procd, netifd and fw4 with the LAN and mobile data',
                  lambda: 'sipa_eth0' in self.dexec('nft list chain inet fw4 srcnat 2>/dev/null', check=False)
                  and 'br-lan' in self.dexec('nft list chain inet fw4 forward 2>/dev/null', check=False))
        flowtable = 'yes' in self.dexec('nft add table inet probe && nft add flowtable inet probe ft "{ hook ingress '
                                        'priority 0; devices = { lo }; }" 2>/dev/null && echo yes; '
                                        'nft delete table inet probe 2>/dev/null; true')
        if flowtable:
            self.dexec("uci set firewall.@defaults[0].flow_offloading='1'; uci set firewall.@defaults[0]."
                       "flow_offloading_hw='0'; uci commit firewall; fw4 -q reload")
        print(f'\n  software flow offloading: {"on, as on the device" if flowtable else "off (no flowtables in this kernel)"}',
              file=sys.stderr)
        # the shipped metrics: mobile data's wan at 100 (90-mu300), behind the Wi-Fi's 50
        self.assertEqual(self.dexec('uci get network.wan.metric').strip(), '100')
        mobile = self.serve('C', '203.0.113.9')

        # ---- the hotspot, wifi-client never used
        self.hotspot_client()
        before = self.ruleset()
        self.assertNotIn('wlan0', before)
        self.connects('W', '192.168.77.1', 'ok', 'a hotspot client to the device (SSH)', port=22)
        self.connects('W', '203.0.113.9', 'ok', 'a hotspot client to the internet')
        self.connects('L', '203.0.113.9', 'ok', 'a LAN client to the internet')
        self.assertEqual(self.seen(mobile), ['203.0.113.9 192.0.2.2'] * 2, 'through mobile data, NATed')

        # ---- joined: W is the other network now, with the internet and private hosts behind its router
        self.dexec('ip link set wlan0 nomaster')
        self.nsip('W', 'route', 'flush', 'dev', 'eth0')
        self.nsip('W', 'addr', 'flush', 'dev', 'eth0')
        for a in ('198.51.100.1/24', '198.51.100.7/24'):
            self.nsip('W', 'addr', 'add', a, 'dev', 'eth0')
        for a in ('203.0.113.9/32', '10.0.0.9/32', '192.168.1.9/32'):
            self.nsip('W', 'addr', 'add', a, 'dev', 'lo')
        self.nsip('W', '-6', 'addr', 'add', '2001:db8:5::1/64', 'dev', 'eth0', 'nodad')
        self.nsip('W', '-6', 'addr', 'add', '2001:db8:99::9/128', 'dev', 'lo')
        self.nsip('W', 'route', 'add', '192.168.77.0/24', 'via', '198.51.100.61')
        wnet = self.serve('W', '203.0.113.9', '198.51.100.1', '198.51.100.7', '10.0.0.9', '192.168.1.9', '2001:db8:99::9')
        lan = self.serve('L', '192.168.77.50')
        self.dexec('mkdir -p /tmp/wcs')
        r = self.wifi_client('connect', 'TestNet', 'password1')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('sharing     the USB clients reach the internet through it, nothing else on that network', r.stdout)
        # (IPv6 on wlan0 by hand: wifi-client gives it none, the test needs a route to try)
        self.device_ip('-6', 'addr', 'add', '2001:db8:5::61/64', 'dev', 'wlan0', 'nodad')
        self.device_ip('-6', 'route', 'add', 'default', 'via', '2001:db8:5::1', 'dev', 'wlan0', 'metric', '50')
        joined = self.ruleset()
        self.assertEqual(joined.count('ubus:wifi-client'), 6)
        self.assertEqual(without_sharing(joined), normal(before), 'only wifi-client\'s rules were added')

        def joined_checks(label):
            self.connects('L', '203.0.113.9', 'ok', f'{label}: the LAN to the internet through the Wi-Fi')
            self.assertEqual(self.seen(wnet)[-1], '203.0.113.9 198.51.100.61', f'{label}: NATed to wlan0\'s address')
            # its router and another host on its subnet (a public range: only the subnet rule stops them), private
            # hosts behind it, and IPv6
            for a in ('198.51.100.1', '198.51.100.7', '10.0.0.9', '192.168.1.9', '2001:db8:99::9'):
                self.connects('L', a, 'ECONNREFUSED', f'{label}: the LAN to {a}')
            self.connects('W', '198.51.100.61', 'ECONNREFUSED', f'{label}: the network to the device\'s SSH', port=22)
            self.connects('W', '198.51.100.61', 'ECONNREFUSED', f'{label}: the network to the device\'s DNS', port=53)
            self.connects('W', '192.168.77.50', 'timeout', f'{label}: the network to the LAN client')
            self.assertEqual(self.seen(lan), [], f'{label}: nothing reached the LAN client')
            self.assertEqual([s for s in self.seen(wnet) if not s.startswith('203.0.113.9 ')], [],
                             f'{label}: nothing on that network was reached')

        joined_checks('joined')
        self.assertEqual(self.seen(mobile), ['203.0.113.9 192.0.2.2'] * 2, 'mobile data idle while the Wi-Fi is up')
        # the zone defaults opened: the rules do not lean on them
        self.dexec("uci set firewall.@defaults[0].input='ACCEPT'; uci set firewall.@defaults[0].forward='ACCEPT'; "
                   "uci commit firewall; fw4 -q reload")
        joined_checks('defaults ACCEPT')
        # the control: without wifi-client's rules the same connections get through
        self.dexec('ubus call service delete \'{"name":"wifi-client"}\'; fw4 -q reload')
        self.assertEqual(self.ruleset().count('ubus:wifi-client'), 0)
        self.connects('W', '198.51.100.61', 'ok', 'control: the network to the device\'s SSH', port=22)
        self.connects('W', '192.168.77.50', 'ok', 'control: the network to the LAN client')
        self.assertEqual(self.seen(lan), ['192.168.77.50 198.51.100.1'])
        self.dexec("uci set firewall.@defaults[0].input='REJECT'; uci set firewall.@defaults[0].forward='REJECT'; "
                   "uci commit firewall; fw4 -q reload")

        # ---- the boot join: no firewall loaded yet (S15, before the firewall's own S19), so wifi-client starts it
        self.dexec('/etc/init.d/firewall stop')
        self.assertEqual(self.dexec('nft list tables'), '')
        r = self.wifi_client('connect', 'TestNet', 'password1')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.ruleset().count('ubus:wifi-client'), 6)
        self.connects('L', '203.0.113.9', 'ok', 'joined at boot: the LAN to the internet')
        self.connects('L', '198.51.100.1', 'ECONNREFUSED', 'joined at boot: the LAN to its router')
        self.connects('W', '198.51.100.61', 'ECONNREFUSED', 'joined at boot: the network to SSH', port=22)

        # ---- disconnect: the ruleset as before, the hotspot and mobile data as before
        r = self.wifi_client('disconnect')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.device_ip('-6', 'addr', 'flush', 'dev', 'wlan0', 'scope', 'global')
        self.assertEqual(run('nsenter', '-t', self.pid, '-n', 'ip', '-4', '-o', 'addr', 'show', 'dev', 'wlan0').stdout +
                         run('nsenter', '-t', self.pid, '-n', 'ip', '-4', 'route', 'show', 'dev', 'wlan0').stdout, '',
                         'no address or route left on wlan0')
        self.assertEqual(normal(self.ruleset()), normal(before), 'the ruleset is the one before the join')
        self.nsip('W', '-6', 'addr', 'flush', 'dev', 'eth0', 'scope', 'global')
        self.nsip('W', 'route', 'flush', 'dev', 'eth0')
        self.hotspot_client()
        self.connects('W', '192.168.77.1', 'ok', 'after: a hotspot client to the device (SSH)', port=22)
        self.connects('W', '203.0.113.9', 'ok', 'after: a hotspot client to the internet')
        self.connects('L', '203.0.113.9', 'ok', 'after: a LAN client to the internet')
        self.assertEqual(self.seen(mobile), ['203.0.113.9 192.0.2.2'] * 4, 'after: through mobile data, NATed')


if __name__ == '__main__':
    unittest.main()
