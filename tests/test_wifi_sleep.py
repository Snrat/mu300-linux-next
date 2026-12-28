"""Wi-Fi auto sleep, from kanoqwq/mu300-linux 177081c6 with its fixes 2160662c (fresh timers after cancel) and
aedb8e6c (coalesced wake events).

The service runs for real: ucode with uloop timers, a private ubusd, and openwrt/tests/wifi-sleep-fixture.uc standing in
for netifd and hostapd, inside an isolated OpenWrt container (kano's scenarios, unchanged). Set MU300_WIFI_TEST_IMAGE to
a locally built OpenWrt image; the extended runner does. No device, network or radio is touched: the U30 Air's keys,
power events and the hotspot itself are a hardware check of their own.

Then what is Fusion's own: how the images and the package deliver it, the default of 10 minutes (the user's choice,
2026-12-10), and which boards it serves. The U30 Pro's screen side is platforms/ums9632/tests/test_u30pro_wifi_wake.py.
"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

from helpers import TOP, ucode

APP = TOP / 'openwrt/luci-app-mu300'
LIBEXEC = APP / 'root/usr/libexec'
SERVICE = LIBEXEC / 'unisoc-modem/wifi-sleep'
IMAGE = os.environ.get('MU300_WIFI_TEST_IMAGE')


def container(script=None, case=None, command=None):
    cmd = ['docker', 'run', '--rm', '--pull=never', '--network', 'none', '--platform', 'linux/arm64']
    if case:
        cmd += ['--env', 'WIFI_SLEEP_TEST_CASE=' + case]
    for src, dst in ((LIBEXEC / 'unisoc-modem', '/policy'), (LIBEXEC / 'rpcd', '/rpc'),
                     (TOP / 'openwrt/tests', '/tests'), (APP / 'root/etc/hotplug.d', '/hooks')):
        cmd += ['--mount', f'type=bind,src={src},dst={dst},readonly']
    return cmd + ['--entrypoint', 'sh', IMAGE, '-c', command or 'exec sh /tests/' + script]


@unittest.skipUnless(IMAGE and shutil.which('docker'), 'Set MU300_WIFI_TEST_IMAGE to run the service in OpenWrt')
class Service(unittest.TestCase):
    def run_in(self, **kw):
        r = subprocess.run(container(**kw), capture_output=True, text=True, timeout=900)
        self.assertEqual(r.returncode, 0, r.stdout[-4000:] + r.stderr[-2000:])
        return r.stdout

    def test_policy_decisions(self):
        self.run_in(command='exec ucode /tests/wifi-sleep-unit.uc')

    def test_evdev_reader_is_not_used_on_fusion_but_still_parses(self):
        # The E5's evdev client stays in the shared module; Fusion's keys file says "events", so it never attaches.
        self.assertEqual((APP / 'root/usr/share/unisoc-wifi-sleep/keys').read_text().strip(), 'events')
        self.run_in(command=(
            'mkdir -p /tmp/input-fixture/dev/input /tmp/input-fixture/sys/class/input/event0/device/capabilities '
            '/tmp/input-fixture/usr/share/unisoc-wifi-sleep && '
            'echo "10000000000000 0" >/tmp/input-fixture/sys/class/input/event0/device/capabilities/key && '
            'echo evdev >/tmp/input-fixture/usr/share/unisoc-wifi-sleep/keys && '
            'mkfifo /tmp/input-fixture/dev/input/event0 && exec 9<> /tmp/input-fixture/dev/input/event0 && '
            'exec ucode /tests/wifi-sleep-input.uc'))

    def test_idle_deadline_clients_manual_off_and_restart(self):
        self.run_in(script='wifi-sleep-native.sh')

    def test_the_real_timer_fires_after_every_cancellation(self):
        # 2160662c: a cancelled ucode timer never calls back again; every deadline is a fresh timer
        self.assertIn('real uloop expiry', self.run_in(script='wifi-sleep-timers.sh'))

    def test_input_power_keeps_the_hotspot_awake(self):
        self.run_in(script='wifi-sleep-native.sh', case='power')

    def test_the_device_switches_itself_off_in_standby(self):
        self.assertIn('PASS standby', self.run_in(script='wifi-sleep-native.sh', case='standby'))

    def test_connections_of_departed_clients_are_closed(self):
        self.assertIn('PASS left behind', self.run_in(script='wifi-sleep-native.sh', case='left'))

    def test_the_u30_pro_and_its_screen_program(self):
        self.assertIn('PASS U30 Pro', self.run_in(script='wifi-sleep-native.sh', case='pro'))

    def test_the_pro_models_test_and_its_report(self):
        self.assertIn('PASS trial', self.run_in(script='wifi-sleep-native.sh', case='trial'))

    def test_what_may_go_wrong_in_the_pro_models_test(self):
        self.assertIn('PASS trial faults', self.run_in(script='wifi-sleep-native.sh', case='trial-faults'))

    def test_the_numbers_of_the_pro_models_report(self):
        self.assertIn('PASS report', self.run_in(command=(
            'mkdir /tmp/r && TZ=UTC WIFI_SLEEP_ROOT=/tmp/r WIFI_SLEEP_DMESG="cat /tmp/r/dmesg" '
            'exec ucode /tests/standby-test-report.uc')))

    def test_faults_concurrency_and_rpc(self):
        self.run_in(script='wifi-sleep-native.sh', case='faults')

    def test_a_burst_of_wake_events_raises_the_radio_once(self):
        # aedb8e6c: screen, unlock and key events of one interaction are one wake
        self.assertIn('one netifd up per burst', self.run_in(script='wifi-sleep-native.sh', case='wake-events'))

    @unittest.skipUnless(os.environ.get('MU300_WIFI_SLEEP_STRESS'), 'set MU300_WIFI_SLEEP_STRESS for 1500 rounds')
    def test_sustained_events(self):
        self.run_in(script='wifi-sleep-native.sh', case='stress')


class Boards(unittest.TestCase):
    """Boards with a battery whose keys reach the service: the U30 Air's and M3's through mu300-sysd. The U30 Pro's reach
    it through its screen program and the M3 Pro's through mu300-sysd, but there it is a test the user switches on."""

    def supported(self, model='', platform='', device_model='', keys='events', dt=True, battery=True, test=None):
        cmd = ucode()
        if not cmd:
            self.skipTest('ucode required')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'etc/mu300').mkdir(parents=True)
            if model:
                (root / 'etc/mu300/model').write_text(model + '\n')
            if platform:
                (root / 'etc/mu300/platform').write_text(platform + '\n')
            if device_model:
                (root / 'etc/mu300/device-model').write_text(device_model + '\n')
            (root / 'usr/share/unisoc-wifi-sleep').mkdir(parents=True)
            (root / 'usr/share/unisoc-wifi-sleep/keys').write_text(keys + '\n')
            if dt:
                (root / 'proc/device-tree').mkdir(parents=True)
                (root / 'proc/device-tree/charger_policy_service').write_text('')
            supply = root / 'sys/class/power_supply' / ('battery' if battery else 'usb')
            supply.mkdir(parents=True)
            (supply / 'type').write_text(('Battery' if battery else 'USB') + '\n')
            (root / 'config').mkdir()
            (root / 'config/unisoc_modem').write_text(
                "config core 'main'\n" + ("\toption standby_test '%s'\n" % test if test else ''))
            r = subprocess.run(cmd + [str(SERVICE), 'supported'], capture_output=True, text=True, timeout=60,
                               env=dict(os.environ, WIFI_SLEEP_ROOT=str(root), WIFI_SLEEP_CONFIG=str(root / 'config')))
            return r.returncode == 0

    def test_boards_with_a_battery_and_a_key_that_wakes(self):
        self.assertTrue(self.supported())
        self.assertTrue(self.supported(device_model='m3'))
        for marker in ('', 'u30pro', 'm3pro'):
            pro = dict(platform='u30pro', model='u30pro', device_model=marker)
            for dt in (False, True):    # whether a Pro has the U30 Air's node is not known, and does not matter
                self.assertTrue(self.supported(**pro, dt=dt, test='1'))
                for off in (None, '0', 'yes'):
                    self.assertFalse(self.supported(**pro, dt=dt, test=off), 'a test, off until it is switched on')
            self.assertFalse(self.supported(**pro, battery=False, test='1'))
        self.assertFalse(self.supported(platform='u30pro', model='f50pro', test='1'))
        for model in ('f50', 'v50'):
            self.assertFalse(self.supported(model=model, dt=False))
        self.assertFalse(self.supported(dt=False), 'not the U30 Air device tree')
        self.assertFalse(self.supported(battery=False))

    def test_the_pro_images_start_it_where_there_is_a_battery(self):
        package = (TOP / 'platforms/ums9632/tools/u30pro-package.py').read_text(encoding='utf-8')
        selected = package[package.index('    selected = ('):package.index("    rc = ROOT/'etc/rc.d'")]
        self.assertIn("'unisoc-wifi-sleep'", selected)
        self.assertRegex(package, r"if not MODEL\['battery'\]: disabled\.update\(\([^)]*'unisoc-wifi-sleep'")


