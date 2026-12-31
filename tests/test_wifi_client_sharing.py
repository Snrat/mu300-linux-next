"""wifi-client's sharing with the LAN, checked with packets in OpenWrt 25.12.6 itself: the image boots in a container
(procd, netifd, fw4 and nft as they are), and the networks around it are namespaces of the host's kernel:

    LAN client (L)  192.168.77.50 --usb0-- br-lan  [device]  wlan0 -- the Wi-Fi side (W): a hotspot client, or the
    guest (G)       192.168.88.50 --gst0-- guest              |        network wifi-client joins (198.51.100.0/24)
                                                     sipa_eth0 -- mobile data (C): 192.0.2.1

On both uplinks "the internet" is 203.0.113.9, and [2a0e:99::9] for IPv6: mobile data's carrier sends RAs for
2001:db8:c::/64 (relayed to the LAN by odhcpd, as on the device), the joined network for 2a0e:5::/64 once it offers
IPv6 - periodically, or only to a router solicitation. The radio parts of wifi-client (iw, wpa_supplicant, wpa_cli,
udhcpc) are stubs - udhcpc stays to renew as busybox's does, wpa_cli -a hands on link events written to /tmp/wcs/event;
the rest is the real script and the real mu300.uplink-share with its daemon (a procd instance) on the kernel's own
rtnetlink events, the real fw4, odhcpd and the real kernel path. The image's ucode has no rtnl module: the module's
programs run on the device's own ucode and modules (an arm64 root in MU300_DEVICE_ROOT, under the host's qemu-user, as
ext-run.sh runs ucode), everything else on the image's. The test checks, with TCP (and UDP) connections:

  * the hotspot, before wifi-client is ever used: a hotspot client and a LAN client reach the device and the internet
    (through mobile data, NATed);
  * joined, with mobile data up: the Wi-Fi wins IPv4 (the images' metrics) - a LAN client reaches the internet through
    it, NATed to the device's address there, mobile data's IPv4 idle; so does a guest zone that forwards to wan; the
    network's own subnet (a public range here, so only the subnet rule catches it), its router and private addresses
    behind it are refused, for the LAN and the guest, and so is IPv6 through it until the network offers IPv6; from
    that network nothing new reaches the device (SSH, DNS over TCP and UDP, SSH over IPv6 link-local) or the LAN (IPv4,
    and IPv6 once neighbour discovery works there). Also with the zones opened to mobile data (input and forward ACCEPT,
    a rule letting SSH in from wan) - and, as the control, without the rules the same connections do get through;
  * the user's own policy holds over the Wi-Fi as over mobile data: with lan->wan forwarding switched off, or one host
    blocked, the LAN gets nothing through it; packets conntrack calls invalid (SYN+FIN, a FIN with no flow) do not
    leave with a LAN address;
  * IPv6: joined to a network without it, the LAN's IPv6 default route is withdrawn after its 10 s (odhcpd, router
    lifetime 0, staged and never committed) and the LAN's clients use IPv4 through the Wi-Fi; once the network offers
    IPv6, the LAN's comes back and goes through the Wi-Fi, NATed (masq6), wlan0's default route at the Wi-Fi's metric,
    while the network's own prefix, ULA behind it and documentation addresses are refused and nothing from it reaches
    the device or the LAN; the device answers the network's MLD queries; another /64 of that site behind its router,
    which the network does not advertise, is reached (recorded: over IPv6 only the advertised prefixes are denied);
  * the user prefers mobile data (wan's metric below the Wi-Fi's): IPv4 and the LAN's IPv6 go through mobile data, the
    LAN's IPv6 is not paused, wlan0's IPv6 default route is behind the bearer's; and back;
  * the link lost: the addresses go - the RA's on-link prefix route too - and mobile data carries the LAN; the link
    back, with a router that answers only solicitations: the addresses, IPv6 within its time and the Wi-Fi again;
  * a second join in the same boot, before the firewall's own start: wifi-client starts it, with the rules, and the
    network's IPv6 comes at once (a solicitation);
  * fw4's ruleset while joined is the one before plus wlan0 in the wan zone and the rules, and after "disconnect" it is
    the one before, nothing of the network left on wlan0; the hotspot and mobile data work as before, also a hotspot in
    a network of its own (wlan0 the device fw4 sees, not a port of br-lan);
  * each join (a join over a joined one too) leaves one udhcpc, the one its pid file names, and "disconnect" none;
  * an extension's fw4 include that leaves a job running (OpenClash's), holding the output it was given, keeps neither
    wifi-client's lock nor its caller waiting.

fw4 is ours: the image's, with tools/stage-flow-offload.py's change, as build-rootfs.sh stages it. ndp-learn's route
for the carrier's /64 (to br-lan) is set by hand. The configuration is
the one the images ship: the image's own, as config_generate makes it, and the real openwrt/overlay/etc/uci-defaults/90-mu300
at the first boot (the LAN, wan masq6, the earlyusb zone, mobile data's route metric 100 behind the Wi-Fi's 50). Two
things differ: mobile data is a static stand-in for the modem's bearer (mu300cell needs the modem), and software flow
offloading is on only where the host's kernel has flowtables. The user's guest network and an include that leaves a job
behind are added on top. As on the device, the tools the image's busybox leaves out (od) come from a full busybox in
/opt/mu300/busybox-bin: the host's, which has to be a static one. The host's kernel (WSL's 5.15 here) has no RIO
support, so routes from Route Information Options are not checked with packets.

Needs root (namespaces, and the container's interfaces are made from the host), docker or podman, iproute2, nsenter,
qemu-user's aarch64 binfmt, an OpenWrt image native to this host (MU300_ROUTE_TEST_IMAGE and MU300_ROUTE_TEST_PLATFORM,
as for test_cellular_route_metric: tools' ext-run.sh sets both to docker.io/openwrt/rootfs:x86-64-25.12.6, pinned) and
MU300_DEVICE_ROOT, an extracted MU300 root (ucode with its rtnl module)."""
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
# the device's ucode and modules (rtnl among them), for mu300.uplink-share's programs
DEVICE_ROOT = os.environ.get('MU300_DEVICE_ROOT')
DEVICE_UCODE = bool(DEVICE_ROOT) and Path(DEVICE_ROOT, 'usr/lib/ucode/rtnl.so').exists() and \
    Path('/proc/sys/fs/binfmt_misc/qemu-aarch64').exists()
