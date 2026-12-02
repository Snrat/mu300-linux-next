"""The kernel acceptance round's own tools: the scheduling jitter probe and the kernel log anomaly scan.

The probe is built with the host's C compiler and run for a fraction of a second (its numbers mean nothing here;
its arithmetic, options and output do). The scan runs on fixture logs under every POSIX shell found, and with
MU300_TEST_BUSYBOX (the device's static busybox) also with BusyBox's awk, sort, grep, cut and mktemp.
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from helpers import TOP, ShellTest, requires

PROBE = TOP / 'tests/sched_jitter_probe.c'
SCAN = TOP / 'tests/dmesg_anomaly_scan.sh'
CC = shutil.which('cc') or shutil.which('gcc')

LOG = '''\
[    0.000000] Booting Linux on physical CPU 0x0000000000 [0x412fd050]
[    1.234567] sprd-dwc3 25100000.usb: probe with driver sprd-dwc3 failed with error -22
[    2.000001] wcn_bsp: version magic '6.18.54 SMP preempt mod_unload aarch64' should be '6.18.54 SMP mod_unload aarch64'
[    2.000002] mali_kbase: Unknown symbol kbase_foo (err -2)
[    2.000003] sipa_dele: disagrees about version of symbol sipa_bar
[    2.100000] kmodloader: failed to insert /lib/modules/6.18.54/sprd_wlan_combo.ko
[    3.000000] BUG: scheduling while atomic: kworker/0:1/123/0x00000002
[    3.000001] Call trace:
[    3.100000] BUG: sleeping function called from invalid context at kernel/locking/mutex.c:580
[    3.200000] BUG: using smp_processor_id() in preemptible [00000000] code: sipa-set-rps/456
[    4.000000] WARNING: CPU: 3 PID: 1 at drivers/base/core.c:123 device_add+0x44/0x90
[    4.000001] Call trace:
[  122.000000] INFO: task sipa-set-rps:99 blocked for more than 122 seconds.
[  245.000000] INFO: task sipa-set-rps:99 blocked for more than 245 seconds.
[  246.000000] INFO: task kworker/u16:3:812 blocked for more than 122 seconds.
[  300.000000] watchdog: BUG: soft lockup - CPU#1 stuck for 23s! [kworker/1:2:77]
[  301.000000] rcu: INFO: rcu_preempt detected stalls on CPUs/tasks:
[  302.000000] rcu: INFO: rcu_sched self-detected stall on CPU
[  303.000000] Watchdog detected hard LOCKUP on cpu 2
[  304.000000] BUG: Bad page state in process dd  pfn:12345
[  305.000000] Unable to handle kernel NULL pointer dereference at virtual address 0000000000000008
[  305.000001] Internal error: Oops: 0000000096000005 [#1] PREEMPT SMP
[  306.000000] Kernel panic - not syncing: Oops: Fatal exception
[  307.000000] Out of memory: Killed process 4321 (dnsmasq) total-vm:1234kB
[  308.000000] procd[1]: unhandled level 2 translation fault (11) at 0x00000008, esr 0x92000006
[  309.000000] uhttpd[2345]: segfault at 0 ip 0000 sp 0000 error 4
[  310.000000] rcu: \tRCU CPU stall warnings timeout set to 21 (rcu_cpu_stall_timeout).
[  311.000000] usb 1-1: new high-speed USB device number 2 using xhci-hcd
'''

EXPECTED = '''\
1\tbug Bad page state in process dd  pfn
2\tcall-trace
1\thard-lockup
1\thung-task kworker/uN:N
2\thung-task sipa-set-rps
1\tmodule-insert-failed sprd_wlan_combo.ko
1\tmodule-symbol-version sipa_dele
1\tmodule-unknown-symbol mali_kbase
1\tmodule-vermagic wcn_bsp
1\toom-kill dnsmasq
2\toops
1\tpanic
1\tpreempt-unsafe smp_processor_id() sipa-set-rps
1\tprobe-failed sprd-dwc3 25100000.usb -22
2\trcu-stall
1\tsched-while-atomic kworker/N:N
1\tsegfault procd
1\tsegfault uhttpd
1\tsleep-in-atomic kernel/locking/mutex.c:580
1\tsoft-lockup kworker/N:N
1\twarning drivers/base/core.c:123
'''


@unittest.skipUnless(CC, 'needs a C compiler')
@requires('linux', why='pthread_setaffinity_np, clock_nanosleep(TIMER_ABSTIME)')
class Probe(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='mu300-jitter-')
        cls.exe = Path(cls.tmp.name) / 'sched-jitter'
        subprocess.run([CC, '-O2', '-pthread', '-Wall', '-Wextra', '-Werror', '-o', str(cls.exe), str(PROBE)],
                       check=True, capture_output=True, text=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_probe(self, *args):
        return subprocess.run([str(self.exe), *args], capture_output=True, text=True, timeout=60)

    def rows(self, result):
        return [json.loads(line) for line in result.stdout.splitlines()]

    def test_one_cpu_reports_itself_and_the_total(self):
        cpu = sorted(os.sched_getaffinity(0))[0]
        result = self.run_probe('-d', '0.3', '-i', '1000', '-c', str(cpu), '-l', 'unit test')
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = self.rows(result)
        self.assertEqual([r['cpu'] for r in rows], [cpu, 'all'])
        for row in rows:
            self.assertEqual(row['label'], 'unit test')
            self.assertEqual(row['policy'], 'other')
            self.assertEqual(row['interval_us'], 1000)
            self.assertIsInstance(row['preempt'], str)
            self.assertIn(os.uname().release, row['kernel'])
            # 0.3 s at 1 ms: every deadline either measured or skipped as missed
            self.assertGreater(row['samples'], 100)
            self.assertLessEqual(row['samples'] + row['missed'], 300)
            self.assertLessEqual(row['min_us'], row['avg_us'])
            self.assertLessEqual(row['p50_us'], row['p99_us'])
            self.assertLessEqual(row['p99_us'], row['p999_us'])
            self.assertLessEqual(row['p999_us'], row['max_us'] + 1)
            self.assertLessEqual(row['over_4ms'], row['over_1ms'])
        self.assertEqual(rows[0]['samples'], rows[1]['samples'])

    def test_every_cpu_by_default(self):
        result = self.run_probe('-d', '0.2')
        self.assertEqual(result.returncode, 0, result.stderr)
        cpus = [r['cpu'] for r in self.rows(result)]
        self.assertEqual(cpus, sorted(os.sched_getaffinity(0)) + ['all'])

    def test_unusable_cpu_is_reported_not_hidden(self):
        cpu = max(os.cpu_count() or 1, max(os.sched_getaffinity(0)) + 1) + 64
        if cpu >= 1024:
            self.skipTest('no free CPU number below CPU_SETSIZE')
        result = self.run_probe('-d', '0.1', '-c', str(cpu))
        self.assertEqual(result.returncode, 1)
        rows = self.rows(result)
        self.assertEqual(rows[0]['cpu'], cpu)
        self.assertIn('error', rows[0])
        self.assertEqual(rows[-1]['samples'], 0)

    def test_bad_options(self):
        for args in (['-i', '10'], ['-i', 'x'], ['-d', '0'], ['-c', '1-0'], ['-c', 'a'], ['-p', '100'], ['extra']):
            with self.subTest(args=args):
                self.assertEqual(self.run_probe(*args).returncode, 2)

    @unittest.skipUnless(hasattr(os, 'geteuid') and os.geteuid() == 0, 'SCHED_FIFO needs root')
    def test_fifo_policy(self):
        cpu = sorted(os.sched_getaffinity(0))[0]
        result = self.run_probe('-d', '0.2', '-c', str(cpu), '-p', '10')
        if '"error":"Operation not permitted"' in result.stdout:
            # e.g. WSL: a cgroup with the cpu controller and RT group scheduling refuses SCHED_FIFO even to root;
            # the probe reports it (exit 1) instead of measuring SCHED_OTHER under a fifo label
            self.assertEqual(result.returncode, 1)
            self.skipTest('this host refuses SCHED_FIFO (RT group scheduling)')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual({r['policy'] for r in self.rows(result)}, {'fifo'})


class Scan(ShellTest):
    def setUp(self):
        super().setUp()
        self.log = self.tmp / 'dmesg.txt'
        self.log.write_text(LOG)

    def busybox_stubs(self):
        busybox = os.environ.get('MU300_TEST_BUSYBOX') or shutil.which('busybox')
        if not busybox:
            return False
        for applet in ('awk', 'sort', 'grep', 'cut', 'mktemp', 'sed', 'cat'):
            self.stub(applet, f'exec {busybox} {applet} "$@"')
        return True

    def counts(self, output):
        return ''.join(line + '\n' for line in output.splitlines() if not line.startswith('#'))

    def check_all_shells(self):
        for shell in self.each_shell():
            result = self.script(shell, SCAN, self.log)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines()[0], f'# source {self.log}')
            self.assertEqual(self.counts(result.stdout), EXPECTED)

    def test_signatures(self):
        self.check_all_shells()

    def test_signatures_with_busybox_tools(self):
        if not self.busybox_stubs():
            self.skipTest('set MU300_TEST_BUSYBOX (the device busybox) or put busybox on PATH')
        self.check_all_shells()

    def test_reads_dmesg_without_a_file(self):
        self.stub('dmesg', f'cat {self.log}')
        for shell in self.each_shell():
            result = self.script(shell, SCAN)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(result.stdout.startswith('# kernel '))
            self.assertEqual(self.counts(result.stdout), EXPECTED)

    def test_against_baseline(self):
        # the baseline (R2) already had the vendor threads' hung-task reports and one warning
        base = self.tmp / 'base.txt'
        base.write_text('# kernel 6.18.54 # SMP\n7\thung-task sipa-set-rps\n2\twarning drivers/base/core.c:123\n'
                        '1\thung-task slog\n')
        quiet = self.tmp / 'quiet.txt'
        quiet.write_text('[  122.000000] INFO: task sipa-set-rps:99 blocked for more than 122 seconds.\n'
                         '[    4.000000] WARNING: CPU: 0 PID: 7 at drivers/base/core.c:123 device_add+0x44/0x90\n')
        for shell in self.each_shell():
            same = self.script(shell, SCAN, '--against', base, quiet)
            self.assertEqual(same.returncode, 0, same.stderr)
            self.assertIn('KNOWN\thung-task sipa-set-rps\n', same.stdout)
            self.assertIn('KNOWN\twarning drivers/base/core.c:123\n', same.stdout)
            self.assertIn('GONE\thung-task slog\n', same.stdout)
            self.assertNotIn('NEW\t', same.stdout)
            worse = self.script(shell, SCAN, '--against', base, self.log)
            self.assertEqual(worse.returncode, 1, worse.stderr)
            self.assertIn('NEW\tsched-while-atomic kworker/N:N\n', worse.stdout)
            self.assertIn('NEW\tmodule-vermagic wcn_bsp\n', worse.stdout)
            self.assertIn('KNOWN\thung-task sipa-set-rps\n', worse.stdout)

    def test_usage(self):
        for shell in self.each_shell():
            self.assertEqual(self.script(shell, SCAN, '--against').returncode, 2)
            self.assertEqual(self.script(shell, SCAN, '--against', self.tmp / 'missing').returncode, 2)
            self.assertEqual(self.script(shell, SCAN, self.tmp / 'missing').returncode, 2)
            self.assertEqual(self.script(shell, SCAN, self.log, self.log).returncode, 2)


if __name__ == '__main__':
    unittest.main()
