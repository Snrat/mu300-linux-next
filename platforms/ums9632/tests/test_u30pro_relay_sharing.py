"""The U30 Pro Wi-Fi relay shared for the internet only, with packets in OpenWrt 25.12.6 itself (procd, netifd with
udhcpc and odhcp6c, odhcpd, fw4), as tests/test_wifi_client_sharing.py checks MU300's wifi-client: the relay is netifd's
wwan (DHCP) and wwan6 (DHCPv6/RA) on its device wlan1 - a veth here, the STA on the device - and the real hotplug
handlers and mu300.relay-share follow netifd's events.

    LAN client (L) --usb0-- br-lan [device] wlan1 -- the relay's network (W): DHCP (198.51.100.0/24), RA for 2a0e:5::/64
                                            sipa_eth0 -- mobile data (C): 192.0.2.1, the carrier's RA for 2001:db8:c::/64

It checks: the relay wins over mobile data (40 against 100) and carries the LAN's IPv4, NATed, internet only (its subnet,
router and private ranges refused); nothing from it reaches the device or the LAN; without IPv6 on that network the
LAN's IPv6 default route is withdrawn after its 10 s (staged, nothing committed) and the clients use IPv4 through the
relay; once it offers IPv6 the LAN's IPv6 comes back and goes through the relay (NAT66), its prefix, ULA behind it and
documentation addresses refused; the relay down, mobile data carries both again. Plumbing: test_wifi_client_sharing's.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

import helpers  # noqa: F401  (puts the repository's tests/ on the path)
import test_wifi_client_sharing as base
from test_wifi_client_sharing import PORT, run

TOP = Path(__file__).resolve().parents[1]
OVERLAY = TOP / 'devices/u30pro/overlay'
FILES = {'usr/share/ucode/mu300/relay-share.uc': '/usr/share/ucode/mu300/relay-share.uc',
         'usr/libexec/u30pro-relay-share': '/usr/libexec/u30pro-relay-share',
         'etc/hotplug.d/iface/30-u30pro-relay': '/etc/hotplug.d/iface/30-u30pro-relay',
         'etc/hotplug.d/net/30-u30pro-relay': '/etc/hotplug.d/net/30-u30pro-relay'}
# the relay as wifi-native.uc sets it up: wwan and wwan6 in the wan zone, the STA's device wlan1
RELAY = """uci set network.wwan=interface
uci set network.wwan.proto='dhcp'
uci set network.wwan.device='wlan1'
uci set network.wwan.metric='40'
uci set network.wwan6=interface
uci set network.wwan6.proto='dhcpv6'
uci set network.wwan6.device='@wwan'
uci set network.wwan6.reqaddress='try'
uci set network.wwan6.reqprefix='no'
uci set network.wwan6.sourcefilter='0'
uci set network.wwan6.metric='40'
uci commit network
uci add_list firewall.@zone[1].network='wwan'
uci add_list firewall.@zone[1].network='wwan6'
uci commit firewall
touch /etc/config/wireless
uci set wireless.wwan=wifi-iface
uci set wireless.wwan.mode='sta'
uci set wireless.wwan.network='wwan'
uci set wireless.wwan.ifname='wlan1'
uci commit wireless
exit 0
"""
UDHCPD = """start 198.51.100.61
end 198.51.100.61
interface eth0
option subnet 255.255.255.0
option router 198.51.100.1
option dns 198.51.100.1
option lease 3600
"""


@unittest.skipUnless(base.IMAGE, 'MU300_ROUTE_TEST_IMAGE (an OpenWrt image native to this host) not set')
@base.requires('root', 'linux', 'docker', 'ip', 'nsenter', 'busybox', why='namespaces around an OpenWrt container')
class RelayInternetOnly(base.InternetOnly):
    test_internet_only = None

    def setUp(self):
        super().setUp()
        self.ns = {k: f'{self.name}-{k}' for k in 'LWC'}
        (self.tmp / '92-test-relay').write_text(RELAY)
        (self.tmp / 'udhcpd.conf').write_text(UDHCPD + f'lease_file {self.tmp}/udhcpd.leases\npidfile {self.tmp}/udhcpd.pid\n')
        (self.tmp / 'relay').mkdir()
        for name in FILES:   # (the packaging makes a #! file executable)
            dest = self.tmp / 'relay' / name.replace('/', '_')
            shutil.copyfile(OVERLAY / name, dest)
            dest.chmod(0o755)

    def relay_status(self):
        return self.dexec('ubus call network.interface.wwan status; ubus call network.interface.wwan6 status', check=False)

    def test_relay(self):
        run('docker', 'create', '--name', self.name, '--network', 'none', '--cap-add', 'NET_ADMIN', '--cap-add',
            'NET_RAW', '--security-opt', 'systempaths=unconfined', '--platform', base.PLATFORM,
            *(a for name in base.DEVICE for a in ('-v', f'{self.tmp / "device" / name}:/opt/mu300/{name}:ro')),
            *(a for name, dest in FILES.items() for a in ('-v', f'{self.tmp / "relay" / name.replace("/", "_")}:{dest}:ro')),
            base.IMAGE, '/sbin/init')
        run('docker', 'cp', self.tmp / 'network', f'{self.name}:/etc/config/network')
        run('docker', 'cp', base.DEFAULTS, f'{self.name}:/etc/uci-defaults/90-mu300')
        run('docker', 'cp', self.tmp / '91-test-bearer', f'{self.name}:/etc/uci-defaults/91-test-bearer')
        run('docker', 'cp', self.tmp / '92-test-relay', f'{self.name}:/etc/uci-defaults/92-test-relay')
        run('docker', 'start', self.name)
        self.pid = run('docker', 'inspect', '-f', '{{.State.Pid}}', self.name).stdout.strip()
        for k, ns in self.ns.items():
            run('ip', 'netns', 'add', ns)
            self.nsip(k, 'link', 'set', 'lo', 'up')
        # the relay's network: DHCP, its router and the internet and private hosts behind it (no RA yet)
        run('ip', 'link', 'add', 'wlan1', 'netns', self.pid, 'address', '02:00:00:00:77:02', 'type', 'veth', 'peer', 'name',
            'eth0', 'netns', self.ns['W'])
        self.nsip('W', 'link', 'set', 'eth0', 'up')
        for a in ('198.51.100.1/24', '198.51.100.7/24'):
            self.nsip('W', 'addr', 'add', a, 'dev', 'eth0')
        for a in ('203.0.113.9/32', '10.0.0.9/32', '192.168.1.9/32'):
            self.nsip('W', 'addr', 'add', a, 'dev', 'lo')
        self.nsip('W', '-6', 'addr', 'add', '2a0e:5::1/64', 'dev', 'eth0', 'nodad')
        for a in ('2a0e:99::9/128', 'fd00:5::9/128', '2001:db8:99::9/128'):
            self.nsip('W', '-6', 'addr', 'add', a, 'dev', 'lo')
        self.nsip('W', 'route', 'add', '192.168.77.0/24', 'via', '198.51.100.61')
        dhcpd = subprocess.Popen(['ip', 'netns', 'exec', self.ns['W'], shutil.which('busybox'), 'udhcpd', '-f',
                                  str(self.tmp / 'udhcpd.conf')], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.servers.append(dhcpd)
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
        run('nsenter', '-t', self.pid, '-n', 'sysctl', '-qw', 'net.ipv6.conf.sipa_eth0.accept_ra=2')
        self.ra('C', '2001:db8:c::', 300)
        self.wait('the LAN\'s IPv6 default route, from the carrier\'s RA', lambda: self.lan6_default() != '', 30)
        self.device_ip('-6', 'route', 'replace', '2001:db8:c::/64', 'dev', 'br-lan', 'metric', '128')   # (ndp-learn's)
        dhcp = self.dhcp_config()
        mobile = self.serve('C', '203.0.113.9')
        mobile6 = self.serve('C', '2a0e:99::9', name='C6')
        wnet = self.serve('W', '203.0.113.9', '198.51.100.1', '198.51.100.7', '10.0.0.9', '192.168.1.9', '2a0e:5::1',
                          'fd00:5::9', '2001:db8:99::9')
        wnet6 = self.serve('W', '2a0e:99::9', name='W6')
        lan = self.serve('L', '192.168.77.50', 'fd66:1126:7956::50')

        # ---- the relay up with IPv4 (netifd's DHCP): its rules, its subnet and router among the denied, the LAN through it
        self.wait('the relay up', lambda: '198.51.100.61' in self.dexec('ip -4 addr show dev wlan1', check=False), 60)
        self.wait('its rules', lambda: self.ruleset().count('ubus:u30pro-relay') == 6 and
                  '198.51.100.0/24' in self.ruleset(), 30)
        self.dexec("nft get element inet fw4 u30pro_relay_deny '{ 198.51.100.1 }'")   # (the router, in its subnet)
        self.assertIn('default via 198.51.100.1 dev wlan1', self.dexec('ip -4 route show default'))
        self.connects('L', '203.0.113.9', 'ok', 'the LAN to the internet through the relay')
        self.assertEqual(self.seen(wnet)[-1], '203.0.113.9 198.51.100.61', 'NATed to the relay\'s address')
        self.assertEqual(self.seen(mobile), [], 'mobile data\'s IPv4 idle')
        for a in ('198.51.100.1', '198.51.100.7', '10.0.0.9', '192.168.1.9'):
            self.connects('L', a, 'ECONNREFUSED', f'the LAN to {a} through the relay')
        self.connects('W', '198.51.100.61', 'ECONNREFUSED', 'the relay\'s network to the device\'s SSH', port=22)
        self.connects('W', '198.51.100.61', 'refused', 'the relay\'s network to the device\'s DNS over UDP', port=53,
                      kind='dns')
        self.connects('W', '192.168.77.50', 'timeout', 'the relay\'s network to the LAN client')

        # ---- no IPv6 on it: after its 10 s, the LAN's IPv6 default route withdrawn (nothing committed)
        self.wait('the LAN\'s IPv6 default route withdrawn', lambda: self.lan6_default() == '', 30)
        paused = self.dhcp_config()
        self.assertEqual(paused.split()[0], dhcp.split()[0], '/etc/config/dhcp changed')
        self.assertIn("dhcp.lan.ra='server'", paused)
        self.assertEqual(self.probe('L', 'connect', '2a0e:99::9', PORT, 2), 'ENETUNREACH', 'paused: the LAN over IPv6')

        # ---- it offers IPv6 (its RA; odhcp6c on wwan6): the LAN's back and through the relay, NAT66, internet only
        self.ra('W', '2a0e:5::', 1)
        self.wait('wwan6 up', lambda: '2a0e:5::' in self.dexec('ip -6 addr show dev wlan1 scope global', check=False), 60)
        self.wait('the LAN\'s IPv6 given back', lambda: self.lan6_default() != '', 30)
        self.assertEqual(self.dhcp_config(), dhcp, 'dhcp as it was')
        self.wait('its prefix among the denied', lambda: '2a0e:5::/64' in self.ruleset(), 30)
        relay6 = lambda: (self.dexec("ip -6 addr show dev wlan1 scope global | grep inet6 | grep -vE 'tentative|dadfailed' | "
                                     "awk '{ print $2 }'").split() or [''])[0].split('/')[0]
        self.wait('the relay\'s IPv6 address usable', lambda: relay6().startswith('2a0e:5::'), 30)
        relay6 = relay6()
        self.assertIn('dev wlan1', self.dexec('ip -6 route show default').split('\n')[0])
        self.connects('L', '2a0e:99::9', 'ok', 'the LAN to the internet over IPv6 through the relay')
        self.assertEqual(self.seen(wnet6)[-1], f'2a0e:99::9 {relay6}', 'NAT66 to the relay\'s address')
        self.assertEqual(self.seen(mobile6), [], 'mobile data\'s IPv6 idle')
        for a in ('2a0e:5::1', 'fd00:5::9', '2001:db8:99::9'):
            self.connects('L', a, 'ECONNREFUSED', f'the LAN to {a} through the relay')
        self.nsip('W', '-6', 'route', 'add', 'fd66:1126:7956::/64', 'via', relay6, 'dev', 'eth0')
        self.connects('W', 'fd66:1126:7956::50', 'timeout', 'the relay\'s network to the LAN client over IPv6')
        self.connects('W', relay6, 'ECONNREFUSED', 'the relay\'s network to the device\'s SSH over IPv6', port=22)
        self.assertEqual(self.seen(lan), [], 'nothing reached the LAN client')
        self.assertEqual([s for s in self.seen(wnet) if not s.startswith('203.0.113.9 ')], [],
                         'nothing on the relay\'s network was reached')

        # ---- the relay down: mobile data carries the LAN's IPv4 and IPv6 again
        self.dexec('ifdown wwan6; ifdown wwan')
        self.wait('the relay down', lambda: '198.51.100.61' not in self.dexec('ip -4 addr show dev wlan1', check=False), 30)
        self.connects('L', '203.0.113.9', 'ok', 'the relay down: the LAN to the internet')
        self.assertEqual(self.seen(mobile), ['203.0.113.9 192.0.2.2'], 'the relay down: through mobile data')
        self.connects('L', '2a0e:99::9', 'ok', 'the relay down: the LAN to the internet over IPv6')
        self.assertEqual(len(self.seen(mobile6)), 1, 'the relay down: IPv6 through mobile data')
        self.assertEqual(self.dhcp_config(), dhcp, 'dhcp as it was')


if __name__ == '__main__':
    unittest.main()
