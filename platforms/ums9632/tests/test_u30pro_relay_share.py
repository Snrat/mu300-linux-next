"""The U30 Pro Wi-Fi relay shared with the LAN for the internet only, as MU300's wifi-client shares its joined network
(the user's decision of 2026-12-17): mu300.relay-share and the relay page's backend (u30pro_relay_share.uc, real uci,
mock ubus and fw4), the hotplug handlers, and the lists against wifi-client's. With packets: test_u30pro_relay_sharing."""
import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

from helpers import BIN, requires, shells, ucode, ucode_paths

TOP = Path(__file__).resolve().parents[1]
OVERLAY = TOP / 'devices/u30pro/overlay'
MODULES = OVERLAY / 'usr/share/ucode'
FIXTURE = Path(__file__).resolve().parent / 'u30pro_relay_share.uc'


def run_ucode(*args, code=None):
    argv = ucode() + ['-L', f'{MODULES}/*.uc'] + ucode_paths()
    argv += ['-e', code] if code else [str(a) for a in args]
    return subprocess.run(argv, capture_output=True, text=True, timeout=120)


@unittest.skipUnless(ucode(), 'native ucode with fs/uci modules required')
class RelayShare(unittest.TestCase):
    def test_the_rules_the_pause_and_the_backend(self):
        with tempfile.TemporaryDirectory(prefix='relay-share-') as d:
            r = run_ucode(FIXTURE, d)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn('U30 Pro relay sharing:', r.stdout)

    def test_the_same_lists_as_wifi_client(self):
        r = run_ucode(code="import * as s from 'mu300.relay-share'; print(sprintf('%J', [s.PRIVATE4, s.SPECIAL6]));")
        self.assertEqual(r.returncode, 0, r.stderr)
        private4, special6 = json.loads(r.stdout)
        text = (BIN / 'wifi-client').read_text()
        lists = {name: re.search(name + r"='([^']*)'", text)[1].split() for name in ('SHARE_PRIVATE4', 'SHARE_SPECIAL6')}
        self.assertEqual(private4, lists['SHARE_PRIVATE4'])
        self.assertEqual(special6, lists['SHARE_SPECIAL6'])


class RelayHotplug(unittest.TestCase):
    """The handlers: netifd's events of wwan, wwan6 and lan, and the relay device's appearance; one at a time, and
    nothing they start keeps the lock (fw4 includes leave jobs behind)."""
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
        iface = self.IFACE.read_text()
        self.assertIn('wwan|wwan6|lan)', iface)
        self.assertIn('ifup|ifupdate|ifdown)', iface)

    @requires('flock', why='the handlers lock as on the device')
    def test_an_event_runs_the_helper_once_and_leaves_nothing_holding_the_lock(self):
        with tempfile.TemporaryDirectory(prefix='relay-hotplug-') as d:
            d = Path(d)
            helper = d / 'u30pro-relay-share'
            # the helper leaves a job behind, as fw4's includes can
            helper.write_text('#!/bin/sh\necho "$*" >> "%s/calls"\n/bin/sleep 3 </dev/null >/dev/null 2>&1 &\n' % d)
            helper.chmod(0o755)
            for path, env, want in ((self.IFACE, dict(ACTION='ifdown', INTERFACE='wwan6'), 'follow'),
                                    (self.IFACE, dict(ACTION='ifup', INTERFACE='usb0'), None),
                                    (self.NET, dict(ACTION='add', INTERFACE='wlan1'), 'device wlan1'),
                                    (self.NET, dict(ACTION='add', INTERFACE='br-lan'), None)):
                (d / 'calls').unlink(missing_ok=True)
                script = path.read_text().replace('/usr/libexec/u30pro-relay-share', str(helper)) \
                                         .replace('/var/run/', f'{d}/')
                for shell in shells():
                    (d / 'calls').unlink(missing_ok=True)
                    r = subprocess.run(shell + ['-c', script], env={'PATH': '/usr/bin:/bin:/usr/sbin:/sbin', **env},
                                       capture_output=True, text=True, timeout=30)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    calls = (d / 'calls').read_text().split('\n')[0] if (d / 'calls').exists() else None
                    self.assertEqual(calls, want, (path.name, env))
                    if want:
                        free = subprocess.run(['flock', '-n', str(d / 'u30pro-relay.lock'), 'true'])
                        self.assertEqual(free.returncode, 0, 'the lock held after the handler')


if __name__ == '__main__':
    unittest.main()
