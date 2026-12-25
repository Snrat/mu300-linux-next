"""A uloop timer that has fired stays in memory, with its callback, until cancel() (ucode 2026.01.16, OpenWrt 25.12).

The daemons run for months, so a one-shot timer cancels itself when it fires. The Bluetooth event bridge and the traffic
alert have their own tests with the real programs (test_bluetooth_events_bridge.py, test_traffic_alert.py). All of them
count the objects ucode keeps, gc('count'): the memory of the process also grows with the emulator they run in.

Two more rules of ucode's uloop and ubus are kept here, for every shipped program: set(-1) is no pause (it runs the callback
at once), and a service that ucode collects periodically (`ucode -g N`) names the request in its handlers.
"""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from helpers import BIN, TOP, requires, ucode
from test_ucode_whole_match import call_args, ucode_sources

# a callback that only drops its own timer: `t = uloop.timer(500, () => { t = null; look(); })`
DROPPED = re.compile(r'([\w.\[\]]+)\s*(?:\?\?)?=\s*uloop\.timer\([^\n]*?(?:function\s*\(\)|\(\)\s*=>)\s*\{\s*\1\s*=\s*null\b')

COUNT = '''
import * as uloop from 'uloop';
%s
let count = 0, first, timer = null, step;
step = function() {
	timer = null;
	if (++count == 100)
		first = gc('count');
	if (count == 1100) {
		printf('%%d\\n', gc('count') - first);
		uloop.end();
		return;
	}
	timer = retimer(timer, 0, step);
};
uloop.init();
step();
uloop.run();
'''

LAMP = '''
import * as uloop from 'uloop';
import { feedback } from 'mu300.f50pro-feedback';
let count = 0, first, owner;
// the bursts of the real lamp with a real timer, only without the 180 ms between two pulses
const timer = (ms, tick) => { let t = uloop.timer(0, tick); return { set: () => t.set(0), cancel: () => t.cancel() }; };
function burst() { owner.event({ id: 'burst' + count, stage: 'start', ordinal: 1, colour: 'white' }); }
owner = feedback(timer, () => null, () => {
	if (++count == 20)
		first = gc('count');
	if (count == 320) {
		printf('%d\\n', gc('count') - first);
		uloop.end();
		return;
	}
	burst();
});
uloop.init();
burst();
uloop.run();
'''

# `timer.set(-1)`: ucode's documentation says that it stops the timer, but libubox takes it for "1 ms ago" and runs the
# callback at once. A wait that is over is a cancelled timer, dropped; the next wait is a new one.
MINUS = re.compile(r'\.\s*set\(\s*-')
# The low-battery guard of the U30 Air "cancels" like this. It costs one more look at the battery, right after the one
# before (test_the_battery_guard_takes_one_more_look). It stays: that path switches the device off, and a change there
# would need its own check on the device.
MINUS_KEPT = {'openwrt/overlay/usr/libexec/unisoc-battery/events.uc': 'cancel: () => timer.set(-1),'}

GUARD = '''
import * as uloop from 'uloop';
import { create_guard } from '%s/guard.uc';
let guard, voltage = 3300000, looks = 0, off = 0;
const timer = uloop.timer(-1, () => guard.tick());
guard = create_guard({ uvlo: { shutdown_uv: 3100000, offset_uv: 120000, check_below_uv: 3400000, interval_ms: 60000, samples: 5 } }, {
	read: () => { looks++; return { present: 1, capacity: 40, level_supported: false, status: 'Discharging', voltage }; },
	schedule: delay => timer.set(delay),
	%s
	poweroff: () => off++
});
uloop.init();
guard.event();          // low: waits a minute for the next look
voltage = 3800000;
guard.event();          // recovered: nothing to wait for
let end = uloop.timer(400, () => uloop.end());
uloop.run();
printf('%%d %%d\\n', looks, off);
'''


