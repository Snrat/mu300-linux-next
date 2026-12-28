"""The low-battery power off on the UMS9632 models with a battery (U30 Pro, M3 Pro).

The shared guard (openwrt/overlay/usr/libexec/unisoc-battery) runs in the real ucode against a fake /sys; its service
and hotplug gates run in every device shell; and the shipped battery history wakes the shipped guard over a real ubusd.
Every power off is a counter. No device is touched, so this is no hardware acceptance.
"""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

from helpers import ShellTest, requires, ucode
from test_modemd import UBUS, UBUSD, has_modules, wait_for

TOP = Path(__file__).resolve().parents[1]
REPO = TOP.parents[1]  # repository root: shared sources
OVERLAY = REPO/'openwrt/overlay'
GUARD = OVERLAY/'usr/libexec/unisoc-battery'
CONTROL = TOP/'devices/u30pro/native/ui/native-control/overlay'
UV_3100000 = bytes((0, 0x2f, 0x4d, 0x60))

JUDGE = '''
import { assess } from './policy.uc';
import { profile, sample } from './adapter.uc';
const root = ARGV[0], ticks = int(ARGV[1] ?? 0);
const board = profile(root);
if (!board) { print('no board'); exit(0); }
const state = { active: false, count: 0 };
let result = assess(sample(board, root), board, state, false);
for (let i = 0; i < ticks && !result.reason; i++)
    result = assess(sample(board, root), board, state, true);
print(result.reason ?? (result.next ? 'watch ' + result.next : 'run'));
'''


class Sysfs:
    """A U30 Pro's battery, charger and Type-C controller in a scratch root."""

    def __init__(self, root):
        self.root = root
        self.put('run/mu300/device', 'u30pro\n')
        self.put('etc/mu300/model', 'u30pro\n')
        self.put('sys/firmware/devicetree/base/charger-manager/cm-shutdown-voltage', UV_3100000)
        self.battery(type='Battery', present=1, capacity=40, capacity_level='Normal',
                     voltage_now=3800000, current_now=-500000, temp=300)
        self.charger('Not charging', 0)
        self.sink(0)

    def put(self, name, value):
        path = self.root/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value if isinstance(value, bytes) else value.encode())

    def battery(self, **values):
        for name, value in values.items():
            self.put('sys/class/power_supply/u30pro-battery/'+name, f'{value}\n')

    def charger(self, status, online):
        self.put('sys/class/power_supply/u30pro-charger-master/status', status+'\n')
        self.put('sys/class/power_supply/u30pro-charger-master/online', f'{online}\n')

    def sink(self, state):
        # Another extcon comes first: the controller is found by its name, not its number.
        self.put('sys/class/extcon/extcon0/name', 'extcon-usb-gpio\n')
        self.put('sys/class/extcon/extcon0/cable.3/state', '1\n')
        self.put('sys/class/extcon/extcon7/name', '64600000.spi:pmic@1:typec@380\n')
        self.put('sys/class/extcon/extcon7/cable.3/state', f'{state}\n')

    def remove(self, name):
        path = self.root/name
        shutil.rmtree(path) if path.is_dir() else path.unlink()


