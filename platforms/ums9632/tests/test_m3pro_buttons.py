"""The M3 Pro's key service: the U30 Pro board without a screen, so no screen program reads its keys.

etc/init.d/m3pro-buttons starts the shared key owner (mu300-sysd) on that model alone and for keys alone. The owner
runs here in the real ucode with a stub for the key helper; `poweroff` is a stub too. The key codes have not been
checked on a device.
"""
from pathlib import Path
import subprocess
import unittest

from helpers import BIN, ShellTest, ucode, ucode_paths
from test_modemd import has_modules

TOP = Path(__file__).resolve().parents[1]
INIT = TOP/'devices/u30pro/overlay/etc/init.d/m3pro-buttons'


class Service(ShellTest):
    def start(self, shell, model, device_model):
        for name, value in (('model', model), ('device-model', device_model)):
            (self.tmp/name).unlink(missing_ok=True)
            if value is not None:
                (self.tmp/name).write_text(value+'\n')
        procd = 'procd_open_instance() { echo OPEN; }\nprocd_set_param() { echo "$*"; }\nprocd_close_instance() { :; }\n'
        body = INIT.read_text().replace('/etc/mu300/', f'{self.tmp}/')
        r = self.sh(shell, procd+body+'\nstart_service\n')
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.splitlines()

    def test_only_the_m3_pro_starts_it(self):
        for shell in self.each_shell():
            for model, device_model, starts in (('u30pro', 'm3pro', True), ('u30pro', None, False), ('u30pro', 'u30pro', False),
                                                ('f50pro', None, False), ('f50pro', 'm3pro', False), (None, 'm3pro', False)):
                self.assertEqual('OPEN' in self.start(shell, model, device_model), starts, (model, device_model))

    def test_it_runs_the_shared_owner_for_keys_only(self):
        for shell in self.each_shell():
            started = self.start(shell, 'u30pro', 'm3pro')
            self.assertIn('env MU300_SYSD_PARTS=keys', started)
            self.assertIn('command /usr/bin/ucode /opt/mu300/bin/mu300-sysd', started)
            # nothing else reads this model's keys: started again however often it ended
            self.assertIn('respawn 3600 5 0', started)


@unittest.skipUnless(ucode() and has_modules(ucode()), 'real ucode required')
class Owner(ShellTest):
    def setUp(self):
        super().setUp()
        self.root = self.tmp/'root'
        for name, value in (('etc/mu300/model', 'u30pro\n'), ('etc/mu300/platform', 'u30pro\n'),
                            ('etc/openwrt_release', ''), ('proc/uptime', '100.00 1.00\n'),
                            ('sys/class/thermal/thermal_zone0/temp', '120000\n')):
            path = self.root/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(value)
        for name in ('mu300-led', 'poweroff', 'logger'):
            self.stub(name, f'echo "{name} $*" >> "$STUBLOG/calls"')
        self.stub('mu300-device', 'echo u30pro')

    def press(self, lines, device_model='m3pro'):
        """What the owner ran for these lines of the key helper, started as the service starts it."""
        (self.root/'etc/mu300/device-model').write_text(device_model+'\n')
        (self.tmp/'calls').unlink(missing_ok=True)
        self.stub('mu300-keys', f"printf '{lines}'")
        r = subprocess.run([*ucode(), *ucode_paths()[2:], str(BIN/'mu300-sysd')], capture_output=True, text=True, timeout=30,
                           env=self.env(MU300_SYSROOT=self.root, MU300_RUN=self.tmp/'run', MU300_BIN=self.stubs,
                                        MU300_SYSD_PARTS='keys', MU300_SYSD_ONCE='1', MU300_SYSD_LOG=self.tmp/'log'))
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = self.tmp/'calls'
        return calls.read_text().splitlines() if calls.exists() else []

    def test_a_power_hold_shuts_down_and_heat_is_the_kernels(self):
        # Keys only: the zone at 120 C gets neither an alarm nor a power off from this instance.
        self.assertEqual(self.press('102 short\\n'), ['mu300-led wake'])
        self.assertEqual(self.press('116 short\\n'), ['mu300-led wake'])
        self.assertEqual(self.press('116 long\\n'), ['mu300-led wake', 'poweroff '])


if __name__ == '__main__':
    unittest.main()
