"""Full and ordinary update delivery keeps the traffic ledgers and ships the policy code.

The differential OTA introduction/rollback test left with the OTA engine in phase F.
"""
import json
from pathlib import Path
import unittest

ROOT = next(p for p in Path(__file__).resolve().parents if (p / 'installer').is_dir())
APP = 'luci-app-t551m' if (ROOT/'openwrt/luci-app-t551m').exists() else 'luci-app-mu300'
SOURCE = ROOT / 'openwrt' / APP

FILES = {
    'usr/libexec/unisoc-modem/traffic': 'root/usr/libexec/unisoc-modem/traffic',
    'usr/libexec/unisoc-modem/traffic-policy': 'root/usr/libexec/unisoc-modem/traffic-policy',
    'usr/libexec/unisoc-modem/traffic-policy.uc': 'root/usr/libexec/unisoc-modem/traffic-policy.uc',
    'usr/libexec/rpcd/mu300dash': 'root/usr/libexec/rpcd/mu300dash',
    'www/luci-static/resources/mu300/traffic-controls.js': 'htdocs/luci-static/resources/mu300/traffic-controls.js',
    'www/luci-static/resources/view/mu300/traffic.js': 'htdocs/luci-static/resources/view/mu300/traffic.js',
    'www/luci-static/resources/mu300/common.js': 'htdocs/luci-static/resources/mu300/common.js',
    'usr/share/rpcd/acl.d/luci-app-mu300.json': 'root/usr/share/rpcd/acl.d/luci-app-mu300.json',
    'usr/share/luci/menu.d/luci-app-mu300.json': 'root/usr/share/luci/menu.d/luci-app-mu300.json',
    'etc/init.d/unisoc-traffic': 'root/etc/init.d/unisoc-traffic',
}
name = 'lock-control' if APP == 'luci-app-t551m' else 'lock'
FILES['usr/libexec/unisoc-modem/' + name] = 'root/usr/libexec/unisoc-modem/' + name


class Delivery(unittest.TestCase):
    def test_tracked_full_and_ordinary_update_delivery(self):
        self.assertIn('/etc/unisoc-modem/traffic/', (SOURCE/'root/lib/upgrade/keep.d/unisoc-traffic').read_text())
        self.assertIn('/etc/unisoc-modem/traffic/', (SOURCE/'Makefile').read_text())
        self.assertIn('/usr/libexec/unisoc-modem/*', (SOURCE/'Makefile').read_text())
        acl = json.loads((SOURCE/'root/usr/share/rpcd/acl.d/luci-app-mu300.json').read_text())['luci-app-mu300']
        self.assertIn('traffic_policy_get', acl['read']['ubus']['mu300dash'])
        for method in ('traffic_policy_set', 'traffic_policy_run'):
            self.assertNotIn(method, acl['read']['ubus']['mu300dash'])
        self.assertIn('*', acl['write']['ubus']['mu300dash'])
        for name in ('make-release.sh', 'build-openwrt-tf-magisk.sh'):
            path = ROOT/'tools'/name
            if path.exists():
                text = path.read_text()
                if './usr/libexec/unisoc-modem/traffic-core.uc' in text:
                    self.assertIn('./usr/libexec/unisoc-modem/traffic-policy', text)
                    self.assertIn('./usr/libexec/unisoc-modem/traffic-policy.uc', text)
                    self.assertIn('./www/luci-static/resources/mu300/traffic-controls.js', text)


if __name__ == '__main__': unittest.main(verbosity=2)
