"""The U30 Pro Wi-Fi relay shared for the internet only, with packets in OpenWrt 25.12.6 itself (procd, netifd with
udhcpc and odhcp6c, odhcpd, fw4), as tests/test_wifi_client_sharing.py checks MU300's wifi-client: the relay is netifd's
STA - here one LuCI's "Join network" made after the update, on a network the user named "home" (not wwan), its device
called as netifd names an STA without an ifname (phy0-sta0: a veth here, which the net handler takes for a wireless
STA) - and its IPv6 companion, which nothing made for it: the device's appearance does (committed alone, netifd reloaded
from the net hotplug - not while someone has network changes staged: it comes up with the next reload). The real hotplug
handlers, mu300.relay-share and mu300.uplink-share's daemon on the kernel's own rtnetlink events (the device's ucode and
modules from MU300_DEVICE_ROOT under qemu-user, as there: the image's ucode has no rtnl module).

    LAN client (L) --usb0-- br-lan [device] phy0-sta0 -- the relay's network (W): DHCP (198.51.100.0/24), RA for 2a0e:5::/64
                                            sipa_eth0 -- mobile data (C): 192.0.2.1, the carrier's RA for 2001:db8:c::/64

It checks: the relay's rules and its network's companion come when its device appears, before it has an address (the
update's migration at the first boot had no relay to give one); the relay wins over mobile data
(40 against 100) and carries the LAN's IPv4, NATed, internet only (its subnet, router and private ranges refused), also
after someone else reloads fw4; nothing from it reaches the device or the LAN; the LAN's IPv6 stays within the relay's
10 s for IPv6, and without IPv6 on that network is withdrawn after them (staged, nothing committed) and the clients use
IPv4 through the relay; once it offers IPv6 the LAN's IPv6 comes back and goes through the relay (NAT66; its default
route at the priority odhcp6c gives the RA, 512, whatever the network's metric), its prefix, ULA behind it and
documentation addresses refused, MLD answered; "prefer cellular" (the network's metric 200, behind mobile data's 100):
IPv4 and the LAN's IPv6 through mobile data, not paused, the companion down; the relay's device gone: its rules and
daemon too, mobile data carries both again, dhcp as it was. Plumbing: test_wifi_client_sharing's.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import unittest

import helpers  # noqa: F401  (puts the repository's tests/ on the path)
import test_wifi_client_sharing as base
from test_wifi_client_sharing import PORT, run

TOP = Path(__file__).resolve().parents[1]
REPO = TOP.parents[1]
OVERLAY = TOP / 'devices/u30pro/overlay'
# the relay's files where the image has them; the programs run by the device's ucode (base.DEVICE_PROGRAM)
FILES = {OVERLAY / 'usr/share/ucode/mu300/relay-share.uc': '/usr/share/ucode/mu300/relay-share.uc',
         base.MODULE: '/usr/share/ucode/mu300/uplink-share.uc',
         OVERLAY / 'usr/libexec/u30pro-relay-share': '/usr/libexec/u30pro-relay-share.uc',
         OVERLAY / 'etc/hotplug.d/iface/30-u30pro-relay': '/etc/hotplug.d/iface/30-u30pro-relay',
         OVERLAY / 'etc/hotplug.d/net/30-u30pro-relay': '/etc/hotplug.d/net/30-u30pro-relay'}
# (the copies' names: both handlers are called 30-u30pro-relay)
COPY = {src: f'{src.parent.name}-{src.name}' for src in FILES}
# a relay LuCI's "Join network" set up after the update (an STA without an ifname, on a network of its own name, no
# companion: the update's migration ran before it); the device is a veth, so netifd binds the network to it by name
RELAY = """uci set network.home=interface
uci set network.home.proto='dhcp'
uci set network.home.device='phy0-sta0'
uci set network.home.metric='40'
uci commit network
uci add_list firewall.@zone[1].network='home'
uci commit firewall
touch /etc/config/wireless
uci set wireless.wifinet1=wifi-iface
uci set wireless.wifinet1.mode='sta'
uci set wireless.wifinet1.network='home'
uci set wireless.wifinet1.ifname='phy0-sta0'
uci commit wireless
exit 0
"""
MIGRATE = '/usr/libexec/u30pro-relay-share migrate\nexit 0\n'
UDHCPD = """start 198.51.100.61
end 198.51.100.61
interface eth0
option subnet 255.255.255.0
option router 198.51.100.1
option dns 198.51.100.1
option lease 3600
"""


@unittest.skipUnless(base.IMAGE, 'MU300_ROUTE_TEST_IMAGE (an OpenWrt image native to this host) not set')
@unittest.skipUnless(base.DEVICE_UCODE, 'MU300_DEVICE_ROOT (an extracted MU300 root: ucode with rtnl) and qemu-user\'s '
                     'aarch64 binfmt needed: the image\'s ucode has no rtnl module')
@base.requires('root', 'linux', 'docker', 'ip', 'nsenter', 'busybox', why='namespaces around an OpenWrt container')
class RelayInternetOnly(base.InternetOnly):
    test_internet_only = None

    def setUp(self):
        super().setUp()
        self.ns = {k: f'{self.name}-{k}' for k in 'LWC'}
        (self.tmp / '94-test-relay').write_text(RELAY)
        (self.tmp / '93-migrate').write_text(MIGRATE)
        (self.tmp / 'udhcpd.conf').write_text(UDHCPD + f'lease_file {self.tmp}/udhcpd.leases\npidfile {self.tmp}/udhcpd.pid\n')
        (self.tmp / 'relay').mkdir()
        for src in FILES:   # (the packaging makes a #! file executable)
            dest = self.tmp / 'relay' / COPY[src]
            shutil.copyfile(src, dest)
            dest.chmod(0o755)
        # the STA is a veth here: the net handler's wireless check takes it for one (nothing else changes)
        net = self.tmp / 'relay' / 'net-30-u30pro-relay'
        text = net.read_text()
        self.assertIn('[ "$DEVTYPE" = wlan ] || exit 0', text)
        net.write_text(text.replace('[ "$DEVTYPE" = wlan ] || exit 0', '[ "$INTERFACE" = phy0-sta0 ] || exit 0'))
        (self.tmp / 'relay-program').write_text(base.DEVICE_PROGRAM.format('/usr/libexec/u30pro-relay-share.uc'))
        (self.tmp / 'relay-program').chmod(0o755)

    def relay6(self):
        out = self.dexec("ip -6 addr show dev phy0-sta0 scope global | grep inet6 | grep -vE 'tentative|dadfailed' | "
                         "awk '{ print $2 }'", check=False).split()
        return out[0].split('/')[0] if out else ''

    def rules(self):
        return self.ruleset().count('ubus:u30pro-relay')

    def test_relay(self):
        run('docker', 'create', '--name', self.name, '--network', 'none', '--cap-add', 'NET_ADMIN', '--cap-add',
            'NET_RAW', '--security-opt', 'systempaths=unconfined', '--platform', base.PLATFORM,
            *(a for name in base.DEVICE for a in ('-v', f'{self.tmp / "device" / name}:/opt/mu300/{name}:ro')),
            *(a for src, dest in FILES.items() for a in ('-v', f'{self.tmp / "relay" / COPY[src]}:{dest}:ro')),
            '-v', f'{self.tmp / "relay-program"}:/usr/libexec/u30pro-relay-share:ro', *self.device_mounts(),
            base.IMAGE, '/sbin/init')
        run('docker', 'cp', self.tmp / 'network', f'{self.name}:/etc/config/network')
        run('docker', 'cp', base.DEFAULTS, f'{self.name}:/etc/uci-defaults/90-mu300')
        run('docker', 'cp', self.tmp / '91-test-bearer', f'{self.name}:/etc/uci-defaults/91-test-bearer')
        run('docker', 'cp', self.tmp / '93-migrate', f'{self.name}:/etc/uci-defaults/93-migrate')
        run('docker', 'cp', self.tmp / '94-test-relay', f'{self.name}:/etc/uci-defaults/94-test-relay')
        run('docker', 'start', self.name)
        self.pid = run('docker', 'inspect', '-f', '{{.State.Pid}}', self.name).stdout.strip()
        for k, ns in self.ns.items():
            run('ip', 'netns', 'add', ns)
            self.nsip(k, 'link', 'set', 'lo', 'up')
        # the networks' routers are routers to their own kernels too: their neighbour advertisements say so, as a real
        # router's do (a host's tell the device's kernel that the router became a host)
        for k in 'CW':
            run('ip', 'netns', 'exec', self.ns[k], 'sysctl', '-qw', 'net.ipv6.conf.all.forwarding=1')
        for dev, k, mac in (('usb0', 'L', '02:00:00:00:77:01'), ('sipa_eth0', 'C', '02:00:00:00:77:03')):
            run('ip', 'link', 'add', dev, 'netns', self.pid, 'address', mac, 'type', 'veth', 'peer', 'name', 'eth0',
                'netns', self.ns[k])
            self.nsip(k, 'link', 'set', 'eth0', 'up')
        run('nsenter', '-t', self.pid, '-n', 'sysctl', '-qw', 'net.ipv4.ip_forward=1', 'net.ipv6.conf.all.forwarding=1')
        self.nsip('L', 'addr', 'add', '192.168.77.50/24', 'dev', 'eth0')
        self.nsip('L', 'route', 'add', 'default', 'via', '192.168.77.1')
        self.nsip('L', '-6', 'addr', 'add', 'fd66:1126:7956::50/64', 'dev', 'eth0', 'nodad')
        self.nsip('C', 'addr', 'add', '192.0.2.1/24', 'dev', 'eth0')
        self.nsip('C', 'addr', 'add', '203.0.113.9/32', 'dev', 'lo')
        self.nsip('C', '-6', 'addr', 'add', '2001:db8:c::1/64', 'dev', 'eth0', 'nodad')
        self.nsip('C', '-6', 'addr', 'add', '2a0e:99::9/128', 'dev', 'lo')
        self.wait('procd, netifd and fw4 with the LAN and mobile data',
                  lambda: 'sipa_eth0' in self.dexec('nft list chain inet fw4 srcnat 2>/dev/null', check=False)
                  and 'br-lan' in self.dexec('nft list chain inet fw4 forward 2>/dev/null', check=False))
        # no companion for it yet
        self.assertEqual(self.dexec('uci -q get network.home6', check=False).strip(), '')
        run('nsenter', '-t', self.pid, '-n', 'sysctl', '-qw', 'net.ipv6.conf.sipa_eth0.accept_ra=2')
        self.ra('C', '2001:db8:c::', 300)
        self.wait('the LAN\'s IPv6 default route, from the carrier\'s RA', lambda: self.lan6_default() != '', 30)
        self.device_ip('-6', 'route', 'replace', '2001:db8:c::/64', 'dev', 'br-lan', 'metric', '128')   # (ndp-learn's)
        dhcp = self.dhcp_config()
        mobile = self.serve('C', '203.0.113.9')
        mobile6 = self.serve('C', '2a0e:99::9', name='C6')

        # someone (the CLI, a script) has network and firewall changes staged in /tmp/.uci, not committed
        self.dexec("uci set network.lan.mu300_staged='1'; uci set firewall.@zone[0].mu300_staged='1'")

        # ---- the relay's device appears (netifd's STA, before it associates): its rules at once, no address yet
        run('ip', 'link', 'add', 'phy0-sta0', 'netns', self.pid, 'address', '02:00:00:00:77:02', 'type', 'veth', 'peer',
            'name', 'eth0', 'netns', self.ns['W'])
        self.wait('its rules when its device appears', lambda: self.rules() == 7, 30)
        self.assertEqual(self.dexec('ip -4 addr show dev phy0-sta0', check=False).count('inet '), 0, 'before an address')
        self.assertIn('"phy0-sta0"', self.ruleset(), 'the rules on netifd\'s name for it')
        # theirs still staged and not committed; its network's IPv6 companion committed alone, in the network's zone, and
        # noted in the network's section
        self.assertEqual(self.dexec('grep -c mu300_staged /etc/config/network /etc/config/firewall', check=False).split(),
                         ['/etc/config/network:0', '/etc/config/firewall:0'], 'nothing of theirs committed')
        staged = self.dexec('{ uci changes network; uci changes firewall; } | grep -c mu300_staged', check=False)
        self.assertEqual(staged.strip(), '2', 'theirs still staged')
        self.assertEqual(self.dexec("uci get network.home6.proto; uci get network.home6.device").split(), ['dhcpv6', '@home'])
        self.assertIn('home6', self.dexec('uci get firewall.@zone[1].network').split())
        self.assertEqual(self.dexec('uci get network.home.mu300_companion').strip(), 'home6')
        # netifd not reloaded for it while their network change is staged (a reload would put it into effect); once they
        # have resolved it, the next reload brings the companion
        self.assertNotIn('"proto": "dhcpv6"', self.dexec('ubus call network.interface.home6 status 2>&1', check=False))
        self.dexec('uci revert network.lan.mu300_staged; uci revert firewall.@zone[0].mu300_staged; ubus call network reload')
        self.wait('netifd has the companion', lambda: '"proto": "dhcpv6"' in
                  self.dexec('ubus call network.interface.home6 status', check=False), 30)
        # the relay's network: DHCP, its router and the internet and private hosts behind it (no RA yet)
        self.nsip('W', 'link', 'set', 'eth0', 'up')
        for a in ('198.51.100.1/24', '198.51.100.7/24'):
            self.nsip('W', 'addr', 'add', a, 'dev', 'eth0')
        for a in ('203.0.113.9/32', '10.0.0.9/32', '192.168.1.9/32'):
            self.nsip('W', 'addr', 'add', a, 'dev', 'lo')
        self.nsip('W', '-6', 'addr', 'add', '2a0e:5::1/64', 'dev', 'eth0', 'nodad')
        self.nsip('W', '-6', 'addr', 'add', 'fe80::5:1/64', 'dev', 'eth0', 'nodad')
        for a in ('2a0e:99::9/128', 'fd00:5::9/128', '2001:db8:99::9/128'):
            self.nsip('W', '-6', 'addr', 'add', a, 'dev', 'lo')
        self.nsip('W', 'route', 'add', '192.168.77.0/24', 'via', '198.51.100.61')
        wnet = self.serve('W', '203.0.113.9', '198.51.100.1', '198.51.100.7', '10.0.0.9', '192.168.1.9', '2a0e:5::1',
                          'fd00:5::9', '2001:db8:99::9')
        wnet6 = self.serve('W', '2a0e:99::9', name='W6')
        lan = self.serve('L', '192.168.77.50', 'fd66:1126:7956::50')
        dhcpd = subprocess.Popen(['ip', 'netns', 'exec', self.ns['W'], shutil.which('busybox'), 'udhcpd', '-f',
                                  str(self.tmp / 'udhcpd.conf')], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.servers.append(dhcpd)

        # ---- the relay up with IPv4 (netifd's DHCP): its subnet and router among the denied, the LAN through it
        self.wait('the relay up', lambda: '198.51.100.61' in self.dexec('ip -4 addr show dev phy0-sta0', check=False), 60)
        up = time.monotonic()
        self.wait('its subnet among the denied', lambda: self.rules() == 7 and '198.51.100.0/24' in self.ruleset(), 30)
        self.dexec("nft get element inet fw4 u30pro_relay_deny '{ 198.51.100.1 }'")   # (the router, in its subnet)
        self.assertIn('default via 198.51.100.1 dev phy0-sta0', self.dexec('ip -4 route show default'))
        self.connects('L', '203.0.113.9', 'ok', 'the LAN to the internet through the relay')
        self.assertEqual(self.seen(wnet)[-1], '203.0.113.9 198.51.100.61', 'NATed to the relay\'s address')
        self.assertEqual(self.seen(mobile), [], 'mobile data\'s IPv4 idle')
        # within its time for IPv6 the LAN keeps its IPv6
        if time.monotonic() - up < 6:
            self.assertNotEqual(self.lan6_default(), '', 'the LAN\'s IPv6 withdrawn within the relay\'s time for IPv6')

        def refused(label):
            for a in ('198.51.100.1', '198.51.100.7', '10.0.0.9', '192.168.1.9'):
                self.connects('L', a, 'ECONNREFUSED', f'{label}: the LAN to {a} through the relay')
            self.connects('W', '198.51.100.61', 'ECONNREFUSED', f'{label}: the relay\'s network to the device\'s SSH', port=22)
            self.connects('W', '198.51.100.61', 'refused', f'{label}: the relay\'s network to the device\'s DNS over UDP',
                          port=53, kind='dns')
            self.connects('W', '192.168.77.50', 'timeout', f'{label}: the relay\'s network to the LAN client')
        refused('up')
        # someone else reloads fw4 (LuCI applying a change): the rules stay
        self.dexec('fw4 -q reload >/dev/null 2>&1')
        self.assertEqual(self.rules(), 7)
        refused('after a reload by someone else')

        # ---- no IPv6 on it: after its 10 s, the LAN's IPv6 default route withdrawn (nothing committed)
        self.wait('the LAN\'s IPv6 default route withdrawn', lambda: self.lan6_default() == '', 30)
        paused = self.dhcp_config()
        self.assertEqual(paused.split()[0], dhcp.split()[0], '/etc/config/dhcp changed')
        self.assertIn("dhcp.lan.ra='server'", paused)
        self.assertEqual(self.probe('L', 'connect', '2a0e:99::9', PORT, 2), 'ENETUNREACH', 'paused: the LAN over IPv6')

        # ---- it offers IPv6 (its RA; odhcp6c on the companion): the LAN's back and through the relay, NAT66
        self.ra('W', '2a0e:5::', 1)
        self.wait('the companion\'s IPv6 on the device', lambda: self.relay6().startswith('2a0e:5::'), 60)
        self.wait('the LAN\'s IPv6 given back', lambda: self.lan6_default() != '', 30)
        self.assertEqual(self.dhcp_config(), dhcp, 'dhcp as it was')
        self.wait('its prefix among the denied', lambda: '2a0e:5::/64' in self.ruleset(), 30)
        relay6 = self.relay6()
        default6 = self.dexec('ip -6 route show default').split('\n')[0]
        self.assertIn('dev phy0-sta0', default6)
        # (odhcp6c's route priority for the RA - medium preference: 512 - not the network's metric, 40)
        self.assertIn('metric 512', default6)
        self.connects('L', '2a0e:99::9', 'ok', 'the LAN to the internet over IPv6 through the relay')
        self.assertEqual(self.seen(wnet6)[-1], f'2a0e:99::9 {relay6}', 'NAT66 to the relay\'s address')
        self.assertEqual(self.seen(mobile6), [], 'mobile data\'s IPv6 idle')
        for a in ('2a0e:5::1', 'fd00:5::9', '2001:db8:99::9'):
            self.connects('L', a, 'ECONNREFUSED', f'the LAN to {a} through the relay')
        self.nsip('W', '-6', 'route', 'add', 'fd66:1126:7956::/64', 'via', relay6, 'dev', 'eth0')
        self.connects('W', 'fd66:1126:7956::50', 'timeout', 'the relay\'s network to the LAN client over IPv6')
        self.connects('W', relay6, 'ECONNREFUSED', 'the relay\'s network to the device\'s SSH over IPv6', port=22)
        self.assertNotEqual(self.probe('W', 'mld', 'eth0', 3), '0', 'no MLD report for the network\'s query')
        self.assertEqual(self.seen(lan), [], 'nothing reached the LAN client')
        self.assertEqual([s for s in self.seen(wnet) if not s.startswith('203.0.113.9 ')], [],
                         'nothing on the relay\'s network was reached')

        # ---- "prefer cellular": the network behind mobile data - IPv4 and the LAN's IPv6 through mobile data, the LAN's
        # IPv6 not paused, the companion down so that the relay's IPv6 default cannot be ahead
        self.dexec("uci set network.home.metric='200'; uci commit network; ubus call network reload")
        self.wait('the companion down', lambda: '"autostart": false' in
                  self.dexec('ubus call network.interface.home6 status', check=False), 30)
        self.wait('no IPv6 default through the relay', lambda: 'phy0-sta0' not in self.dexec('ip -6 route show default'), 30)
        mobile_was, mobile6_was = len(self.seen(mobile)), len(self.seen(mobile6))
        self.connects('L', '203.0.113.9', 'ok', 'prefer cellular: the LAN to the internet')
        self.assertEqual(len(self.seen(mobile)), mobile_was + 1, 'prefer cellular: IPv4 through mobile data')
        self.assertNotEqual(self.lan6_default(), '', 'prefer cellular: the LAN\'s IPv6 not paused')
        self.connects('L', '2a0e:99::9', 'ok', 'prefer cellular: the LAN over IPv6')
        self.assertEqual(len(self.seen(mobile6)), mobile6_was + 1, 'prefer cellular: the LAN\'s IPv6 through mobile data')
        self.assertEqual(self.dhcp_config(), dhcp, 'prefer cellular: dhcp as it was')

        # ---- the relay's device gone (netifd removes the STA: a disconnect or a forget): its rules and daemon go,
        # mobile data carries the LAN's IPv4 and IPv6, dhcp as it was
        self.stop_router()
        run('ip', '-n', self.ns['W'], 'link', 'del', 'eth0')
        self.wait('its rules gone with it', lambda: self.rules() == 0, 30)
        self.assertNotIn('"running": true', self.dexec('ubus call service list \'{"name":"u30pro-relay-uplink"}\'',
                                                      check=False), 'its daemon gone')
        mobile_was, mobile6_was = len(self.seen(mobile)), len(self.seen(mobile6))
        self.connects('L', '203.0.113.9', 'ok', 'the relay gone: the LAN to the internet')
        self.assertEqual(len(self.seen(mobile)), mobile_was + 1, 'the relay gone: through mobile data')
        self.connects('L', '2a0e:99::9', 'ok', 'the relay gone: the LAN to the internet over IPv6')
        self.assertEqual(len(self.seen(mobile6)), mobile6_was + 1, 'the relay gone: IPv6 through mobile data')
        self.ndp_relay('the relay gone, the LAN over IPv6 through mobile data')
        self.assertEqual(self.dhcp_config(), dhcp, 'dhcp as it was')


if __name__ == '__main__':
    unittest.main()
