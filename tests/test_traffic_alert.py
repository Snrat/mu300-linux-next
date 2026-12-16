"""Global traffic alerts, from kanoqwq/mu300-linux 177081c6 (kano's docs/TRAFFIC-WEB-ALERTS.zh-CN.md has the design).

The projection and the real accounting owner run in an isolated OpenWrt container: ubusd, rpcd sessions and uhttpd's
native /ubus/subscribe SSE, with kano's scenarios unchanged. Set MU300_WIFI_TEST_IMAGE (the extended runner does); no
device or network is touched. Then how the package wires it in: a read-only ACL, LuCI's preload hook, the accounting
owner and the policy event.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest

from helpers import TOP

APP = TOP / 'openwrt/luci-app-mu300'
LIB = APP / 'root/usr/libexec/unisoc-modem'
IMAGE = os.environ.get('MU300_WIFI_TEST_IMAGE')


@unittest.skipUnless(IMAGE and shutil.which('docker'), 'Set MU300_WIFI_TEST_IMAGE to run the accounting owner in OpenWrt')
class Native(unittest.TestCase):
    def run_in(self, exe, script):
        cmd = ['docker', 'run', '--rm', '--pull=never', '--network', 'none', '--platform', 'linux/arm64',
               '--mount', f'type=bind,src={LIB},dst=/policy,readonly',
               '--mount', f'type=bind,src={TOP / "openwrt/tests"},dst=/tests,readonly',
               '--entrypoint', exe, IMAGE, '/tests/' + script]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
        self.assertEqual(r.returncode, 0, r.stdout[-4000:] + r.stderr[-2000:])

    def test_projection(self):
        self.run_in('ucode', 'traffic-alert.uc')

    def test_a_sent_alert_leaves_nothing_in_memory(self):
        self.run_in('ucode', 'traffic-alert-timers.uc')

    def test_accounting_events_sessions_and_sse(self):
        self.run_in('sh', 'traffic-alert-native.sh')


class Wiring(unittest.TestCase):
    def text(self, path):
        return (TOP / path).read_text(encoding='utf-8')

    def test_the_acl_reads_and_subscribes_only(self):
        acl = json.loads((APP / 'root/usr/share/rpcd/acl.d/unisoc-traffic-alert.json').read_text(encoding='utf-8'))
        self.assertEqual(acl, {'luci-app-unisoc-traffic-alert': {
            'description': 'Read-only global traffic alerts',
            'read': {'ubus': {'unisoc.traffic-alerts': ['get', ':subscribe']}}}})

    def test_every_logged_in_page_loads_it(self):
        preload = self.text('openwrt/luci-app-mu300/htdocs/luci-static/resources/preload/unisoc-traffic-alert.js')
        self.assertIn("'require mu300.traffic-alert as TrafficAlert';", preload)
        common = self.text('openwrt/luci-app-mu300/htdocs/luci-static/resources/mu300/common.js')
        self.assertIn("L.require('preload.unisoc-traffic-alert')", common)
        alert = self.text('openwrt/luci-app-mu300/htdocs/luci-static/resources/mu300/traffic-alert.js')
        self.assertIn("L.url('admin','modem','traffic')", alert)
        menu = json.loads(self.text('openwrt/luci-app-mu300/root/usr/share/luci/menu.d/luci-app-mu300.json'))
        self.assertIn('admin/modem/traffic', menu)

    def test_the_accounting_owner_publishes_and_the_policy_notifies(self):
        traffic = self.text('openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/traffic')
        self.assertIn("import * as traffic_alert from './traffic-alert.uc';", traffic)
        self.assertIn('alerts?.changed();', traffic)
        self.assertIn('status: view,', traffic)
        self.assertIn('alerts=traffic_alert.attach(bus,BUS,', traffic)
        policy = self.text('openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/traffic-policy')
        self.assertIn("connection?.event('unisoc.traffic',{policy:true});", policy)

    def test_the_release_lists_name_it(self):
        listed = self.text('tools/build-openwrt-tf-magisk.sh')
        for path in ('./usr/libexec/unisoc-modem/traffic-alert.uc', './www/luci-static/resources/mu300/traffic-alert.js',
                     './www/luci-static/resources/preload/unisoc-traffic-alert.js',
                     './usr/share/rpcd/acl.d/unisoc-traffic-alert.json'):
            self.assertIn(path, listed)


if __name__ == '__main__':
    unittest.main()
