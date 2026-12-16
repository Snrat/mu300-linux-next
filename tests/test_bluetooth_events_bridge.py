"""The Bluetooth event bridge (openwrt/overlay/usr/lib/unisoc-bluetooth/events.uc) against a fake daemon socket.

openwrt/tests/bluetooth-events-native.sh runs the shipped bridge (lease and poll deadline shortened in a copy) with
ubusd and openwrt/tests/bluetooth-feed.uc in an isolated OpenWrt container: a held poll ends at the deadline, the
daemon is not polled without subscribers, a subscriber after every one left gets events again, and so does one
after the auth lease, and 1000 more events leave nothing behind. Set MU300_WIFI_TEST_IMAGE (the extended runner does); no device or network is touched.
"""
import os
import shutil
import subprocess
import unittest

from helpers import TOP

BRIDGE = TOP / 'openwrt/overlay/usr/lib/unisoc-bluetooth'
IMAGE = os.environ.get('MU300_WIFI_TEST_IMAGE')


@unittest.skipUnless(IMAGE and shutil.which('docker'), 'Set MU300_WIFI_TEST_IMAGE to run the bridge in OpenWrt')
class Native(unittest.TestCase):
    def test_deadline_resubscribe_lease_and_memory(self):
        cmd = ['docker', 'run', '--rm', '--pull=never', '--network', 'none', '--platform', 'linux/arm64',
               '--mount', f'type=bind,src={BRIDGE},dst=/bt,readonly',
               '--mount', f'type=bind,src={TOP / "openwrt/tests"},dst=/tests,readonly',
               '--entrypoint', 'sh', IMAGE, '/tests/bluetooth-events-native.sh']
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        self.assertEqual(r.returncode, 0, r.stdout[-4000:] + r.stderr[-2000:])
        self.assertIn('PASS bridge', r.stdout)


class Source(unittest.TestCase):
    def test_the_test_can_shorten_the_timers(self):
        text = (BRIDGE / 'events.uc').read_text(encoding='utf-8')
        self.assertIn('\nconst AUTH_LEASE = 30000;\n', text)
        self.assertIn('\nconst POLL_DEADLINE = 27000;\n', text)


if __name__ == '__main__':
    unittest.main()