def collected_services(sources):
    """The programs started with `ucode -g N` in init scripts or their own first line, each with the modules it loads."""
    found = {}
    for script in sorted(p for base in ('openwrt', 'platforms', 'rootfs') for p in (TOP / base).rglob('etc/init.d/*') if p.is_file()):
        for path in re.findall(r'\bucode\b[^\n]*?\s-g\s*\d+\s+(?:-\S+\s+)*(/\S+)', script.read_text(encoding='utf-8')):
            found[path] = [name for name in sources if name.endswith(path)]
    for name, path in sources.items():
        if re.match(r'#!\S*ucode\b.*\s-g', path.read_text(encoding='utf-8')):
            found[name] = [name]
    for names in found.values():
        for name in names:      # grows while it is walked: the modules of the modules
            text = sources[name].read_text(encoding='utf-8')
            for module in re.findall(r"^import\b[^;]*?\bfrom\s+'([^']+)'", text, re.M):
                if module.startswith('./'):
                    more = [(Path(name).parent / module).as_posix()]
                else:
                    more = [n for n in sources if n.endswith('/usr/share/ucode/' + module.replace('.', '/') + '.uc')]
                names += [n for n in more if n in sources and n not in names]
    return found


def nameless_handlers(text):
    """Handlers of a ucode source that get a ubus request and do not name it: the `call` of a published method and the
    first function of bus.subscriber(). Each as its source text."""
    handlers = [text[m.end():].lstrip() for m in re.finditer(r'(?<![\w.])call\s*:', text)]
    handlers += [call_args(text, m.end() - 1)[0].strip() for m in re.finditer(r'\.subscriber\(', text)]
    found = []
    for handler in handlers:
        name = re.match(r'(\w+)\s*(?:[,})]|$)', handler)
        if name and name[1] != 'function':      # a function of the file: its own parameters
            named = re.search(r'\bfunction\s+' + name[1] + r'\s*\(\s*\w|\b' + name[1] + r'\s*=\s*(?:function\s*\(\s*\w|\(\s*\w|\w+\s*=>)', text)
        else:
            named = re.match(r'function\s*\w*\s*\(\s*\w|\(\s*\w[^)]*\)\s*=>|\w+\s*=>', handler)
        if not named:
            found.append(handler.split('\n')[0][:60])
    return found


class FiredTimers(unittest.TestCase):
    def test_no_shipped_program_only_drops_a_fired_timer(self):
        for text in ('t = uloop.timer(500, () => { t = null; look(); });', 't ??= uloop.timer(500, function() { t = null; look(); });',
                     'a[code] = uloop.timer(5, () => { a[code] = null; });', 't=uloop.timer(40,()=>{\n    t=null;\n'):
            self.assertTrue(DROPPED.search(text), text)
        found = [name for name, path in ucode_sources() if DROPPED.search(path.read_text(encoding='utf-8'))]
        self.assertEqual(found, [])

    @requires('ucode', why='the objects a fired timer leaves')
    def test_the_lamp_timer_of_mu300_sysd_leaves_nothing_behind(self):
        source = (BIN / 'mu300-sysd').read_text(encoding='utf-8')
        helpers = source[source.index('function once(ms, cb) {'):source.index('// names DIR PREFIX:')]
        kept = {}
        for name, text in (('shipped', helpers), ('plain', 'function retimer(old, ms, cb) { old?.cancel(); return uloop.timer(ms, cb); }')):
            with tempfile.TemporaryDirectory() as folder:
                script = Path(folder) / 'timers.uc'
                script.write_text(COUNT % text)
                r = subprocess.run(ucode() + [str(script)], capture_output=True, text=True, timeout=120)
            self.assertEqual((r.returncode, r.stderr), (0, ''))
            kept[name] = int(r.stdout)
        self.assertLess(kept['shipped'], 10)
        self.assertGreaterEqual(kept['plain'], 1000)   # what this test would see without the helper

    def run_ucode(self, text, *options):
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / 'check.uc'
            script.write_text(text)
            r = subprocess.run(ucode() + [*options, str(script)], capture_output=True, text=True, timeout=120)
        self.assertEqual((r.returncode, r.stderr), (0, ''))
        return [int(n) for n in r.stdout.split()]

    @requires('ucode', why='the objects a burst of the lamp leaves')
    def test_the_sim_key_lamp_of_the_f50_pro_leaves_nothing_behind(self):
        modules = TOP / 'platforms/ums9632/devices/f50pro/overlay/usr/share/ucode'
        self.assertLess(self.run_ucode(LAMP, '-L', f'{modules}/*.uc')[0], 10)

    def test_minus_one_is_no_pause(self):
        for text in ('notify.set(-1);', 'lease . set( -1 )', 'cancel: () => timer.set(-1),'):
            self.assertTrue(MINUS.search(text), text)
        self.assertFalse(MINUS.search('timer.set(delay - 1); t = uloop.timer(-1, look);'))
        found = {name: [line.strip() for line in path.read_text(encoding='utf-8').splitlines() if MINUS.search(line)]
                 for name, path in ucode_sources()}
        self.assertEqual({name: lines for name, lines in found.items() if lines},
                         {name: [line] for name, line in MINUS_KEPT.items()})

    @requires('ucode', why='the one more look')
    def test_the_battery_guard_takes_one_more_look(self):
        folder = TOP / 'openwrt/overlay/usr/libexec/unisoc-battery'
        for cancel, looks in ((MINUS_KEPT['openwrt/overlay/usr/libexec/unisoc-battery/events.uc'], 3), ('cancel: () => timer.cancel(),', 2)):
            self.assertEqual(self.run_ucode(GUARD % (folder.as_posix(), cancel)), [looks, 0], cancel)


