"""The U30 Pro's screen and a hotspot that has gone to sleep (unisoc.wifi-sleep): what wakes it, what a key's action is
told, and the Wi-Fi switch. The real screen program and its control script, without hardware.

Waking on a lit screen and an unlock, and the state from before the first press, are kanoqwq/u30pro_openwrt 626f1aa9 and
8e816a76, with his tests; here a call, a notice or the charger lighting the screen does not wake the hotspot.
"""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

TOP = Path(__file__).resolve().parents[1]
NATIVE = TOP/'devices/u30pro/native/tools'
CONTROL = TOP/'devices/u30pro/overlay/usr/sbin/u30pro-panel-control'
HEAD = r'''#define UI_HOST
#define UI_RUN "TEST_RUN"
#define UI_SYSFS "TEST_RUN"
#define access fixture_access
#define main simulator_main
#include "u30pro_ui.c"
#undef main
#undef access
#include <assert.h>
static int record; /* sleep.json: the hotspot sleeps */
int fixture_access(const char *path, int mode)
{
	(void)mode;
	return !strcmp(path, "/run/unisoc-wifi-sleep/sleep.json") && record ? 0 : -1;
}
static void step(const char *name) { printf("== %s\n", name); }
static void later(long ms) { vclock += ms; g_ms = vclock; }
static void tap(int x, int y) { later(1000); ui_touch(T_DOWN, x, y, vclock); later(30); ui_touch(T_UP, x, y, vclock); }
'''
CC = os.environ.get('CC') or next((c for c in ('cc', 'gcc', 'clang') if shutil.which(c)), None)


