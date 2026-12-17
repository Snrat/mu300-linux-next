"""The U30 Pro Wi-Fi relay shared with the LAN for the internet only, and the LAN's IPv6 with it, as MU300's wifi-client
shares its joined network (the users' decisions of 2026-12-17): one implementation, mu300.uplink-share (its own test:
tests/test_uplink_share.py), with the relay's profile and glue in mu300.relay-share - the relay's STA, network, IPv6
companion and device as netifd names it, the migration of a relay an update kept, its device's coming and going, and the
relay page's backend (u30pro_relay_share.uc: real uci, mock ubus and fw4); the hotplug handlers. With packets:
test_u30pro_relay_sharing."""
import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

from helpers import BIN, requires, shells, ucode, ucode_paths

TOP = Path(__file__).resolve().parents[1]
REPO = TOP.parents[1]
OVERLAY = TOP / 'devices/u30pro/overlay'
MODULES = OVERLAY / 'usr/share/ucode'
FIXTURE = Path(__file__).resolve().parent / 'u30pro_relay_share.uc'
# uci's shared change files are /tmp/.uci, as on the device, where libuci applies them in every context: the fixture
# gets one of its own (a tmpfs in a private user and mount namespace) and never sees or changes the host's
PRIVATE_UCI = 'mkdir -p /tmp/.uci && mount -t tmpfs -o mode=0755 relay-share /tmp/.uci && : > /tmp/.uci/.fixture && exec "$@"'


def run_ucode(*args, code=None, private_uci=False):
    argv = ucode() + ['-L', f'{MODULES}/*.uc'] + ucode_paths()
    argv += ['-e', code] if code else [str(a) for a in args]
    if private_uci:
        argv = ['unshare', '-rm', 'sh', '-c', PRIVATE_UCI, 'relay-share'] + argv
    return subprocess.run(argv, capture_output=True, text=True, timeout=120)


