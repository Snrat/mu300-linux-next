"""A uloop timer that has fired stays in memory, with its callback, until cancel() (ucode 2026.01.16, OpenWrt 25.12).

The daemons run for months, so a one-shot timer cancels itself when it fires. The Bluetooth event bridge and the traffic
alert have their own tests with the real programs (test_bluetooth_events_bridge.py, test_traffic_alert.py). All of them
count the objects ucode keeps, gc('count'): the memory of the process also grows with the emulator they run in.
"""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from helpers import BIN, requires, ucode
from test_ucode_whole_match import ucode_sources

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


if __name__ == '__main__':
    unittest.main()