@unittest.skipUnless(os.name == 'posix' and CC, 'native screen fixture')
class Screen(unittest.TestCase):
    def steps(self, body):
        """The lines each step printed."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'test.c').write_text((HEAD+body).replace('TEST_RUN', tmp))
            r = subprocess.run([CC, '-std=gnu11', '-O1', '-Wall', '-Wextra', '-Werror', '-fsanitize=undefined',
                                '-fno-sanitize-recover=all', '-I', str(NATIVE), str(root/'test.c'), '-lm', '-o', str(root/'test')],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run([str(root/'test')], capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr+r.stdout)
        steps = {}
        for line in r.stdout.splitlines():
            if line.startswith('== '):
                lines = steps[line[3:]] = []
            elif steps:
                lines.append(line)
        return steps

    def test_whoever_lights_or_unlocks_the_screen_wakes_it_and_nothing_else_does(self):
        steps = self.steps(r'''
static const IncomingCall call = { .id = "0123456789abcdef0123456789abcdef", .number = "10000", .label = "SIM 1" };
int main(void)
{
	ui_init_canvases(); later(10000); last_act = g_ms; soft_unlock();
	step("nobody"); for (int i = 0; i < 20; i++) state_write();
	go_sleep(); power_observe(0); power_observe(1); assert(!asleep);          /* the charger */
	go_sleep(); incoming_replace(&call, 1); assert(!asleep); incoming_replace(&call, 0);
	go_sleep(); wake(); assert(!asleep && locked);                            /* the ubus method, a notice */
	step("touch"); go_sleep(); wake_idx = WAKE_KEY; tap(120, 120); assert(asleep);
	step("touch wakes"); wake_idx = WAKE_TAP; tap(120, 120); assert(!asleep && locked);
	step("double"); go_sleep(); wake_idx = WAKE_DOUBLE; tap(120, 120); assert(asleep);
	step("double wakes"); later(-700); ui_touch(T_DOWN, 120, 120, vclock); ui_touch(T_UP, 120, 120, vclock); assert(!asleep);
	step("soft lock"); later(1000); ui_touch(T_DOWN, 120, 120, vclock); later(SOFT_HOLD_MS + 50); touch_tick(vclock);
	ui_touch(T_UP, 120, 120, vclock); assert(!locked); soft_unlock();
	step("PIN"); pin_store("1234"); lock_on = 1; go_sleep(); wake(); pin_open(PIN_UNLOCK);
	pin_press(1); pin_press(2); pin_press(3); pin_press(3); assert(locked);
	pin_press(1); pin_press(2); pin_press(3); pin_press(4); assert(!locked);
	step("always on"); off_idx = NOFF - 1; assert(!OFF_SECS[off_idx]); last_act = vclock; later(RELOCK_MS); apply_idle(vclock); assert(locked && !asleep);
	step("always on, unlocked"); pin_open(PIN_UNLOCK); pin_press(1); pin_press(2); pin_press(3); pin_press(4); assert(!locked);
	step("left at the pad for a new PIN"); pin_open(PIN_AGAIN); strcpy(pin_first, "1234"); last_act = vclock;
	later(RELOCK_MS - 1); apply_idle(vclock); assert(!locked && pin_mode == PIN_AGAIN);
	later(1); apply_idle(vclock); assert(locked && pin_mode == PIN_LOCKSCR && !pin_first[0]);
	step("key"); ui_key_event(115, 50);
	step("charging only"); go_sleep(); charger_only = 1; ui_key_event(116, 50); assert(!asleep); soft_unlock();
	return 0;
}
''')
        wakes = {name: lines.count('WIFI_WAKE') for name, lines in steps.items()}
        self.assertEqual(wakes, {'nobody': 0, 'touch': 0, 'touch wakes': 1, 'double': 0, 'double wakes': 1, 'soft lock': 1, 'PIN': 1,
                                 'always on': 0, 'always on, unlocked': 1, 'left at the pad for a new PIN': 0, 'key': 1, 'charging only': 0})

    def test_a_key_action_is_told_that_the_hotspot_slept_before_the_first_press(self):
        steps = self.steps(r'''
static void slept(int yes) { record = yes; D.wifi_active = !yes; later(20000); }
int main(void)
{
	ui_init_canvases(); later(10000); last_act = g_ms; pin_mode = 0; locked = 0; lock_on = 0;
	key_long = key_double = key_power_double = KA_WIFI;
	step("hold"); slept(1); ui_key_event(102, key_long_ms);
	step("hold, awake"); slept(0); ui_key_event(102, key_long_ms);
	step("double"); slept(1); ui_key_event(102, 50); record = 0; later(100); ui_key_event(102, 50);
	step("double, awake"); slept(0); ui_key_event(102, 50); later(100); ui_key_event(102, 50);
	step("power double"); slept(1); ui_key_event(116, 50); record = 0; later(100); ui_key_event(116, 50);
	step("power double, awake"); slept(0); ui_key_event(116, 50); later(100); ui_key_event(116, 50);
	step("a hold after a click"); slept(1); ui_key_event(102, 50); record = 0; later(100); ui_key_event(102, key_long_ms);
	step("another key between"); slept(1); ui_key_event(116, 50); record = 0; later(50); ui_key_event(115, 5000); later(50); ui_key_event(116, 50);
	/* something else woke it just before, and it is not up yet */
	step("the screen, then a hold"); slept(1); go_sleep(); wake_idx = WAKE_TAP; lock_on = 0; tap(120, 120); record = 0; later(4000); ui_key_event(102, key_long_ms);
	step("power, then a hold"); slept(1); ui_key_event(116, 50); record = 0; later(4000); ui_key_event(102, key_long_ms);
	step("power, then a hold once it is up"); slept(1); ui_key_event(116, 50); record = 0; later(4000); D.wifi_active = 1; ui_key_event(102, key_long_ms);
	step("power, then a hold much later"); slept(1); ui_key_event(116, 50); record = 0; later(15000); ui_key_event(102, key_long_ms);
	step("charging only"); charger_only = 1; slept(1); ui_key_event(102, key_long_ms);
	return 0;
}
''')
        run = {name: [line[len('RUN /usr/sbin/u30pro-panel-control '):] for line in lines if line.startswith('RUN ')]
               for name, lines in steps.items()}
        self.assertEqual(run, {'hold': ['key-long asleep'], 'hold, awake': ['key-long'],
                               'double': ['key-double asleep'], 'double, awake': ['key-double'],
                               'power double': ['key-power-double asleep'], 'power double, awake': ['key-power-double'],
                               'a hold after a click': ['key-long asleep'], 'another key between': ['key-power-double asleep'],
                               'the screen, then a hold': ['key-long asleep'], 'power, then a hold': ['key-long asleep'],
                               'power, then a hold once it is up': ['key-long'], 'power, then a hold much later': ['key-long'],
                               'charging only': []})

    def test_the_wifi_switch_wakes_a_sleeping_hotspot_and_never_saves_it_as_off(self):
        steps = self.steps(r'''
static void hotspot(int active, int sleeping) { D.wifi_enabled = 1; D.wifi_active = active; D.wifi_sleeping = sleeping; later(10000); }
int main(void)
{
	ui_init_canvases(); later(10000); last_act = g_ms;
	step("asleep"); hotspot(0, 1); do_action(H_WIFI_TOGGLE); assert(wifi_want == 1); do_action(H_WIFI_TOGGLE); /* busy */
	step("on"); hotspot(1, 0); do_action(H_WIFI_TOGGLE); assert(wifi_want == 0);
	step("off"); hotspot(0, 0); do_action(H_WIFI_TOGGLE); assert(wifi_want == 1);
	step("off, another one on its radio asleep"); hotspot(0, 1); D.wifi_enabled = 0; do_action(H_WIFI_TOGGLE); assert(wifi_want == 1);
	step("shown as on still"); hotspot(1, 1); do_action(H_WIFI_TOGGLE); assert(wifi_want == 0);
	return 0;
}
''')
        self.assertEqual({name: [line for line in lines if line.startswith(('WIFI', 'RUN'))] for name, lines in steps.items()},
                         {'asleep': ['WIFI_WAKE'], 'on': ['RUN /usr/sbin/u30pro-panel-control wifi-off'],
                          'off': ['RUN /usr/sbin/u30pro-panel-control wifi-on'],
                          'off, another one on its radio asleep': ['RUN /usr/sbin/u30pro-panel-control wifi-on'],
                          'shown as on still': ['RUN /usr/sbin/u30pro-panel-control wifi-off']})
        page = (NATIVE/'ui/pages.h').read_text(encoding='utf-8')
        menu = (NATIVE/'ui/menu.h').read_text(encoding='utf-8')
        self.assertIn('H_WIFI_TOGGLE, "热点", g_ms < wifi_busy_until ? wifi_want : D.wifi_active,', page)
        self.assertIn('D.wifi_active, g_ms < wifi_busy_until, "Wi-Fi", H_WIFI_TOGGLE', menu, 'both show the same')


@unittest.skipUnless(os.name == 'posix', 'POSIX shell fixture')
class Control(unittest.TestCase):
    def test_the_state_reaches_the_shared_action(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            buttons = root/'buttons'
            buttons.write_text(f'#!/bin/sh\nprintf "%s|" "$@" >> {root}/ran; echo >> {root}/ran\n')
            buttons.chmod(0o755)
            control = root/'control'
            control.write_text(CONTROL.read_text().replace('/usr/libexec/unisoc-modem/buttons', str(buttons)))
            for args in (['key-long', 'asleep'], ['key-long'], ['key-double', 'asleep'], ['key-power-double', 'asleep'],
                         ['key-power-double']):
                subprocess.run(['sh', str(control), *args], check=True)
            self.assertEqual((root/'ran').read_text().splitlines(),
                             ['run|function|long|asleep|', 'run|function|long|', 'run|function|double|asleep|',
                              'run|power|double|asleep|', 'run|power|double|'])

    def test_the_switch_has_the_sleep_service_look_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, code in (('hotspot', '[ ! -e "$0.fails" ] || exit 3'), ('ubus', '[ ! -e "$0.fails" ] || exit 4')):
                (root/name).write_text(f'#!/bin/sh\necho "{name} $*" >> {root}/ran\n{code}\n')
                (root/name).chmod(0o755)
            control = root/'control'
            control.write_text(CONTROL.read_text().replace('/usr/libexec/unisoc-modem/hotspot', str(root/'hotspot')))
            env = dict(os.environ, PATH=f'{root}:{os.environ["PATH"]}')
            look = 'ubus -t 3 call unisoc.wifi-sleep refresh'
            for fails, code, ran in ((None, 0, ['hotspot on', look]), ('ubus', 0, ['hotspot on', look]), ('hotspot', 3, ['hotspot on'])):
                (root/'ran').unlink(missing_ok=True)
                if fails:
                    (root/(fails+'.fails')).touch()
                self.assertEqual(subprocess.run(['sh', str(control), 'wifi-on'], env=env).returncode, code)
                self.assertEqual((root/'ran').read_text().splitlines(), ran)


if __name__ == '__main__':
    unittest.main()
