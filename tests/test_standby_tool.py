"""tools/standby-test.sh, which testers run on their own device: the hotspot off and on as auto-sleep does it, the notes of
when it slept, and a report that can be posted. ubus, uci, dmesg and jsonfilter are stand-ins.
"""
import os
import re
import time

from helpers import TOP, ShellTest

TOOL = TOP / 'tools/standby-test.sh'
FAULT = '[  12.5] rwnx_open firmware does not answer after power on aa:bb:cc:dd:ee:0f'


class StandbyTool(ShellTest):
    def setUp(self):
        super().setUp()
        self.dir = self.tmp / 'results'
        self.root = self.tmp / 'root'
        for name, text in (('etc/mu300/image-version', 'mu300-fusion-test\n'), ('etc/mu300/model', 'u30pro\n'),
                           ('proc/uptime', '100.50 1.00\n'), ('etc/mu300/battery/battery.csv', '')):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        self.stub('sleep', f'[ -e {self.tmp}/real ] && exec /bin/sleep "$@"\n'      # time passes in the stand-in uptime
                           f'read -r t x < {self.root}/proc/uptime; echo "$((${{t%.*}}+$1)).00 1.00" > {self.root}/proc/uptime')
        self.stub('dmesg', f'cat {self.tmp}/dmesg 2>/dev/null; true')
        self.stub('uci', 'case "$*" in "-q show wireless") printf "wireless.radio0=wifi-device\\nwireless.spare=wifi-device\\n'
                         'wireless.ap0=wifi-iface\\nwireless.ap0.key=\'secret-key\'\\n";; *spare.disabled) echo 1;; *) exit 1;; esac')
        self.stub('jsonfilter', 'printf "%s" "$2" | sed -n \'s/.*"sleeping": *\\([a-z]*\\).*/\\1/p\'')
        self.stub('ubus', f'''
echo "$*" >> {self.tmp}/calls
case "$1 $2 ${{3:-}}" in
"list hostapd.*"*) [ ! -e {self.tmp}/on ] || echo hostapd.wlan0 ;;
"list hostapd.wlan0"*) [ -e {self.tmp}/on ] ;;
"list unisoc.wifi-sleep"*) [ -e {self.tmp}/service ] ;;
"call hostapd.wlan0 get_status") [ -e {self.tmp}/on ] && echo '{{"status": "ENABLED"}}' ;;
"call network.wireless down") rm -f {self.tmp}/on ;;
"call network.wireless up") [ -e {self.tmp}/broken ] || touch {self.tmp}/on ;;
"call unisoc.wifi-sleep get") [ -e {self.tmp}/service ] && printf '{{\\n\\t"ok": true,\\n\\t"sleeping": false\\n}}\\n' ;;
"listen unisoc.wifi-sleep "*) exec tail -n +1 -f {self.tmp}/events ;;
*) exit 1 ;;
esac''')
        (self.tmp / 'on').touch()

    def tool(self, shell, *args):
        return self.script(shell, TOOL, *args, STANDBY_TEST_DIR=self.dir, STANDBY_TEST_ROOT=self.root)

    def fresh(self):
        for path in self.dir.glob('*'):
            path.unlink()

    def test_the_hotspot_goes_off_and_on_and_stays_on(self):
        for shell in self.each_shell():
            self.fresh()
            (self.tmp / 'dmesg').write_text(FAULT + '\n[1.0] ramoops: WARNING: fine\n')
            r = self.tool(shell, 'cycle', '4')
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.splitlines(), [f'{n}/4: 0' for n in range(1, 5)])
            calls = [c for c in (self.tmp / 'calls').read_text().splitlines() if 'network.wireless' in c]
            self.assertEqual(calls[-2:], ['call network.wireless down {"device":"radio0"}', 'call network.wireless up {"device":"radio0"}'])
            self.assertNotIn('spare', ' '.join(calls), 'a radio that is switched off stays off')
            report = self.tool(shell, 'report').stdout
            self.assertIn('off and on: 4 good, 0 failed; seconds until it was on: 0 / 0 / 0', report)
            self.assertIn('faults in the kernel log: 1\n', report)      # the same line in every round
            self.assertIn('after power on xx:xx', report)
            self.assertNotIn('dd:ee', report)
            self.assertNotIn('secret', report)
            self.assertTrue((self.tmp / 'on').exists())

    def test_three_failures_in_a_row_end_it(self):
        for shell in self.each_shell():
            self.fresh()
            (self.tmp / 'on').touch()
            (self.tmp / 'broken').touch()
            r = self.tool(shell, 'cycle')
            self.assertEqual([line for line in r.stdout.splitlines() if 'failed' in line][:3], ['1/20: failed', '2/20: failed', '3/20: failed'])
            self.assertIn('three times in a row', r.stdout)
            self.assertIn('off and on: 0 good, 3 failed', self.tool(shell, 'report').stdout)
            (self.tmp / 'broken').unlink()
            r = self.tool(shell, 'cycle')
            self.assertEqual((r.returncode, r.stdout), (1, ''), 'no hotspot to test')
            (self.tmp / 'on').touch()
            for bad in ('0', '-1', '1000', '2x'):
                self.assertEqual(self.tool(shell, 'cycle', bad).returncode, 2)

    def test_the_report_of_a_night(self):
        day = 1798300800
        rows, events = [], [f'{day} start']

        def battery(start, end, percent, ma, state='D'):
            rows.extend(f'{t},{percent},{-ma},{-ma*4},3900,{state},300' for t in range(start, end, 60))
        battery(day, day + 600, 90, 400)
        events.append(f'{day+600} asleep')
        battery(day + 600, day + 720, 90, 300)          # the first two minutes do not count
        battery(day + 720, day + 4200, 89, 60)
        events.append(f'{day+4200} awake')
        battery(day + 4200, day + 4800, 88, 400)
        events.append(f'{day+4800} asleep')
        battery(day + 4800, day + 12000, 87, 50)        # then it switches itself off
        battery(day + 40000, day + 40300, 87, 420)
        events.append(f'{day+40000} start')
        (self.root / 'etc/mu300/battery/battery.csv').write_text('\n'.join(rows) + '\n')
        (self.root / 'etc/unisoc-standby.json').write_text('{"time":1798312800,"reason":"standby","capacity":87}\n')
        (self.tmp / 'dmesg').write_text('aicsdio: write retry:  1 \n')
        for shell in self.each_shell():
            self.dir.mkdir(exist_ok=True)
            (self.dir / 'events').write_text('\n'.join(events) + '\n')
            report = self.tool(shell, 'report').stdout
            lines = [re.sub(r'^  \d\d-\d\d \d\d:\d\d  ', '', line) for line in report.splitlines() if re.match(r'  \d\d-', line)]
            self.assertEqual(lines, ['60 90->89 400 60 woken', '119 88->87 400 50 the device was off'], report)
            self.assertIn('write retry 1\n', report)
            self.assertIn('auto-sleep does not run\n', report)
            self.assertIn('last power-off {"time"', report)
            self.assertIn('faults in the kernel log: 0', report)

    def test_the_notes_follow_the_service_and_end(self):
        (self.tmp / 'real').touch()
        events = self.tmp / 'events'
        for shell in self.each_shell():
            self.fresh()
            events.write_text('')
            (self.tmp / 'service').unlink(missing_ok=True)
            self.assertEqual(self.tool(shell, 'start').returncode, 1, 'not on this system')
            (self.tmp / 'service').touch()
            r = self.tool(shell, 'start')
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('Already', self.tool(shell, 'start').stdout)
            with events.open('a') as f:
                for sleeping in ('false', 'true', 'true', 'false'):
                    f.write('{ "unisoc.wifi-sleep": {"ok":true,"sleeping": %s} }\n' % sleeping)
            noted = self.dir / 'events'
            end = time.time() + 8
            while len(noted.read_text().splitlines()) < 3 and time.time() < end:
                time.sleep(0.1)
            self.assertEqual([line.split()[1] for line in noted.read_text().splitlines()], ['start', 'asleep', 'awake'])
            pid = int((self.dir / 'pid').read_text())
            self.assertEqual(self.tool(shell, 'stop').returncode, 0)
            end = time.time() + 5
            while self.alive(pid) and time.time() < end:
                time.sleep(0.1)
            self.assertFalse(self.alive(pid))
            self.assertTrue(noted.exists(), 'the results stay')
            self.tool(shell, 'stop', 'clean')
            self.assertFalse(self.dir.exists())

    @staticmethod
    def alive(pid):
        try:
            os.kill(pid, 0)
            return open(f'/proc/{pid}/stat').read().split()[2] != 'Z'
        except (OSError, ProcessLookupError):
            return False


if __name__ == '__main__':
    import unittest
    unittest.main()