@unittest.skipUnless(ucode(), 'native ucode with fs/uci modules required')
class RelayShare(unittest.TestCase):
    @requires('linux', 'unshare', why='the fixture\'s own /tmp/.uci, in a private mount namespace')
    def test_the_relay_its_device_and_the_backend(self):
        probe = subprocess.run(['unshare', '-rm', 'sh', '-c', PRIVATE_UCI, 'probe', 'true'], capture_output=True,
                               text=True, timeout=30)
        if probe.returncode:
            self.skipTest('no private user and mount namespace here: ' + probe.stderr.strip())
        with tempfile.TemporaryDirectory(prefix='relay-share-') as d:
            r = run_ucode(FIXTURE, d, private_uci=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn('U30 Pro relay sharing:', r.stdout)

    def test_one_implementation_with_wifi_client(self):
        # the relay's rules are mu300.uplink-share's, as wifi-client's (no copy of the lists to keep equal)
        r = run_ucode(code="import * as s from 'mu300.uplink-share'; import * as r from 'mu300.relay-share'; "
                           "let a = s.rules(r.PROFILE, 'x', [], false).data.firewall, b = s.rules(s.WIFI_CLIENT, 'x', [], false).data.firewall; "
                           "print(sprintf('%J', [a[0].entry, b[0].entry, a[1].entry, b[1].entry]));")
        self.assertEqual(r.returncode, 0, r.stderr)
        a4, b4, a6, b6 = json.loads(r.stdout)
        self.assertEqual((a4, a6), (b4, b6))
        self.assertIn('10.0.0.0/8', a4)
        relay = (MODULES / 'mu300/relay-share.uc').read_text()
        self.assertNotIn('PRIVATE4 =', relay)
        self.assertNotIn('SPECIAL6 =', relay)
        self.assertNotIn('SHARE_PRIVATE4', (BIN / 'wifi-client').read_text())


class RelayHotplug(unittest.TestCase):
    """The handlers: the relay device's coming and going (any device: the relay's has netifd's name), and the LAN's
    ifup at boot with a pause left recorded; one at a time, and nothing they start keeps the lock (fw4 includes leave
    jobs behind)."""
    IFACE = OVERLAY / 'etc/hotplug.d/iface/30-u30pro-relay'
    NET = OVERLAY / 'etc/hotplug.d/net/30-u30pro-relay'

    def test_they_parse_and_close_the_lock_for_what_they_start(self):
        for path in (self.IFACE, self.NET):
            for shell in shells():
                self.assertEqual(subprocess.run(shell + ['-n', str(path)], capture_output=True).returncode, 0, path)
            text = path.read_text()
            self.assertIn('flock 9\n', text)
            for line in text.splitlines():
                if 'u30pro-relay-share' in line and not line.lstrip().startswith('#'):
                    self.assertIn('9>&-', line, line)
        self.assertNotIn('wlan1', self.NET.read_text())

    @requires('flock', why='the handlers lock as on the device')
    def test_an_event_runs_the_helper_once_and_leaves_nothing_holding_the_lock(self):
        with tempfile.TemporaryDirectory(prefix='relay-hotplug-') as d:
            d = Path(d)
            helper = d / 'u30pro-relay-share'
            # the helper leaves a job behind, as fw4's includes can
            helper.write_text('#!/bin/sh\necho "$*" >> "%s/calls"\n/bin/sleep 3 </dev/null >/dev/null 2>&1 &\n' % d)
            helper.chmod(0o755)
            record = d / 'lan6-pause'
            for path, env, recorded, want in (
                    (self.NET, dict(ACTION='add', INTERFACE='phy0-sta0'), False, 'device-add phy0-sta0'),
                    (self.NET, dict(ACTION='add', INTERFACE='wlan1'), False, 'device-add wlan1'),
                    (self.NET, dict(ACTION='remove', INTERFACE='phy0-sta0'), False, 'device-remove phy0-sta0'),
                    (self.NET, dict(ACTION='add', INTERFACE='br-lan'), False, None),
                    (self.NET, dict(ACTION='add', INTERFACE='usb0'), False, None),
                    (self.IFACE, dict(ACTION='ifup', INTERFACE='lan'), True, 'boot'),
                    (self.IFACE, dict(ACTION='ifup', INTERFACE='lan'), False, None),
                    (self.IFACE, dict(ACTION='ifup', INTERFACE='wwan'), True, None),
                    (self.IFACE, dict(ACTION='ifdown', INTERFACE='lan'), True, None)):
                script = path.read_text().replace('/usr/libexec/u30pro-relay-share', str(helper)) \
                                         .replace('/var/run/', f'{d}/').replace('/etc/mu300/lan6-pause', str(record))
                record.write_text('{}\n') if recorded else record.unlink(missing_ok=True)
                for shell in shells():
                    (d / 'calls').unlink(missing_ok=True)
                    r = subprocess.run(shell + ['-c', script], env={'PATH': '/usr/bin:/bin:/usr/sbin:/sbin', **env},
                                       capture_output=True, text=True, timeout=30)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    calls = (d / 'calls').read_text().split('\n')[0] if (d / 'calls').exists() else None
                    self.assertEqual(calls, want, (path.name, env, recorded))
                    if want:
                        free = subprocess.run(['flock', '-n', str(d / 'u30pro-relay.lock'), 'true'])
                        self.assertEqual(free.returncode, 0, 'the lock held after the handler')


class RelayUpdate(unittest.TestCase):
    def test_an_update_gives_a_kept_relay_its_ipv6_companion(self):
        # 99-u30pro runs at the first boot of every image, also after an update that kept /etc/config
        source = (TOP / 'tools/u30pro-package.py').read_text(encoding='utf-8')
        self.assertIn('"/usr/libexec/u30pro-relay-share migrate\\n"', source)
        self.assertIn("for n in wwan wwan6; do", source, 'the shipped wan zone has the companion too')
        network = (OVERLAY / 'etc/config/network').read_text()
        self.assertIn("config interface 'wwan6'\n    option proto 'dhcpv6'\n    option device '@wwan'", network)
        self.assertNotIn("option metric", network.split("config interface 'wwan6'")[1])
        cli = (OVERLAY / 'usr/libexec/u30pro-relay-share').read_text()
        self.assertIn("if (action == 'migrate') { relay.migrate(cursor()); exit(0); }", cli)


if __name__ == '__main__':
    unittest.main()