@unittest.skipUnless(ucode(), 'real ucode required')
class Decision(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)/'root'
        self.sys = Sysfs(self.root)
        self.guard = Path(self.temp.name)/'guard'
        shutil.copytree(GUARD, self.guard)
        (self.guard/'judge.uc').write_text(JUDGE)

    def judge(self, ticks=0):
        r = subprocess.run([*ucode(), str(self.guard/'judge.uc'), str(self.root), str(ticks)],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.warning = r.stderr
        return r.stdout

    def test_only_the_models_with_a_battery(self):
        self.assertEqual(self.judge(), 'run')
        self.sys.put('etc/mu300/device-model', 'm3pro\n')   # the same board and image without a screen
        self.assertEqual(self.judge(), 'run')
        for model in ('f50pro\n', '', 'mu300\n'):
            self.sys.put('etc/mu300/model', model)
            self.assertEqual(self.judge(), 'no board', model)
        self.sys.remove('etc/mu300/model')
        self.assertEqual(self.judge(), 'no board')

    def test_this_drivers_critical_is_not_the_stock_decision(self):
        # u30pro-ump965x-fgu.c says Critical below 5 %, charging or not.
        self.sys.battery(capacity=4, capacity_level='Critical')
        self.assertEqual(self.judge(), 'run')
        self.sys.charger('Charging', 1)
        for capacity in (4, 1, 0):
            self.sys.battery(capacity=capacity)
            self.assertEqual(self.judge(), 'run', capacity)

    def test_an_empty_battery_powers_off_unless_it_charges(self):
        self.sys.battery(capacity=0, capacity_level='Critical')
        self.assertEqual(self.judge(), 'empty')
        self.sys.sink(1)
        self.sys.charger('Charging', 1)
        self.assertEqual(self.judge(), 'run')

    def test_external_power_keeps_an_empty_battery_running(self):
        # "Full" for a moment when charging starts (battery-log.uc saw it during a boot); "Not charging" while the user has
        # paused it, or a moment before it starts
        self.sys.battery(capacity=0, voltage_now=3500000)
        for status in ('Full', 'Not charging'):
            for online, sink in ((1, 1), (1, 0), (0, 1)):
                self.sys.charger(status, online)
                self.sys.sink(sink)
                self.assertEqual(self.judge(), 'run', (status, online, sink))
            self.sys.charger(status, 0)
            self.sys.sink(0)
            self.assertEqual(self.judge(), 'empty', status)
        # a source that cannot hold the battery up: the voltage decides, charging or not
        for status in ('Not charging', 'Charging'):
            self.sys.charger(status, 1)
            self.sys.battery(voltage_now=3200000)
            self.assertEqual(self.judge(4), 'undervoltage', status)

    def test_a_pd_hard_reset_at_zero_percent_is_not_an_unplugged_cable(self):
        self.sys.battery(capacity=0)
        self.sys.charger('Not charging', 0)
        self.sys.sink(1)
        self.assertEqual(self.judge(), 'run')
        self.sys.sink(0)
        self.assertEqual(self.judge(), 'empty')
        # Without the Type-C state the charger alone answers: protection is not lost.
        self.sys.remove('sys/class/extcon/extcon7')
        self.assertEqual(self.judge(), 'empty')

    def test_unreadable_values_decide_nothing(self):
        self.sys.battery(capacity=0)
        for status in ('', 'Unknown', 'garbage'):
            self.sys.charger(status, 0)
            self.assertEqual(self.judge(), 'run', status)
        self.sys.remove('sys/class/power_supply/u30pro-charger-master')
        self.assertEqual(self.judge(), 'run')
        self.sys.charger('Not charging', 0)
        self.sys.remove('sys/class/power_supply/u30pro-battery/capacity')   # the gauge before its first estimate
        self.assertEqual(self.judge(), 'run')
        self.sys.remove('sys/class/power_supply/u30pro-battery')
        self.assertEqual(self.judge(), 'run')

    def test_undervoltage_uses_this_units_own_device_tree(self):
        self.sys.battery(capacity=1, voltage_now=3220000)
        self.assertEqual(self.judge(), 'watch 800')
        self.assertEqual(self.judge(3), 'watch 800')
        self.assertEqual(self.judge(4), 'undervoltage')
        self.sys.battery(capacity=20)                  # the estimate disagrees: only the final voltage decides
        self.assertEqual(self.judge(9), 'watch 800')
        self.sys.battery(voltage_now=3100000)
        self.assertEqual(self.judge(4), 'undervoltage')
        self.sys.remove('sys/class/power_supply/u30pro-charger-master')   # needs no charger status
        self.assertEqual(self.judge(4), 'undervoltage')
        self.sys.battery(voltage_now=3400000)
        self.assertEqual(self.judge(9), 'run')

    def test_no_shutdown_voltage_is_invented(self):
        cell = 'sys/firmware/devicetree/base/charger-manager/cm-shutdown-voltage'
        for value in (None, b'bad', bytes(4)):
            self.sys.remove(cell) if value is None else self.sys.put(cell, value)
            self.sys.battery(capacity=1, voltage_now=3000000)
            self.assertEqual(self.judge(9), 'run', value)
            self.assertIn('no cm-shutdown-voltage', self.warning)
            self.sys.battery(capacity=0)
            self.assertEqual(self.judge(), 'empty', value)


class Gates(ShellTest):
    """The service and the hotplug entry start nothing on a model without a battery."""
    CASES = (('u30air', 'mu300', True), ('u30pro', 'u30pro', True), ('u30pro', 'f50pro', False),
             ('u30pro', None, False), ('f50', 'mu300', False), ('v50', 'mu300', False), ('', None, False))

    def local(self, path, device, model):
        files = {'/etc/mu300/model': self.tmp/'model', '/run/mu300/device': self.tmp/'device',
                 '/opt/mu300/bin/mu300-device': self.tmp/'mu300-device'}
        (self.tmp/'model').unlink(missing_ok=True)
        if model is not None:
            (self.tmp/'model').write_text(model+'\n')
        (self.tmp/'device').write_text(device+'\n')
        files['/opt/mu300/bin/mu300-device'].write_text(f'#!/bin/sh\necho {device}\n')
        files['/opt/mu300/bin/mu300-device'].chmod(0o755)
        text = path.read_text()
        for real, fake in files.items():
            text = text.replace(real, str(fake))
        return text

    def test_service(self):
        procd = ('procd_open_instance() { echo OPEN; }\nprocd_set_param() { :; }\nprocd_close_instance() { :; }\n')
        for shell in self.each_shell():
            for device, model, starts in self.CASES:
                body = self.local(OVERLAY/'etc/init.d/unisoc-battery', device, model)
                r = self.sh(shell, procd+body+'\nstart_service\n')
                self.assertEqual((r.returncode, 'OPEN' in r.stdout), (0, starts), (device, model, r.stderr))

    def test_hotplug(self):
        self.stub('ubus', 'echo "$*" >> "$STUBLOG/sent"')
        for shell in self.each_shell():
            for device, model, sends in self.CASES:
                (self.tmp/'sent').unlink(missing_ok=True)
                body = self.local(OVERLAY/'etc/hotplug.d/power_supply/80-unisoc-battery', device, model)
                r = self.sh(shell, body, ACTION='change')
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual((self.tmp/'sent').exists(), sends, (device, model))


@unittest.skipUnless(ucode() and has_modules(ucode()) and os.access(UBUS, os.X_OK) and os.access(UBUSD, os.X_OK),
                     'real ucode/ubus required')
@requires('root', why='ubusd passes events for UID 0 only, as on the device; others need an ACL')
class HistoryWakesTheGuard(unittest.TestCase):
    """This gauge sends no event for charge or voltage: the history's readings are the only ones there are."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.tmp = Path(self.temp.name)
        self.root = self.tmp/'root'
        self.sys = Sysfs(self.root)
        (self.root/'run').mkdir(exist_ok=True)
        self.socket = self.tmp/'ubus.sock'
        self.start([UBUSD, '-s', str(self.socket)])
        self.assertTrue(wait_for(lambda: subprocess.run([UBUS, '-s', str(self.socket), 'list'],
                                                        capture_output=True).returncode == 0))
        self.off = self.tmp/'off'
        poweroff = self.tmp/'poweroff'
        poweroff.write_text(f'#!/bin/sh\necho off >> "{self.off}"\n')
        poweroff.chmod(0o755)
        # The shipped programs; only their absolute paths and the 10 s reading are this test's own.
        guard = self.tmp/'guard'
        shutil.copytree(GUARD, guard)
        self.edit(guard/'events.uc', ('ubus.connect(null, 2)', f"ubus.connect('{self.socket}', 2)"))
        self.edit(guard/'watch.uc', ('profile()', f"profile('{self.root}')"),
                  ('sample(board)', f"sample(board, '{self.root}')"), ('/sbin/poweroff', str(poweroff)))
        self.watch = guard/'watch.uc'
        self.library = CONTROL/'usr/share/u30pro/battery-log.uc'
        self.history = self.tmp/'battlog.uc'
        shutil.copyfile(CONTROL/'usr/sbin/u30pro-battlog', self.history)
        self.edit(self.history, ("'/usr/share/u30pro/battery-log.uc'", f"'{self.library}'"),
                  ('connect();', f"connect('{self.socket}');"), ('/run/u30pro-battery', f'{self.root}/run/u30pro-battery'),
                  ('/tmp/luci-indexcache', f'{self.tmp}/luci-indexcache'), ('timer.set(10000)', 'timer.set(300)'))

    def edit(self, path, *changes):
        text = path.read_text()
        for old, new in changes:
            self.assertIn(old, text, path.name)
            text = text.replace(old, new)
        path.write_text(text)

    def start(self, argv, **env):
        process = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                   env={**os.environ, **env})

        def stop():
            process.terminate()
            try:
                process.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
        self.addCleanup(stop)
        return process

    def offs(self):
        return len(self.off.read_text().splitlines()) if self.off.exists() else 0

    def test_each_reading_wakes_the_guard_and_one_power_off_follows(self):
        guard = self.start([*ucode(), str(self.watch)])
        history = self.start([*ucode(), str(self.history)], U30PRO_BATTLOG_ROOT=str(self.root))
        self.assertTrue(wait_for(lambda: (self.root/'run/u30pro-battery/present').exists()), 'history did not start')
        time.sleep(1)
        self.assertEqual(self.offs(), 0)
        self.sys.battery(capacity=0, capacity_level='Critical')     # no kernel event comes with this
        self.assertTrue(wait_for(lambda: self.offs() > 0), 'the guard never saw the empty battery')
        time.sleep(1)
        self.assertEqual(self.offs(), 1, 'one request only')
        self.assertIsNone(guard.poll())
        self.assertIsNone(history.poll())

    def test_a_changed_percentage_is_announced_once(self):
        # what standby reads the battery on (wifi-sleep): the U30 Air's gauge sends a kernel event for each percent
        self.sys.battery(capacity=16)
        events = self.start([UBUS, '-s', str(self.socket), '-t', '0', 'listen', 'unisoc.wifi-power', 'unisoc.battery'])
        os.set_blocking(events.stdout.fileno(), False)
        seen = []

        def count(name):
            for line in iter(events.stdout.readline, ''):
                seen.append(line)
            return sum(name in line for line in seen)
        time.sleep(1)
        self.start([*ucode(), str(self.history)], U30PRO_BATTLOG_ROOT=str(self.root))
        self.assertTrue(wait_for(lambda: count('unisoc.battery') >= 3), ''.join(seen))
        self.assertEqual(count('unisoc.wifi-power'), 1, 'the first reading, then none for the same percentage')
        self.sys.battery(capacity=14)
        self.assertTrue(wait_for(lambda: count('unisoc.wifi-power') == 2), ''.join(seen))
        before = count('unisoc.battery')
        self.assertTrue(wait_for(lambda: count('unisoc.battery') >= before+3))
        self.assertEqual(count('unisoc.wifi-power'), 2)

    def test_a_history_that_cannot_be_written_still_wakes_the_guard(self):
        broken = self.tmp/'broken-log.uc'
        broken.write_text(self.library.read_text().replace('function tick() {', "function tick() {\n\tdie('full');"))
        self.edit(self.history, (str(self.library), str(broken)))
        self.start([*ucode(), str(self.watch)])
        self.start([*ucode(), str(self.history)], U30PRO_BATTLOG_ROOT=str(self.root))
        self.assertTrue(wait_for(lambda: (self.root/'run/u30pro-battery/present').exists()), 'history did not start')
        self.sys.battery(capacity=0)
        self.assertTrue(wait_for(lambda: self.offs() == 1), 'the guard never saw the empty battery')


@requires('linux', why='firmware staging runs on Linux')
class Packaging(unittest.TestCase):
    def test_the_service_gets_its_start_and_stop_links(self):
        spec = importlib.util.spec_from_file_location('u30pro_package_guard', TOP/'tools/u30pro-package.py')
        package = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(package)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/'etc/init.d').mkdir(parents=True)
            shutil.copyfile(OVERLAY/'etc/init.d/unisoc-battery', root/'etc/init.d/unisoc-battery')
            shutil.copyfile(REPO/'openwrt/luci-app-mu300/root/etc/init.d/unisoc-wifi-sleep', root/'etc/init.d/unisoc-wifi-sleep')
            for name in ('unisoc-battery', 'unisoc-wifi-sleep'):
                package.enable_service(root, name)
            self.assertEqual({p.name: os.readlink(p) for p in (root/'etc/rc.d').iterdir()},
                             {'S86unisoc-battery': '../init.d/unisoc-battery',
                              'K08unisoc-battery': '../init.d/unisoc-battery',
                              'S97unisoc-wifi-sleep': '../init.d/unisoc-wifi-sleep',
                              'K01unisoc-wifi-sleep': '../init.d/unisoc-wifi-sleep'})


if __name__ == '__main__':
    unittest.main()