class NamedRequests(unittest.TestCase):
    """A request that its handler does not name belongs to nobody while the handler runs, and the collection of `ucode -g N`
    frees it: the caller gets no answer. With ucode 2026.07.09 (b885dd0f), which the images hold back but the package page
    offers, the traffic alerts lost 192 of 3836 calls that way, and a small service whose subscriber ignored its
    notifications ended with SIGSEGV within 300 of them."""

    def test_the_check_sees_a_nameless_request(self):
        for text in ("bus.publish('a', {get:{call:()=>status()}});", "bus.publish('a', {get:{args:{x:''},call: function() { return 1; }}});",
                     "function snapshot() { return {}; }\nbus.publish('a', {get:{call:snapshot}});", 'let look = () => 1;\nlet o = {get: {call: look}};',
                     "bus.subscriber(()=>schedule(),()=>schedule(),['hostapd.*']);", 'function heard() {}\nbus.subscriber(heard, gone);'):
            self.assertEqual(len(nameless_handlers(text)), 1, text)
        for text in ("bus.publish('a', {get:{call:req=>status()}, set:{call:(req)=>1}, put:{call:function(req) { return 1; }}});",
                     "function snapshot(req) { return {}; }\nbus.publish('a', {get:{call:snapshot}});", 'let look = req => 1;\nlet o = {get: {call: look}};',
                     "bus.subscriber(req=>schedule(),()=>schedule(),['hostapd.*']); bus.call('a', 'b', {}); handler.call(req);"):
            self.assertEqual(nameless_handlers(text), [], text)

    def test_every_handler_of_a_collected_service_names_its_request(self):
        sources = dict(ucode_sources())
        services = collected_services(sources)
        self.assertEqual(sorted(services), ['/usr/libexec/unisoc-modem/traffic', '/usr/libexec/unisoc-modem/wifi-sleep'])
        folder = 'openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/'
        self.assertIn(folder + 'traffic-alert.uc', services['/usr/libexec/unisoc-modem/traffic'])
        self.assertIn(folder + 'wifi-sleep-input.uc', services['/usr/libexec/unisoc-modem/wifi-sleep'])
        found = {name: nameless_handlers(sources[name].read_text(encoding='utf-8')) for names in services.values() for name in names}
        self.assertEqual({name: handlers for name, handlers in found.items() if handlers}, {})


if __name__ == '__main__':
    unittest.main()