class Delivery(unittest.TestCase):
    def text(self, path):
        return (TOP / path).read_text(encoding='utf-8')

    def test_images_and_the_package_start_it(self):
        rootfs = self.text('openwrt/build-rootfs.sh')
        self.assertIn('chmod 0755 $R/etc/init.d/unisoc-wifi-sleep\n', rootfs)
        self.assertIn('ln -sf ../init.d/unisoc-wifi-sleep $R/etc/rc.d/S97unisoc-wifi-sleep', rootfs)
        self.assertIn('ln -sf ../init.d/unisoc-wifi-sleep $R/etc/rc.d/K01unisoc-wifi-sleep', rootfs)
        makefile = self.text('openwrt/luci-app-mu300/Makefile')
        for line in ('chmod 0755 $(1)/usr/libexec/unisoc-modem/wifi-sleep',
                     'chmod 0755 $(1)/etc/hotplug.d/power_supply/90-unisoc-wifi-sleep $(1)/etc/hotplug.d/extcon/90-unisoc-wifi-sleep',
                     '/etc/init.d/unisoc-wifi-sleep enable', '/etc/init.d/unisoc-wifi-sleep stop'):
            self.assertIn(line, makefile)
        # A Fusion image carries its rc.d links and a system update brings the new image's: no uci-defaults script.
        self.assertFalse(list((APP / 'root/etc/uci-defaults').glob('*wifi-sleep*')))
        for tool in ('tools/build-openwrt-tf-magisk.sh', 'tools/make-release.sh'):
            listed = self.text(tool)
            for path in ('./usr/libexec/unisoc-modem/wifi-sleep ', './etc/rc.d/S97unisoc-wifi-sleep',
                         './www/luci-static/resources/mu300/wifi-sleep.js'):
                self.assertIn(path, listed, tool)

    def test_ten_minutes_by_default_also_for_kept_configurations(self):
        self.assertRegex(self.text('openwrt/luci-app-mu300/root/etc/config/unisoc_modem'),
                         r"option wifi_sleep_minutes '10'")
        policy = (LIBEXEC / 'unisoc-modem/wifi-sleep.uc').read_text(encoding='utf-8')
        self.assertIn("if (value == null || value === '') return 10;", policy)
        page = (APP / 'htdocs/luci-static/resources/mu300/wifi-sleep.js').read_text(encoding='utf-8')
        self.assertIn("[10,'10 分钟（默认）']", page)

    def test_standby_defaults_are_the_same_everywhere(self):
        # the user's choice of 2026-12-25: off after two hours of standby, early below 15 %, both can be switched off
        config = self.text('openwrt/luci-app-mu300/root/etc/config/unisoc_modem')
        self.assertIn("option standby_poweroff_minutes '120'", config)
        self.assertIn("option standby_low_battery '1'", config)
        for option in ('standby_chosen', 'standby_test', 'standby_key'):
            self.assertNotIn(option, config, "the Pro models': only the user's own choice sets it")
        policy = (LIBEXEC / 'unisoc-modem/wifi-sleep.uc').read_text(encoding='utf-8')
        self.assertIn('export const low_battery = 15;', policy)
        times = [int(n) for n in re.search(r'off_choices = \[(.*?)\]', policy)[1].split(',')]
        page = (APP / 'htdocs/luci-static/resources/mu300/wifi-sleep.js').read_text(encoding='utf-8')
        offered = re.search(r"\[\[30,.*?\]\]", page)[0]
        self.assertEqual([int(n) for n in re.findall(r'\[(\d+),', offered)], [n for n in times if n], 'the page offers what the service takes')
        self.assertIn("[120,'2 小时（默认）']", offered)
        self.assertIn('低于 15%', page)
        # the test containers and hosts are never switched off: only the service's default names the real command
        self.assertIn("getenv('WIFI_SLEEP_POWEROFF') || '/sbin/poweroff'", SERVICE.read_text(encoding='utf-8'))
        for script in ('native', 'timers'):
            self.assertIn('WIFI_SLEEP_POWEROFF="$base/poweroff"', self.text(f'openwrt/tests/wifi-sleep-{script}.sh'))

    def test_rpc_page_and_acl(self):
        dash = self.text('openwrt/luci-app-mu300/root/usr/libexec/rpcd/mu300dash')
        self.assertIn('"wifi_sleep_get": { },', dash)
        self.assertIn('"wifi_sleep_set": { "minutes": "String", "poweroff": "String", "low": "String" },', dash)
        self.assertIn('wifi_sleep_set) ucode "$DASH/wifi-sleep" set "$(inp \'@.minutes\')" "$(inp \'@.poweroff\')" "$(inp \'@.low\')" ;;', dash)
        for line in ('"wifi_sleep_test": { "enabled": "String" },', '"wifi_sleep_report": { },', '"wifi_sleep_clear": { },',
                     'wifi_sleep_test) ucode "$DASH/wifi-sleep" test "$(inp \'@.enabled\')" ;;',
                     'wifi_sleep_report) ucode "$DASH/wifi-sleep" report ;;', 'wifi_sleep_clear) ucode "$DASH/wifi-sleep" clear ;;'):
            self.assertIn(line, dash)
        acl = json.loads(self.text('openwrt/luci-app-mu300/root/usr/share/rpcd/acl.d/luci-app-mu300.json'))['luci-app-mu300']
        reads = acl['read']['ubus']['mu300dash']
        self.assertEqual([m for m in reads if m.startswith('wifi_sleep')], ['wifi_sleep_get', 'wifi_sleep_report'])
        self.assertEqual(acl['write']['ubus']['mu300dash'], ['*'])
        device = self.text('openwrt/luci-app-mu300/htdocs/luci-static/resources/view/mu300/device.js')
        self.assertIn("'require mu300.wifi-sleep as WifiSleep';", device)
        self.assertIn('this._wifiSleep.dispose()', device)

    def test_the_u30_air_and_m3_pro_keys_send_the_wake(self):
        # what they send for which key: test_hotspot_key_toggle
        sysd = self.text('rootfs/overlay/opt/mu300/bin/mu300-sysd')
        hook = re.search(r"if \(parts\.keys && [^\n]*M3PRO_KEYS \|\| exists\(R\+'/proc/device-tree/charger_policy_service'\)[^\n]*\n"
                         r"[^\n]*ubus_connect\(null,1\);\n[^\n]*event\('unisoc\.wifi-wake',\{\}\);", sysd)
        self.assertTrue(hook, 'the key line must publish unisoc.wifi-wake')
        self.assertLess(sysd.index("event('unisoc.wifi-wake'"), sysd.index("if (f[0] == 'uevent')"))


if __name__ == '__main__':
    unittest.main()