MODULE = TOP / 'openwrt/overlay/usr/share/ucode/mu300/uplink-share.uc'
CLI = TOP / 'openwrt/overlay/usr/libexec/mu300-uplink-share'
# PROGRAM, run by the device's ucode: its libraries and modules are found under /opt/device (qemu-user's prefix), the
# rest - the scripts, the configuration, ubus - where the image has them
DEVICE_PROGRAM = '#!/bin/sh\nQEMU_LD_PREFIX=/opt/device exec /opt/device/usr/bin/ucode {} "$@"\n'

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
# offloading only once the kernel is known to have flowtables; and the user's guest network, which forwards to wan
BEARER = """uci set network.wan.proto='static'
uci set network.wan.device='sipa_eth0'
uci set network.wan.ipaddr='192.0.2.2'
uci set network.wan.netmask='255.255.255.0'
uci set network.wan.gateway='192.0.2.1'
uci -q delete network.wan.apn
uci -q delete network.wan.pdptype
uci set network.guest=interface
uci set network.guest.device='gst0'
uci set network.guest.proto='static'
uci set network.guest.ipaddr='192.168.88.1'
uci set network.guest.netmask='255.255.255.0'
uci commit network
uci set firewall.@defaults[0].flow_offloading='0'
z=$(uci add firewall zone)
uci set firewall.$z.name='guest'
uci add_list firewall.$z.network='guest'
uci set firewall.$z.input='ACCEPT'
uci set firewall.$z.output='ACCEPT'
uci set firewall.$z.forward='REJECT'
f=$(uci add firewall forwarding)
uci set firewall.$f.src='guest'
uci set firewall.$f.dest='wan'
printf '/bin/sleep 40 </dev/null &\\n' > /etc/firewall.test-job
uci set firewall.test_job=include
uci set firewall.test_job.type='script'
uci set firewall.test_job.path='/etc/firewall.test-job'
uci commit firewall
exit 0
"""
LEASE = 'interface=wlan0 ip=198.51.100.61 mask=24 router=198.51.100.1 dns=198.51.100.1'
# the radio, as wifi-client sees it: a supplicant that joins at once, a DHCP server that answers with this lease (and a
# udhcpc that stays to renew it: USR1 asks again, USR2 gives it up), and wpa_cli -a handing on the link events. The two
# that stay have the real ones' arguments, which those keep when they go to the background: wifi-client ends only the
# process whose command line names its pid file (a stand-in started as "udhcpc PIDFILE SCRIPT" outlived every leaving)
STUBS = {
    'iw': """case "$*" in
  *" info") printf '\\ttype managed\\n' ;;
  *" link") [ -e /tmp/wcs/supplicant ] && echo 'Connected to 02:00:00:00:00:01 (on wlan0)' || echo 'Not connected.' ;;
esac""",
    'wpa_supplicant': 'cp "$5" /tmp/wcs/used; : > /tmp/wcs/supplicant',
    'wpa_cli': """case "$3" in
  status) [ -e /tmp/wcs/supplicant ] || exit 1; printf 'wpa_state=COMPLETED\\nssid=TestNet\\n' ;;
  terminate) [ -e /tmp/wcs/supplicant ] || exit 1; rm /tmp/wcs/supplicant ;;
  -a) sh -c 'for a; do case $o in -a) s=$a ;; -P) p=$a ;; esac; o=$a; done
             echo $$ > "$p"
             while :; do
                 if [ -e /tmp/wcs/event ]; then e=$(cat /tmp/wcs/event); rm -f /tmp/wcs/event; "$s" wlan0 "$e"; fi
                 sleep 1
             done' wpa_cli "$@" </dev/null >/dev/null 2>&1 & ;;
esac""",
    'udhcpc': f"""for a; do case $o in -s) s=$a ;; esac; o=$a; done
env {LEASE} "$s" bound
sh -c 'for a; do case $o in -s) s=$a ;; -p) p=$a ;; esac; o=$a; done
       echo $$ > "$p"
       trap "env interface=wlan0 $s deconfig" USR2
       trap "env {LEASE} $s bound" USR1
       while :; do sleep 1; done' udhcpc "$@" </dev/null >/dev/null 2>&1 &""",
    # busybox ip has no -br (the device has ip-full): the listing wifi-client reads
    'ip': """if [ "$1 $2 $3 $4" = "-4 -br addr show" ]; then
  a=$(/sbin/ip -4 addr show dev "$5" | awk '$1 == "inet" { print $2; exit }')
  [ -z "$a" ] || echo "$5 UP $a"
  exit 0
fi
exec /sbin/ip "$@\"""",
}
PROBE = r'''
import errno, socket, struct, sys, threading, time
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
def connect(addr, port, timeout, ifname=''):
    """TCP: ok, timeout or the errno's name (ECONNREFUSED for a reject); ADDR%IFNAME for a link-local one."""
    s = socket.socket(family(addr), socket.SOCK_STREAM)
    s.settimeout(float(timeout))
    try:
        s.connect((addr, int(port), 0, socket.if_nametoindex(ifname)) if ifname else (addr, int(port)))
        print('ok')
    except socket.timeout:
        print('timeout')
    except OSError as e:
        print(errno.errorcode.get(e.errno, str(e.errno)))
def dns(addr, port, timeout):
    """UDP: a DNS query - answer, refused (an ICMP unreachable) or timeout."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(float(timeout))
    s.connect((addr, int(port)))
    s.send(b'\x12\x34\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00\x07openwrt\x03lan\x00\x00\x01\x00\x01')
    try:
        s.recv(512)
        print('answer')
    except ConnectionRefusedError:
        print('refused')
    except socket.timeout:
        print('timeout')
def tcp_raw(src, dst, flags):
    """One TCP segment with these flags, no connection behind it (from port 40000 to port 9999)."""
    def csum(b):
        if len(b) % 2:
            b += b'\0'
        s = sum(struct.unpack('!%dH' % (len(b) // 2), b))
        while s >> 16:
            s = (s & 0xffff) + (s >> 16)
        return ~s & 0xffff
    hdr = struct.pack('!HHIIBBHHH', 40000, 9999, 1, 0, 5 << 4, int(flags, 0), 64240, 0, 0)
    pseudo = socket.inet_aton(src) + socket.inet_aton(dst) + struct.pack('!BBH', 0, 6, len(hdr))
    hdr = hdr[:16] + struct.pack('!H', csum(pseudo + hdr)) + hdr[18:]
    socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_TCP).sendto(hdr, (dst, 0))
def router(ifname, mac, prefix, lifetime, interval):
    """A router's RAs on IFNAME for PREFIX/64 (autonomous), every INTERVAL seconds (0: never unsolicited) and to every
    RS, until killed."""
    import select
    pkt = struct.pack('!BBHBBHII', 134, 0, 0, 64, 0, int(lifetime), 0, 0)
    pkt += struct.pack('!BB', 1, 1) + bytes.fromhex(mac.replace(':', ''))
    pkt += struct.pack('!BBBBIII', 3, 4, 64, 0xc0, 86400, 14400, 0) + socket.inet_pton(socket.AF_INET6, prefix)
    s = socket.socket(socket.AF_INET6, socket.SOCK_RAW, socket.IPPROTO_ICMPV6)
    s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_HOPS, 255)
    s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_UNICAST_HOPS, 255)
    s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_LOOP, 0)   # (a router does not take its own RA)
    s.setsockopt(socket.SOL_SOCKET, 25, ifname.encode())   # SO_BINDTODEVICE
    index = socket.if_nametoindex(ifname)
    s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_JOIN_GROUP,
                 socket.inet_pton(socket.AF_INET6, 'ff02::2') + struct.pack('I', index))
    print('ready', flush=True)
    due = 0
    while True:
        if float(interval) > 0 and time.time() >= due:
            s.sendto(pkt, ('ff02::1', 0, 0, index))
            due = time.time() + float(interval)
        if select.select([s], [], [], 0.2)[0] and s.recv(1500)[:1] == b'\x85':
            s.sendto(pkt, ('ff02::1', 0, 0, index))
def mld(ifname, seconds):
    """An MLDv2 general query from IFNAME's link-local address (hop limit 1, Router Alert), and how many MLD reports
    (131, 143) arrive on IFNAME in the SECONDS after it."""
    s = socket.socket(socket.AF_INET6, socket.SOCK_RAW, socket.IPPROTO_ICMPV6)
    s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_HOPS, 1)
    s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_LOOP, 0)
    s.setsockopt(socket.IPPROTO_IPV6, 54, b'\x00\x00\x05\x02\x00\x00\x01\x00')   # IPV6_HOPOPTS: Router Alert
    s.setsockopt(socket.SOL_SOCKET, 25, ifname.encode())   # SO_BINDTODEVICE
    index = socket.if_nametoindex(ifname)
    p = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(0x86dd))
    p.bind((ifname, 0))
    p.settimeout(0.2)
    s.sendto(struct.pack('!BBHHH', 130, 0, 0, 1000, 0) + bytes(16) + struct.pack('!BBH', 2, 125, 0), ('ff02::1', 0, 0, index))
    end, n = time.time() + float(seconds), 0
    while time.time() < end:
        try:
            d = p.recv(2048)[14:]
        except socket.timeout:
            continue
        nh, off = d[6], 40
        while nh in (0, 43, 60) and off + 8 <= len(d):
            nh, off = d[off], off + (d[off + 1] + 1) * 8
        if nh == 58 and off < len(d) and d[off] in (131, 143):
            n += 1
    print(n)
def sniff(seconds):
    """The sources of the TCP segments to port 9999 seen on eth0, for SECONDS."""
    s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(0x0800))
    s.bind(('eth0', 0))
    s.settimeout(0.2)
    print('ready', flush=True)
    end = time.time() + float(seconds)
    while time.time() < end:
        try:
            d = s.recv(2048)[14:]
        except socket.timeout:
            continue
        if d[9] == 6 and struct.unpack('!H', d[(d[0] & 15) * 4 + 2:(d[0] & 15) * 4 + 4])[0] == 9999:
            print(socket.inet_ntoa(d[12:16]), flush=True)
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
    text = re.sub(r'\n\tset mu300_wifi_client_deny6? \{\n.*?\n\t\}', '', normal(ruleset), flags=re.S)
    return '\n'.join(line for line in text.splitlines() if 'ubus:wifi-client' not in line)


def without_wlan0(ruleset):
    """The ruleset as it would be without wlan0 in the wan zone: out of every device set it is in."""
    def drop(m):
        items = [i for i in m[1].split(', ') if i != '"wlan0"']
        return items[0] if len(items) == 1 else '{ ' + ', '.join(items) + ' }'
    return re.sub(r'\{ ((?:[^{}]*, )?"wlan0"(?:, [^{}]*)?) \}', drop, normal(ruleset))


@unittest.skipUnless(IMAGE, 'MU300_ROUTE_TEST_IMAGE (an OpenWrt image native to this host) not set')
@unittest.skipUnless(DEVICE_UCODE, 'MU300_DEVICE_ROOT (an extracted MU300 root: ucode with rtnl) and qemu-user\'s aarch64 '
                     'binfmt needed: the image\'s ucode has no rtnl module')
@requires('root', 'linux', 'docker', 'ip', 'nsenter', 'busybox', why='namespaces around an OpenWrt container')
class InternetOnly(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='wifi-share-'))
        self.name = 'wifi-share-' + uuid.uuid4().hex[:10]
        self.ns = {k: f'{self.name}-{k}' for k in 'LWCG'}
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
        (self.tmp / 'busybox-bin').mkdir()
        (self.tmp / 'busybox-bin' / 'od').symlink_to('../bin/busybox')
        (self.tmp / 'mu300-uplink-share').write_text(DEVICE_PROGRAM.format('/usr/libexec/mu300-uplink-share.uc'))
        (self.tmp / 'mu300-uplink-share').chmod(0o755)

    def device_mounts(self):
        """The device's ucode, its libraries and modules, for the module's programs (see DEVICE_PROGRAM)."""
        return [a for src, dest in (('lib', 'lib'), ('usr/lib', 'usr/lib'), ('usr/bin/ucode', 'usr/bin/ucode'))
                for a in ('-v', f'{Path(DEVICE_ROOT, src)}:/opt/device/{dest}:ro')]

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

    def probe(self, ns, kind, *args):
        """PROBE's function KIND with ARGS, in namespace NS."""
        return run('ip', 'netns', 'exec', self.ns[ns], sys.executable, self.tmp / 'probe.py', kind, *args,
                   timeout=30).stdout.strip()

    def serve(self, ns, *addrs, name=None):
        log = self.tmp / f'{name or ns}.log'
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

    def connects(self, ns, addr, want, what, port=PORT, kind='connect'):
        """A connection from NS to ADDR ends as WANT (TCP: ok, timeout, ECONNREFUSED for a reject; kind dns, a UDP
        query: answer, refused, timeout); on a failure the device's addresses, routes and live ruleset go with it."""
        got = self.probe(ns, kind, addr, port, 2)
        if got != want:
            self.fail(f'{what}: {got}, not {want}\n' + self.state())

    def state(self):
        """The device's addresses, routes, neighbours and live ruleset, and the namespaces' IPv6 routes and neighbours."""
        around = ''.join(f'--- {k}\n' + run('ip', '-n', ns, '-6', 'route', check=False).stdout +
                         run('ip', '-n', ns, '-6', 'neigh', check=False).stdout for k, ns in self.ns.items())
        return around + self.dexec('ip addr; ip route; ip -6 route; ip -6 neigh; nft list ruleset', check=False)

    def hotspot_client(self):
        """W as a client of the hotspot: wlan0 a port of br-lan (as netifd puts the access point)."""
        self.dexec('ip link set wlan0 master br-lan && ip link set wlan0 up')
        self.nsip('W', 'addr', 'flush', 'dev', 'eth0')
        self.nsip('W', 'addr', 'flush', 'dev', 'lo', 'scope', 'global')
        self.nsip('W', 'addr', 'add', '192.168.77.60/24', 'dev', 'eth0')
        self.nsip('W', 'route', 'replace', 'default', 'via', '192.168.77.1')

    def lock_holders(self):
        """The processes that have wifi-client's lock open (but the IPv6 daemon, which takes it for a moment)."""
        return self.dexec('for p in /proc/[0-9]*; do ls -l $p/fd 2>/dev/null | grep -q mu300-wifi-client.lock && '
                          'tr "\\0" " " < $p/cmdline && echo; done | grep -v " watch wifi-client "; true').strip()

    def dhcp_clients(self):
        """The pids of the udhcpc processes on wifi-client's pid file (any command line with udhcpc and that file, not
        only the form wifi-client looks for), and the pid the file names."""
        procs = self.dexec("for p in /proc/[0-9]*; do tr '\\000' ' ' < $p/cmdline 2>/dev/null | "
                           "grep -q 'udhcpc .*/run/mu300-wifi-client[.]dhcp[.]pid' && echo ${p#/proc/}; done; true")
        return procs.split(), self.dexec('cat /run/mu300-wifi-client.dhcp.pid 2>/dev/null; true').split()

    def one_dhcp_client(self, what):
        """Joined: one udhcpc, the one the pid file names (leaving, the join's own included, ended the one before)."""
        procs, pidfile = self.dhcp_clients()
        self.assertEqual((len(procs), procs), (1, pidfile), f'{what}: wifi-client\'s udhcpc processes, and its pid file\'s')

    def ndp_relay(self, when):
        """odhcpd's NDP relay as the device's kernel has it, printed for the review of an odhcpd upgrade: the proxied
        neighbours and mobile data's routes (sipa_eth0, the relay master's device)."""
        state = '\n'.join(run('nsenter', '-t', self.pid, '-n', 'ip', '-6', *args).stdout.strip() or '(none)'
                          for args in (('neigh', 'show', 'proxy'), ('route', 'show', 'dev', 'sipa_eth0')))
        version = self.dexec('sed -n "/^P:odhcpd-ipv6only$/{n;s/^V://p}" /lib/apk/db/installed', check=False).strip()
        print(f'\n  NDP relay (odhcpd-ipv6only {version}), {when}:\n' + '\n'.join('    ' + l for l in state.splitlines()),
              file=sys.stderr)
        return state

    def daemon(self):
        """Whether the IPv6 daemon runs (procd's instance)."""
        return '"running": true' in self.dexec('ubus call service list \'{"name":"mu300-wifi-client"}\'', check=False)

    def wlan0_routes6(self):
        """wlan0's IPv6 routes but the link-local ones: what the network gave it."""
        return [l for l in self.dexec('ip -6 route show dev wlan0', check=False).splitlines() if not l.startswith('fe80:')]

    def wlan0_default6(self):
        return self.dexec('ip -6 route show default dev wlan0', check=False).strip()

    def ra(self, ns, prefix, interval):
        """NS sends RAs for PREFIX/64 on its eth0 every INTERVAL seconds (0: only to an RS): a router with IPv6."""
        mac = run('ip', '-n', self.ns[ns], '-br', 'link', 'show', 'eth0').stdout.split()[2]
        p = subprocess.Popen(['ip', 'netns', 'exec', self.ns[ns], sys.executable, self.tmp / 'probe.py', 'router', 'eth0',
                              mac, prefix, '1800', str(interval)], stdout=subprocess.PIPE, text=True)
        self.servers.append(p)
        self.assertEqual(p.stdout.readline().strip(), 'ready')
        return p

    def lan6_default(self):
        """The LAN client's IPv6 default route (learned from the RA the device relays)."""
        return run('ip', '-n', self.ns['L'], '-6', 'route', 'show', 'default').stdout.strip()

    def wlan0_v6(self):
        """wlan0's global, usable IPv6 address."""
        out = self.dexec("ip -6 addr show dev wlan0 scope global | grep inet6 | grep -v tentative; true")
        return out.split()[1].split('/')[0] if out.strip() else ''

    def dhcp_config(self):
        return self.dexec('md5sum /etc/config/dhcp; uci changes dhcp')

    def wlan0_address(self):
        return self.dexec("ip -4 -o addr show dev wlan0 | awk '{ print $4 }'").strip()

    def firewall(self, script):
        """A change to the firewall configuration, applied as LuCI applies one (fw4 reload; the include's job takes the
        output it is given along)."""
        self.dexec(script + '; uci commit firewall; fw4 -q reload >/dev/null 2>&1')

    def stop_router(self):
        router = self.servers.pop(next(i for i, p in enumerate(self.servers) if 'router' in p.args and self.ns['W'] in p.args))
        router.kill()
        router.wait()

    def leaves(self, flags):
        """The sources a TCP segment with FLAGS from the LAN client to the internet has on the joined network."""
        sniffer = subprocess.Popen(['ip', 'netns', 'exec', self.ns['W'], sys.executable, self.tmp / 'probe.py',
                                    'sniff', '3'], stdout=subprocess.PIPE, text=True)
        self.assertEqual(sniffer.stdout.readline().strip(), 'ready')
        self.probe('L', 'tcp_raw', '192.168.77.50', '203.0.113.9', flags)
        out, _ = sniffer.communicate(timeout=20)
        return out.split()

    # ------------------------------------------------------------------------------------------------- the test
    def test_internet_only(self):
        run('docker', 'create', '--name', self.name, '--network', 'none', '--cap-add', 'NET_ADMIN', '--cap-add',
            'NET_RAW', '--security-opt', 'systempaths=unconfined', '--platform', PLATFORM,
            '-v', f'{self.tmp / "stub"}:/stub:ro',
            '-v', f'{BIN / "wifi-client"}:/opt/mu300/bin/wifi-client:ro',
            '-v', f'{MODULE}:/usr/share/ucode/mu300/uplink-share.uc:ro',
            '-v', f'{CLI}:/usr/libexec/mu300-uplink-share.uc:ro',
            '-v', f'{self.tmp / "mu300-uplink-share"}:/usr/libexec/mu300-uplink-share:ro', *self.device_mounts(),
            *(a for name in DEVICE for a in ('-v', f'{self.tmp / "device" / name}:/opt/mu300/{name}:ro')),
            '-v', f'{os.path.realpath(shutil.which("busybox"))}:/opt/mu300/bin/busybox:ro',
            '-v', f'{self.tmp / "busybox-bin"}:/opt/mu300/busybox-bin:ro', IMAGE, '/sbin/init')
        run('docker', 'cp', self.tmp / 'network', f'{self.name}:/etc/config/network')
        # our fw4, as build-rootfs.sh stages it
        spec = importlib.util.spec_from_file_location('flow_stage', TOP / 'tools/stage-flow-offload.py')
        flow = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(flow)
        run('docker', 'cp', f'{self.name}:/usr/share/ucode/fw4.uc', self.tmp / 'fw4.uc')
        fw4 = self.tmp / 'fw4.uc'
        fw4.write_text(flow.transform(fw4.read_text(encoding='utf-8')), encoding='utf-8')
        run('docker', 'cp', fw4, f'{self.name}:/usr/share/ucode/fw4.uc')
        # the shipped first boot: 90-mu300, and then the test's bearer and guest network
        run('docker', 'cp', DEFAULTS, f'{self.name}:/etc/uci-defaults/90-mu300')
        run('docker', 'cp', self.tmp / '91-test-bearer', f'{self.name}:/etc/uci-defaults/91-test-bearer')
        run('docker', 'start', self.name)
        self.pid = run('docker', 'inspect', '-f', '{{.State.Pid}}', self.name).stdout.strip()
        for k, ns in self.ns.items():
            run('ip', 'netns', 'add', ns)
            self.nsip(k, 'link', 'set', 'lo', 'up')
        # the networks' routers are routers to their own kernels too: their neighbour advertisements say so, as a real
        # router's do (a host's tell the device's kernel that the router became a host)
        for k in 'CW':
            run('ip', 'netns', 'exec', self.ns[k], 'sysctl', '-qw', 'net.ipv6.conf.all.forwarding=1')
        # (usb0 with the lowest address: the kernel gives a bridge its lowest port's address unless it was set, and
        # this netifd does not set it - a random wlan0 below usb0 would move br-lan's address in and out with it and
        # leave the LAN client's ARP entry pointing at nothing)
        for dev, k, mac in (('usb0', 'L', '02:00:00:00:77:01'), ('wlan0', 'W', '02:00:00:00:77:02'),
                            ('sipa_eth0', 'C', '02:00:00:00:77:03'), ('gst0', 'G', '02:00:00:00:77:04')):
            run('ip', 'link', 'add', dev, 'netns', self.pid, 'address', mac, 'type', 'veth', 'peer', 'name', 'eth0',
                'netns', self.ns[k])
            self.nsip(k, 'link', 'set', 'eth0', 'up')
        # what OpenWrt's sysctl.d sets, which a container's read-only /proc/sys does not let it
        run('nsenter', '-t', self.pid, '-n', 'sysctl', '-qw', 'net.ipv4.ip_forward=1', 'net.ipv6.conf.all.forwarding=1')
        self.nsip('L', 'addr', 'add', '192.168.77.50/24', 'dev', 'eth0')
        self.nsip('L', 'route', 'add', 'default', 'via', '192.168.77.1')
        self.nsip('L', '-6', 'addr', 'add', 'fd66:1126:7956::50/64', 'dev', 'eth0', 'nodad')
        self.nsip('G', 'addr', 'add', '192.168.88.50/24', 'dev', 'eth0')
        self.nsip('G', 'route', 'add', 'default', 'via', '192.168.88.1')
        self.nsip('C', 'addr', 'add', '192.0.2.1/24', 'dev', 'eth0')
        self.nsip('C', 'addr', 'add', '203.0.113.9/32', 'dev', 'lo')
        self.nsip('C', '-6', 'addr', 'add', '2001:db8:c::1/64', 'dev', 'eth0', 'nodad')
        self.nsip('C', '-6', 'addr', 'add', '2a0e:99::9/128', 'dev', 'lo')
        self.wait('procd, netifd and fw4 with the LAN, the guest network and mobile data',
                  lambda: 'sipa_eth0' in self.dexec('nft list chain inet fw4 srcnat 2>/dev/null', check=False)
                  and all(d in self.dexec('nft list chain inet fw4 forward 2>/dev/null', check=False)
                          for d in ('br-lan', 'gst0')))
        flowtable = 'yes' in self.dexec('nft add table inet probe && nft add flowtable inet probe ft "{ hook ingress '
                                        'priority 0; devices = { lo }; }" 2>/dev/null && echo yes; '
                                        'nft delete table inet probe 2>/dev/null; true')
        if flowtable:
            self.firewall("uci set firewall.@defaults[0].flow_offloading='1'; "
                          "uci set firewall.@defaults[0].flow_offloading_hw='0'")
        print(f'\n  software flow offloading: {"on, as on the device" if flowtable else "off (no flowtables in this kernel)"}',
              file=sys.stderr)
        # the shipped metrics: mobile data's wan at 100 (90-mu300), behind the Wi-Fi's 50
        self.assertEqual(self.dexec('uci get network.wan.metric').strip(), '100')
        # mobile data's IPv6: the carrier's RA on the bearer (accept_ra 2, as mu300cell sets it), relayed to the LAN
        run('nsenter', '-t', self.pid, '-n', 'sysctl', '-qw', 'net.ipv6.conf.sipa_eth0.accept_ra=2')
        self.ra('C', '2001:db8:c::', 300)
        self.wait('the LAN\'s IPv6 default route, from the carrier\'s RA', lambda: self.lan6_default() != '', 30)
        # and what ndp-learn (mu300-ndp) keeps on the device: the carrier's /64 routed to br-lan, where the LAN's clients
        # have their addresses from it (the bearer's own on-link route would take the answers to them to the modem)
        self.device_ip('-6', 'route', 'replace', '2001:db8:c::/64', 'dev', 'br-lan', 'metric', '128')
        dhcp = self.dhcp_config()
        self.assertEqual(self.dexec('PATH=$PATH:/opt/mu300/busybox-bin; printf A | od -An -tx1').split(), ['41'],
                         'od from /opt/mu300/busybox-bin (the host\'s busybox must be a static one)')
        mobile = self.serve('C', '203.0.113.9')
        mobile6 = self.serve('C', '2a0e:99::9', name='C6')

        # ---- the hotspot, wifi-client never used
        self.hotspot_client()
        before = self.ruleset()
        self.assertNotIn('wlan0', before)
        self.connects('W', '192.168.77.1', 'ok', 'a hotspot client to the device (SSH)', port=22)
        self.connects('W', '203.0.113.9', 'ok', 'a hotspot client to the internet')
        self.connects('L', '203.0.113.9', 'ok', 'a LAN client to the internet')
        self.assertEqual(self.seen(mobile), ['203.0.113.9 192.0.2.2'] * 2, 'through mobile data, NATed')
        # (the LAN client's addresses from the relayed RA settle first: DAD)
        self.wait('a LAN client to the internet over IPv6', lambda: self.probe('L', 'connect', '2a0e:99::9', PORT, 2) == 'ok',
                  20)
        self.assertTrue(self.seen(mobile6)[-1].startswith('2a0e:99::9 2001:db8:c::'), 'over IPv6 through mobile data')
        self.ndp_relay('the LAN over IPv6 through mobile data')

        # ---- joined: W is the other network now, with the internet and private hosts behind its router
        self.dexec('ip link set wlan0 nomaster')
        self.nsip('W', 'route', 'flush', 'dev', 'eth0')
        self.nsip('W', 'addr', 'flush', 'dev', 'eth0')
        for a in ('198.51.100.1/24', '198.51.100.7/24'):
            self.nsip('W', 'addr', 'add', a, 'dev', 'eth0')
        for a in ('203.0.113.9/32', '10.0.0.9/32', '192.168.1.9/32'):
            self.nsip('W', 'addr', 'add', a, 'dev', 'lo')
        self.nsip('W', '-6', 'addr', 'add', '2a0e:5::1/64', 'dev', 'eth0', 'nodad')
        for a in ('2a0e:99::9/128', 'fd00:5::9/128', '2001:db8:99::9/128'):
            self.nsip('W', '-6', 'addr', 'add', a, 'dev', 'lo')
        # (the flushes took W's own link-local address too)
        self.nsip('W', '-6', 'addr', 'add', 'fe80::5:1/64', 'dev', 'eth0', 'nodad')
        self.nsip('W', 'route', 'add', '192.168.77.0/24', 'via', '198.51.100.61')
        self.nsip('W', 'route', 'add', '192.168.88.0/24', 'via', '198.51.100.61')
        wnet = self.serve('W', '203.0.113.9', '198.51.100.1', '198.51.100.7', '10.0.0.9', '192.168.1.9', '2a0e:5::1',
                          'fd00:5::9', '2001:db8:99::9')
        wnet6 = self.serve('W', '2a0e:99::9', name='W6')
        lan = self.serve('L', '192.168.77.50', 'fd66:1126:7956::50')
        self.dexec('mkdir -p /tmp/wcs')
        # through a pipe, as the toolkit runs it: the include's job holds the output it was given for 40 s, and none of
        # it may be the caller's (docker exec itself does not wait for it)
        began = time.monotonic()
        out = self.dexec('set -o pipefail; env PATH=/stub:/usr/sbin:/usr/bin:/sbin:/bin /opt/mu300/bin/wifi-client '
                         'connect TestNet password1 2>&1 | cat; echo "rc=$?"')
        self.assertLess(time.monotonic() - began, 30, 'the caller kept waiting by a job of fw4\'s include')
        self.assertIn('rc=0', out, out)
        self.assertIn('sharing     the USB clients reach the internet through it, nothing else on that network', out)
        self.assertTrue(self.daemon(), 'the IPv6 daemon (procd\'s instance) runs while joined')
        # the name as the supplicant reads it, in hex (od from /opt/mu300/busybox-bin, as on the device)
        self.assertIn('\tssid=546573744e6574\n', self.dexec('cat /tmp/wcs/used'))
        # nothing fw4 ran (the include's job) keeps the lock
        self.assertEqual(self.lock_holders(), '', 'wifi-client\'s lock held after connect')
        self.one_dhcp_client('joined')

        # ---- no IPv6 on that network: after its 10 s, the LAN's IPv6 default route is withdrawn at once (nothing
        # committed), and the LAN's clients use IPv4 through the Wi-Fi instead of IPv6 through the SIM
        self.assertNotEqual(self.lan6_default(), '', 'withdrawn before its time was over')
        self.wait('the LAN\'s IPv6 default route withdrawn', lambda: self.lan6_default() == '', 30)
        paused = self.dhcp_config()
        self.assertEqual(paused.split()[0], dhcp.split()[0], '/etc/config/dhcp changed')
        self.assertIn("dhcp.lan.ra='server'", paused)
        self.assertIn("dhcp.lan.ra_lifetime='0'", paused)
        self.assertIn('ipv6        none on that network: paused', self.wifi_client('status').stdout)
        self.assertEqual(self.probe('L', 'connect', '2a0e:99::9', PORT, 2), 'ENETUNREACH', 'paused: the LAN over IPv6')
        mobile_was = len(self.seen(mobile))
        self.connects('L', '203.0.113.9', 'ok', 'paused: the LAN to the internet over IPv4, through the Wi-Fi')
        self.assertEqual((self.seen(wnet)[-1], len(self.seen(mobile))), ('203.0.113.9 198.51.100.61', mobile_was))

        # ---- the network offers IPv6 (its RA): wlan0 takes an address and a default route, the LAN's IPv6 is back and
        # goes through the Wi-Fi
        self.ra('W', '2a0e:5::', 1)
        self.wait('wlan0\'s IPv6 from the network\'s RA', lambda: self.wlan0_v6().startswith('2a0e:5::'), 20)
        self.wait('the LAN\'s IPv6 given back', lambda: self.lan6_default() != '', 20)
        self.wait('IPv6 shared', lambda: 'the USB clients use it for IPv6 too' in self.wifi_client('status').stdout, 20)
        self.assertEqual(self.dhcp_config(), dhcp, 'dhcp as it was')
        wlan0_v6 = self.wlan0_v6()
        self.assertIn('default via fe80::5:1 dev wlan0', self.dexec('ip -6 route show default'))
        self.assertIn('metric 50 ', self.wlan0_default6() + ' ', 'wlan0\'s IPv6 default at the Wi-Fi\'s metric')
        # the network's MLD queries are answered (fw4's Allow-MLD comes after the rules, and MLD is not tracked)
        self.assertNotEqual(self.probe('W', 'mld', 'eth0', 3), '0', 'no MLD report for the network\'s query')
        # IPv6 from that network into the LAN (neighbour discovery is let in now: no static entries needed)
        self.nsip('W', '-6', 'route', 'add', 'fd66:1126:7956::/64', 'via', wlan0_v6, 'dev', 'eth0')
        joined = self.ruleset()
        self.assertEqual(joined.count('ubus:wifi-client'), 6)
        self.assertIn('2a0e:5::/64', joined)
        self.assertIn('wlan0', self.dexec('uci get firewall.@zone[1].device').split())
        self.assertEqual(without_wlan0(without_sharing(joined)), normal(before),
                         'wlan0 in the wan zone and wifi-client\'s rules were added, nothing else')
        # the wan zone's MSS clamping (mtu_fix) covers wlan0 too (the original clamps it in its own table)
        self.assertTrue([line for line in joined.splitlines() if '"wlan0"' in line and 'maxseg size set rt mtu' in line],
                        'no MSS clamping on wlan0')
        lla = self.dexec("ip -6 addr show dev wlan0 scope link | awk '$1 == \"inet6\" { sub(/\\/.*/, \"\", $2); print $2 }'").strip()
        self.assertTrue(lla.startswith('fe80:'), lla)

        def joined_checks(label):
            lan_was, wnet_was, mobile_was = len(self.seen(lan)), len(self.seen(wnet)), len(self.seen(mobile))
            self.connects('L', '203.0.113.9', 'ok', f'{label}: the LAN to the internet through the Wi-Fi')
            self.assertEqual(self.seen(wnet)[-1], '203.0.113.9 198.51.100.61', f'{label}: NATed to wlan0\'s address')
            self.connects('G', '203.0.113.9', 'ok', f'{label}: the guest network to the internet through the Wi-Fi')
            self.assertEqual(self.seen(wnet)[-1], '203.0.113.9 198.51.100.61', f'{label}: the guest NATed too')
            self.assertEqual(len(self.seen(mobile)), mobile_was, f'{label}: mobile data\'s IPv4 idle while the Wi-Fi is up')
            # IPv6 through the Wi-Fi too, NATed to wlan0's address there (masq6)
            mobile6_was = len(self.seen(mobile6))
            self.connects('L', '2a0e:99::9', 'ok', f'{label}: the LAN to the internet over IPv6 through the Wi-Fi')
            self.assertEqual(self.seen(wnet6)[-1], f'2a0e:99::9 {wlan0_v6}', f'{label}: NAT66 to wlan0\'s address')
            self.assertEqual(len(self.seen(mobile6)), mobile6_was, f'{label}: mobile data\'s IPv6 idle')
            # its router and another host on its subnet (a public range: only the subnet rule stops them), private
            # hosts behind it, and IPv6; for the LAN and for the guest
            # and over IPv6 its own prefix, a ULA host behind it and a documentation address
            for a in ('198.51.100.1', '198.51.100.7', '10.0.0.9', '192.168.1.9', '2a0e:5::1', 'fd00:5::9', '2001:db8:99::9'):
                self.connects('L', a, 'ECONNREFUSED', f'{label}: the LAN to {a}')
            for a in ('198.51.100.1', '10.0.0.9'):
                self.connects('G', a, 'ECONNREFUSED', f'{label}: the guest to {a}')
            self.connects('W', '198.51.100.61', 'ECONNREFUSED', f'{label}: the network to the device\'s SSH', port=22)
            self.connects('W', '198.51.100.61', 'ECONNREFUSED', f'{label}: the network to the device\'s DNS', port=53)
            self.connects('W', '198.51.100.61', 'refused', f'{label}: the network to the device\'s DNS over UDP', port=53,
                          kind='dns')
            self.connects('W', '192.168.77.1', 'ECONNREFUSED', f'{label}: the network to the LAN address\'s SSH', port=22)
            self.connects('W', wlan0_v6, 'ECONNREFUSED', f'{label}: the network to the device\'s SSH over IPv6', port=22)
            got = self.probe('W', 'connect', lla, 22, 2, 'eth0')
            self.assertNotEqual(got, 'ok', f'{label}: the network to the device\'s SSH over IPv6 link-local')
            self.connects('W', '192.168.77.50', 'timeout', f'{label}: the network to the LAN client')
            self.connects('W', 'fd66:1126:7956::50', 'timeout', f'{label}: the network to the LAN client over IPv6')
            self.connects('W', '192.168.88.50', 'timeout', f'{label}: the network to the guest')
            self.assertEqual(self.seen(lan)[lan_was:], [], f'{label}: nothing reached the LAN client')
            self.assertEqual([s for s in self.seen(wnet)[wnet_was:] if not s.startswith('203.0.113.9 ')], [],
                             f'{label}: nothing on that network was reached')

        joined_checks('joined')
        # another /64 of the same site behind its router, which the network does not advertise (no RIO; this kernel
        # takes none anyway): over IPv6 only what is advertised is denied, so it is reached - recorded as it is
        self.nsip('W', '-6', 'addr', 'add', '2a0e:5:0:1::9/128', 'dev', 'lo')
        self.serve('W', '2a0e:5:0:1::9', name='W-other64')
        self.connects('L', '2a0e:5:0:1::9', 'ok', 'the site\'s other /64, not advertised: reached (only advertised prefixes '
                      'are denied over IPv6)')
        # the zones opened to mobile data, and a rule letting SSH in from wan: the rules do not lean on them
        self.dexec('cp /etc/config/firewall /tmp/firewall.joined')
        self.firewall("uci set firewall.@defaults[0].input='ACCEPT'; uci set firewall.@defaults[0].forward='ACCEPT'; "
                      "uci set firewall.@zone[1].input='ACCEPT'; uci set firewall.@zone[1].forward='ACCEPT'; "
                      "r=$(uci add firewall rule); uci set firewall.$r.src='wan'; uci set firewall.$r.proto='tcp'; "
                      "uci set firewall.$r.dest_port='22'; uci set firewall.$r.target='ACCEPT'")
        joined_checks('zones opened')
        # the control: without wifi-client's rules the same connections get through
        self.dexec('ubus call service delete \'{"name":"wifi-client"}\'; fw4 -q reload >/dev/null 2>&1')
        self.assertEqual(self.ruleset().count('ubus:wifi-client'), 0)
        self.connects('W', '198.51.100.61', 'ok', 'control: the network to the device\'s SSH', port=22)
        self.assertEqual(self.probe('W', 'connect', lla, 22, 2, 'eth0'), 'ok',
                         'control: the network to the device\'s SSH over IPv6 link-local')
        self.connects('W', '192.168.77.50', 'ok', 'control: the network to the LAN client')
        self.connects('W', 'fd66:1126:7956::50', 'ok', 'control: the network to the LAN client over IPv6')
        self.assertEqual(self.seen(lan), ['192.168.77.50 198.51.100.1', 'fd66:1126:7956::50 2a0e:5::1'])
        self.dexec('cp /tmp/firewall.joined /etc/config/firewall; fw4 -q reload >/dev/null 2>&1')
        r = self.wifi_client('connect', 'TestNet', 'password1')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.one_dhcp_client('joined again')

        # ---- the user's own policy over the Wi-Fi, as over mobile data: lan->wan forwarding off (a kill switch), one
        # host blocked (as LuCI writes it); and fw4's own check before the NAT
        self.connects('L', '203.0.113.9', 'ok', 'joined again: the LAN to the internet')
        self.firewall("uci set firewall.@forwarding[0].enabled='0'")
        self.connects('L', '203.0.113.9', 'ECONNREFUSED', 'lan->wan forwarding off: the LAN to the internet')
        self.connects('G', '203.0.113.9', 'ok', 'lan->wan forwarding off: the guest to the internet')
        self.dexec('cp /tmp/firewall.joined /etc/config/firewall')
        self.firewall("r=$(uci add firewall rule); uci set firewall.$r.name='block-host'; uci set firewall.$r.src='lan'; "
                      "uci set firewall.$r.dest='wan'; uci set firewall.$r.src_ip='192.168.77.50'; "
                      "uci set firewall.$r.proto='all'; uci set firewall.$r.target='REJECT'")
        self.connects('L', '203.0.113.9', 'ECONNREFUSED', 'one host blocked: the LAN client to the internet')
        self.dexec('cp /tmp/firewall.joined /etc/config/firewall; fw4 -q reload >/dev/null 2>&1')
        self.assertEqual(self.leaves('0x02'), ['198.51.100.61'], 'a SYN, NATed (the sniffer works)')
        for what, flags in (('SYN+FIN', '0x03'), ('a FIN with no flow', '0x01')):
            self.assertNotIn('192.168.77.50', self.leaves(flags), f'{what}: left with the LAN client\'s address')

        # ---- the user prefers mobile data (wan's metric below the Wi-Fi's): IPv4 and the LAN's IPv6 go through it,
        # the LAN's IPv6 not paused, wlan0's IPv6 default route behind the bearer's; and back to the Wi-Fi. (Mobile data's
        # default route at 10, as netifd installs it for that metric: a reload would set the static stand-in of the
        # bearer up again, without the RA state mu300cell keeps on the device.)
        self.wait('IPv6 shared before', lambda: 'the USB clients use it for IPv6 too' in self.wifi_client('status').stdout)
        self.device_ip('route', 'add', 'default', 'via', '192.0.2.1', 'dev', 'sipa_eth0', 'metric', '10')
        self.wait('mobile data preferred', lambda: 'mobile data carries IPv4' in self.wifi_client('status').stdout, 30)
        self.wait('wlan0\'s IPv6 default behind the bearer\'s', lambda: 'metric 8192' in self.wlan0_default6(), 30)
        mobile_was, mobile6_was = len(self.seen(mobile)), len(self.seen(mobile6))
        self.connects('L', '203.0.113.9', 'ok', 'mobile data preferred: the LAN to the internet')
        self.assertEqual(len(self.seen(mobile)), mobile_was + 1, 'mobile data preferred: IPv4 through it')
        self.assertNotEqual(self.lan6_default(), '', 'mobile data preferred: the LAN\'s IPv6 not paused')
        self.connects('L', '2a0e:99::9', 'ok', 'mobile data preferred: the LAN to the internet over IPv6')
        self.assertEqual(len(self.seen(mobile6)), mobile6_was + 1, 'mobile data preferred: the LAN\'s IPv6 through it')
        self.assertEqual(self.dhcp_config(), dhcp, 'mobile data preferred: dhcp as it was')
        self.device_ip('route', 'del', 'default', 'via', '192.0.2.1', 'dev', 'sipa_eth0', 'metric', '10')
        self.wait('back to the Wi-Fi', lambda: 'metric 50' in self.wlan0_default6() and
                  'the USB clients use it for IPv6 too' in self.wifi_client('status').stdout, 30)
        self.connects('L', '2a0e:99::9', 'ok', 'back to the Wi-Fi: the LAN over IPv6')
        self.assertEqual(self.seen(wnet6)[-1], f'2a0e:99::9 {self.wlan0_v6()}', 'back to the Wi-Fi: IPv6 through it')

        # ---- the link lost (out of range: no RAs either): the addresses go - the RA's on-link prefix route too - and
        # mobile data carries the LAN; and back, with a router that answers only a solicitation
        mobile_was, mobile6_was = len(self.seen(mobile)), len(self.seen(mobile6))
        self.stop_router()
        self.dexec('echo DISCONNECTED > /tmp/wcs/event')
        self.wait('wlan0 without its addresses once the link is lost',
                  lambda: self.wlan0_address() == '' and self.wlan0_v6() == '' and self.wlan0_routes6() == [], 15)
        self.connects('L', '203.0.113.9', 'ok', 'the link lost: the LAN to the internet')
        self.assertEqual(self.seen(mobile)[mobile_was:], ['203.0.113.9 192.0.2.2'], 'the link lost: through mobile data')
        self.connects('L', '2a0e:99::9', 'ok', 'the link lost: the LAN to the internet over IPv6')
        self.assertEqual(len(self.seen(mobile6)), mobile6_was + 1, 'the link lost: IPv6 through mobile data')
        self.assertEqual(self.ruleset().count('ubus:wifi-client'), 6, 'the link lost: the rules stay')
        self.ra('W', '2a0e:5::', 0)
        self.dexec('echo CONNECTED > /tmp/wcs/event')
        self.wait('wlan0 with an address once the link is back', lambda: self.wlan0_address() == '198.51.100.61/24', 15)
        # (the kernel solicits an RA only when a link first comes up: this one is asked for)
        self.wait('and its IPv6 within its time, from a router that answers only a solicitation',
                  lambda: self.wlan0_v6() == wlan0_v6, 10)
        self.assertNotIn("dhcp.lan.ra='server'", self.dhcp_config(), 'the LAN\'s IPv6 paused meanwhile')
        self.connects('L', '203.0.113.9', 'ok', 'the link back: the LAN to the internet')
        self.assertEqual(self.seen(wnet)[-1], '203.0.113.9 198.51.100.61', 'the link back: through the Wi-Fi again')
        self.wait('IPv6 shared again', lambda: 'the USB clients use it for IPv6 too' in self.wifi_client('status').stdout)
        self.connects('L', '2a0e:99::9', 'ok', 'the link back: the LAN to the internet over IPv6')
        self.assertEqual(self.seen(wnet6)[-1], f'2a0e:99::9 {wlan0_v6}', 'the link back: IPv6 through the Wi-Fi again')
        self.assertIn('sharing     the USB clients reach the internet through it', self.wifi_client('status').stdout)
        self.one_dhcp_client('the link back')

        # ---- a second join in the same boot, as at boot: no firewall loaded yet (S15, before the firewall's own S19),
        # so wifi-client starts it; the network's IPv6 at once (the router answers only a solicitation)
        self.dexec('/etc/init.d/firewall stop')
        self.assertEqual(self.dexec('nft list tables'), '')
        r = self.wifi_client('connect', 'TestNet', 'password1')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.one_dhcp_client('the second join')
        self.wait('IPv6 shared at the second join, within its time',
                  lambda: 'the USB clients use it for IPv6 too' in self.wifi_client('status').stdout, 10)
        joined = self.ruleset()
        self.assertEqual(joined.count('ubus:wifi-client'), 6)
        self.connects('L', '203.0.113.9', 'ok', 'joined at boot: the LAN to the internet')
        self.connects('L', '198.51.100.1', 'ECONNREFUSED', 'joined at boot: the LAN to its router')
        self.connects('W', '198.51.100.61', 'ECONNREFUSED', 'joined at boot: the network to SSH', port=22)

        # ---- disconnect: the ruleset as before (wlan0 left in the wan zone), the hotspot and mobile data as before
        self.stop_router()
        r = self.wifi_client('disconnect')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(run('nsenter', '-t', self.pid, '-n', 'ip', '-4', '-o', 'addr', 'show', 'dev', 'wlan0').stdout +
                         run('nsenter', '-t', self.pid, '-n', 'ip', '-4', 'route', 'show', 'dev', 'wlan0').stdout +
                         run('nsenter', '-t', self.pid, '-n', 'ip', '-6', 'addr', 'show', 'dev', 'wlan0', 'scope',
                             'global').stdout + '\n'.join(self.wlan0_routes6()),
                         '', 'no address or route of the network left on wlan0 (its on-link prefix route included)')
        self.assertFalse(self.daemon(), 'the IPv6 daemon gone')
        self.assertEqual(self.dhcp_config(), dhcp, 'dhcp as it was')
        mobile6_was = len(self.seen(mobile6))
        self.connects('L', '2a0e:99::9', 'ok', 'after: the LAN to the internet over IPv6')
        self.assertEqual(len(self.seen(mobile6)), mobile6_was + 1, 'after: IPv6 through mobile data again')
        self.assertEqual(self.lock_holders(), '', 'wifi-client\'s lock held after disconnect')
        self.assertEqual(self.dhcp_clients(), ([], []), 'wifi-client\'s udhcpc (and its pid file) after disconnect')
        after = self.ruleset()
        self.assertEqual(normal(after), without_wlan0(without_sharing(joined)), 'wifi-client\'s rules and wlan0 went')
        self.assertEqual(normal(after), normal(before), 'the ruleset is the one before')
        self.assertNotIn('wlan0', self.dexec('uci -q get firewall.@zone[1].device; true').split())
        self.nsip('W', '-6', 'addr', 'flush', 'dev', 'eth0', 'scope', 'global')
        self.nsip('W', 'route', 'flush', 'dev', 'eth0')
        self.hotspot_client()
        mobile_was = len(self.seen(mobile))
        self.connects('W', '192.168.77.1', 'ok', 'after: a hotspot client to the device (SSH)', port=22)
        self.connects('W', '203.0.113.9', 'ok', 'after: a hotspot client to the internet')
        self.connects('L', '203.0.113.9', 'ok', 'after: a LAN client to the internet')
        self.assertEqual(self.seen(mobile)[mobile_was:], ['203.0.113.9 192.0.2.2'] * 2, 'after: through mobile data, NATed')

        # ---- a hotspot in a network of its own (not a port of br-lan): wlan0 is the device fw4 sees, in its own zone
        self.dexec('ip link set wlan0 nomaster')
        self.dexec("uci set network.hs=interface; uci set network.hs.proto='static'; uci set network.hs.device='wlan0'; "
                   "uci set network.hs.ipaddr='192.168.99.1'; uci set network.hs.netmask='255.255.255.0'; "
                   "uci commit network")
        self.firewall("z=$(uci add firewall zone); uci set firewall.$z.name='hs'; uci add_list firewall.$z.network='hs'; "
                      "uci set firewall.$z.input='ACCEPT'; uci set firewall.$z.output='ACCEPT'; "
                      "uci set firewall.$z.forward='REJECT'; "
                      "f=$(uci add firewall forwarding); uci set firewall.$f.src='hs'; uci set firewall.$f.dest='wan'")
        self.dexec('/etc/init.d/network reload')
        self.wait('the hotspot network on wlan0', lambda: self.wlan0_address() == '192.168.99.1/24', 30)
        self.dexec('fw4 -q reload >/dev/null 2>&1')
        self.wait('its zone in fw4', lambda: 'input_hs' in self.dexec('nft list chain inet fw4 input', check=False), 30)
        self.nsip('W', 'route', 'flush', 'dev', 'eth0')
        self.nsip('W', 'addr', 'flush', 'dev', 'eth0')
        self.nsip('W', 'addr', 'add', '192.168.99.60/24', 'dev', 'eth0')
        self.nsip('W', 'route', 'replace', 'default', 'via', '192.168.99.1')
        self.connects('W', '192.168.99.1', 'ok', 'a hotspot in its own network: its client to the device (SSH)', port=22)
        self.connects('W', '203.0.113.9', 'ok', 'a hotspot in its own network: its client to the internet')


if __name__ == '__main__':
    unittest.main()
