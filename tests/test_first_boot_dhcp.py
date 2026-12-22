"""The LAN's DHCP on an image's first boot, in OpenWrt 25.12.6 itself (docs/FINDINGS.md, 2026-12-18).

The image boots in a container (procd, board_detect, the uci-defaults, netifd, odhcpd and dnsmasq as they are), with
the configuration the images ship: config_generate's network for an armsr board and the real
openwrt/overlay/etc/uci-defaults/90-mu300, as tests/test_wifi_client_sharing.py starts it (procd-ujail removed, as
build-rootfs.sh removes it; software flow offloading off, as the host's kernel may have no flowtables). board_detect makes
/etc/board.json there, so odhcpd's 15_odhcpd finds a static LAN: dhcp.lan dhcpv4 is 'server', dnsmasq gets a
dhcp-range for the LAN (br-lan, usb0 its port as 90-mu300 makes it), and a USB client gets a lease. The other
uci-defaults the MU300 build leaves to the first boot since then end as they did in the build: Bootstrap registered,
Aurora the default theme, LuCI's ubus path in uhttpd's configuration and on its command line.

The control is what the MU300 build did until 2026-12-18 when it upgraded odhcpd with package scripts on: apk ran the
package's post-upgrade script (OpenWrt's default_postinst, IPKG_INSTROOT empty) in the build container, which sourced
15_odhcpd without /etc/board.json and deleted it. Here the image's own post-upgrade script of odhcpd-ipv6only, from
its installed database, runs before the first boot: dhcpv4 'disabled', no dhcp-range for the LAN, no lease.

Run it against an image with the odhcpd under review, upgraded as the release upgrades (apk upgrade --scripts=no):
MU300_ROUTE_TEST_IMAGE, as for test_wifi_client_sharing. Needs root (the client's namespace), docker or podman,
iproute2 and a busybox (udhcpc) on the host."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import uuid

import test_wifi_client_sharing as base
from helpers import requires
from test_wifi_client_sharing import run

# as the MU300 image: build-rootfs.sh removes procd-ujail (procd then starts dnsmasq without a jail)
IMAGE_STEP = 'rm -f /sbin/ujail'
# what apk runs for an upgraded odhcpd-ipv6only with package scripts on: the package's post-upgrade script
OLD_BUILD_STEP = ('s=$(tar -tzf /lib/apk/db/scripts.tar.gz | grep "^odhcpd-ipv6only-.*\\.post-upgrade$") && '
                  'tar -xzOf /lib/apk/db/scripts.tar.gz "$s" > /root/odhcpd.post-upgrade && '
                  '{ sh /root/odhcpd.post-upgrade > /root/odhcpd.post-upgrade.log 2>&1; true; }')
# how long the LAN's dhcp-range may take after the uci-defaults (the control waits as long for none to come)
RANGE_WAIT = 20
# after 90-mu300, as in test_wifi_client_sharing: software flow offloading off, since the host's kernel (WSL's) may
# have no flowtables and fw4 would then keep the ruleset from before the LAN was up
NO_FLOWTABLE = "uci set firewall.@defaults[0].flow_offloading='0'\nuci commit firewall\nexit 0\n"
LEASE = '#!/bin/sh\n[ "$1" = bound ] && echo "lease $ip"\nexit 0\n'


@unittest.skipUnless(base.IMAGE, 'MU300_ROUTE_TEST_IMAGE (an OpenWrt image native to this host) not set')
@requires('root', 'linux', 'docker', 'ip', 'busybox', why='a LAN client\'s namespace beside an OpenWrt container')
class FirstBootDhcp(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='first-boot-dhcp-'))
        self.name = 'first-boot-dhcp-' + uuid.uuid4().hex[:10]
        self.ns = self.name + '-L'
        self.addCleanup(self.cleanup)
        (self.tmp / 'network').write_text(base.NETWORK)
        for name, body in base.DEVICE.items():
            path = self.tmp / 'device' / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body)
            path.chmod(0o755)
        (self.tmp / '91-test-no-flowtable').write_text(NO_FLOWTABLE)
        (self.tmp / 'lease').write_text(LEASE)
        (self.tmp / 'lease').chmod(0o755)

    def cleanup(self):
        subprocess.run(['docker', 'rm', '-f', self.name], capture_output=True)
        subprocess.run(['ip', 'netns', 'del', self.ns], capture_output=True)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def dexec(self, script):
        return run('docker', 'exec', self.name, 'sh', '-c', script, check=False).stdout

    def boot(self, *steps, defaults=base.DEFAULTS):
        """The image's first boot (after its build STEPS), and a LAN client on usb0."""
        run('docker', 'create', '--name', self.name, '--network', 'none', '--cap-add', 'NET_ADMIN', '--cap-add',
            'NET_RAW', '--security-opt', 'systempaths=unconfined', '--platform', base.PLATFORM,
            *(a for name in base.DEVICE for a in ('-v', f'{self.tmp / "device" / name}:/opt/mu300/{name}:ro')),
            '--entrypoint', '/bin/sh', base.IMAGE, '-c', ' && '.join(steps + (IMAGE_STEP, 'exec /sbin/init')))
        run('docker', 'cp', self.tmp / 'network', f'{self.name}:/etc/config/network')
        run('docker', 'cp', defaults, f'{self.name}:/etc/uci-defaults/90-mu300')
        run('docker', 'cp', self.tmp / '91-test-no-flowtable', f'{self.name}:/etc/uci-defaults/91-test-no-flowtable')
        run('docker', 'start', self.name)
        pid = run('docker', 'inspect', '-f', '{{.State.Pid}}', self.name).stdout.strip()
        run('ip', 'netns', 'add', self.ns)
        run('ip', '-n', self.ns, 'link', 'set', 'lo', 'up')
        run('ip', 'link', 'add', 'usb0', 'netns', pid, 'address', '02:00:00:00:77:01', 'type', 'veth', 'peer', 'name',
            'eth0', 'netns', self.ns)
        run('ip', '-n', self.ns, 'link', 'set', 'eth0', 'address', '02:50:00:00:77:03', 'up')
        end = time.monotonic() + 60
        while time.monotonic() < end:
            # the uci-defaults ran (they remove themselves), dnsmasq has its configuration, and fw4
            # has the LAN (it takes the LAN's device when the LAN is up, as on the device)
            if (not self.dexec('ls /etc/uci-defaults/9[01]-* 2>/dev/null') and
                    self.dexec('cat /var/etc/dnsmasq.conf.* 2>/dev/null') and
                    'iifname "br-lan"' in self.dexec('nft list chain inet fw4 input 2>/dev/null')):
                break
            time.sleep(0.5)
        else:
            self.fail('the first boot did not finish within 60 s\n' + self.dexec('logread | tail -40; ls /etc/uci-defaults'))
        time.sleep(2)
        version = self.dexec('grep -A1 "^P:odhcpd-ipv6only$" /lib/apk/db/installed | sed -n "s/^V://p"').strip()
        print(f'\n  odhcpd-ipv6only {version}', file=sys.stderr)

    def lease(self):
        r = run('ip', 'netns', 'exec', self.ns, shutil.which('busybox'), 'udhcpc', '-i', 'eth0', '-f', '-q', '-n',
                '-t', '4', '-T', '2', '-s', self.tmp / 'lease', check=False, timeout=30)
        self.udhcpc = r.stdout + r.stderr
        return next((line.split()[1] for line in r.stdout.splitlines() if line.startswith('lease ')), None)

    def ranges(self, seconds=RANGE_WAIT):
        """dnsmasq's dhcp-range lines for the LAN's subnet, within SECONDS: dnsmasq writes its configuration when it
        starts and again when the LAN comes up (procd's interface trigger), and only then has the LAN's device."""
        end = time.monotonic() + seconds
        while True:
            found = sorted({line for line in self.dexec('cat /var/etc/dnsmasq.conf.*').splitlines()
                            if line.startswith('dhcp-range=') and ',192.168.77.' in line})
            if found or time.monotonic() > end:
                return found
            time.sleep(0.5)

    def test_first_boot_serves_dhcpv4_on_the_lan(self):
        self.boot()
        self.assertTrue(self.dexec('cat /etc/board.json'), 'board_detect made no /etc/board.json')
        self.assertEqual(self.dexec('ls /etc/uci-defaults/15_odhcpd 2>/dev/null'), '', '15_odhcpd did not run')
        self.assertEqual(self.dexec('uci -q get dhcp.lan.dhcpv4').strip(), 'server')
        began = time.monotonic()
        ranges = self.ranges()
        self.assertEqual(len(ranges), 1, self.dexec('cat /var/etc/dnsmasq.conf.*'))
        print(f'  the LAN\'s dhcp-range after {time.monotonic() - began:.1f} s: {ranges[0]}', file=sys.stderr)
        self.assertTrue(ranges[0].startswith('dhcp-range=set:lan,192.168.77.'), ranges)
        lease = self.lease()
        self.assertIsNotNone(lease, 'a USB client got no IPv4 lease\n' + self.udhcpc + self.dexec(
            'ps w | grep -v grep | grep dnsmasq; logread | grep -iE "dnsmasq-dhcp|DHCP" | tail -8; ip -o link show master br-lan; '
            'ip -4 -o addr; nft list chain inet fw4 input'))
        self.assertTrue(lease.startswith('192.168.77.'), lease)
        # the other uci-defaults the MU300 build now leaves to the first boot: 30_luci-theme-bootstrap registers its
        # themes and, the theme being new, makes it the default; 90-mu300 runs after it and makes Aurora the default
        # again; 00_uhttpd_ubus gives uhttpd LuCI's ubus path before uhttpd starts (S50, after the boot's defaults)
        self.assertEqual(self.dexec('ls /etc/uci-defaults/'), '')
        self.assertEqual(self.dexec('uci -q get luci.themes.Bootstrap').strip(), '/luci-static/bootstrap')
        self.assertEqual(self.dexec('uci -q get luci.main.mediaurlbase').strip(), '/luci-static/aurora')
        self.assertEqual(self.dexec('uci -q get luci.diag.dns').strip(), 'openwrt.org')
        self.assertEqual(self.dexec('uci -q get uhttpd.main.ubus_prefix').strip(), '/ubus')
        self.assertIn(' -u /ubus ', self.dexec('ps w | grep -v grep | grep /usr/sbin/uhttpd') + ' ')

    def test_control_the_package_script_in_the_build(self):
        """What the old build step did, with the 90-mu300 of fusion-1.3.4, which left dhcpv4 to 15_odhcpd."""
        text, line = Path(base.DEFAULTS).read_text(encoding='utf-8'), "set dhcp.lan.dhcpv4='server'\n"
        self.assertEqual(text.count(line), 1)
        (self.tmp / '90-mu300').write_text(text.replace(line, ''), newline='\n')
        (self.tmp / '90-mu300').chmod(0o755)
        self.boot(OLD_BUILD_STEP, defaults=self.tmp / '90-mu300')
        log = self.dexec('cat /root/odhcpd.post-upgrade.log')
        self.assertIn("can't open '/etc/board.json'", log)
        self.assertEqual(self.dexec('uci -q get dhcp.lan.dhcpv4').strip(), 'disabled')
        self.assertEqual(self.ranges(), [])
        self.assertIsNone(self.lease())

    def test_90_mu300_serves_dhcpv4_whatever_the_package_script_left(self):
        """90-mu300 sets it itself since the power cut fix (tests/test_board_recovery.py), so either fix is enough."""
        self.boot(OLD_BUILD_STEP)
        self.assertIn("can't open '/etc/board.json'", self.dexec('cat /root/odhcpd.post-upgrade.log'))
        self.assertEqual(self.dexec('uci -q get dhcp.lan.dhcpv4').strip(), 'server')
        self.assertEqual(len(self.ranges()), 1)
        self.assertTrue((self.lease() or '').startswith('192.168.77.'), self.udhcpc)


if __name__ == '__main__':
    unittest.main()
