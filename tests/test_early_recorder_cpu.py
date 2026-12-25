"""The boot recorder: its CPUs, and where its log goes while /dev is replaced."""
import shutil
from helpers import ShellTest, BIN, requires

class RecorderCPU(ShellTest):
    def test_lowest_capacity_cluster_and_missing_topology(self):
        text=(BIN/'early-recorder').read_text()
        helper=text[text.index('# --- cpus begin'):text.index('# --- cpus end')]
        for shell in self.each_shell():
            root=self.tmp/'cpus'
            for n,capacity in enumerate(['1024','512','512','invalid']):
                p=root/f'cpu{n}'/'cpu_capacity'
                p.parent.mkdir(parents=True,exist_ok=True)
                p.write_text(capacity+'\n')
            result=self.sh(shell,helper+'\nlittle_cpus',MU300_CPUDIR=root)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(result.stdout.strip(),'1,2')
            result=self.sh(shell,helper+'\nlittle_cpus',MU300_CPUDIR=self.tmp/'missing')
            self.assertEqual(result.stdout.strip(),'')


@requires('linux', why='the recorder writes through /proc/self/fd')
class RecorderTarget(ShellTest):
    def recorder(self, check):
        """The script on this test's own /dev and /run, with CHECK in the place of its test for a block device."""
        lib, dev, run, script = self.tmp/'storage.sh', self.tmp/'dev', self.tmp/'run', self.tmp/'early-recorder'
        lib.write_text('mu300_storage_disk() { echo mmcblk0; }\nmu300_storage_part() { echo "p-$1"; }\n')
        text = (BIN/'early-recorder').read_text()
        for old, new in (('. /opt/mu300/lib/storage.sh', f'. "{lib}"'), ('BOOTDEV=/dev/$node', f'BOOTDEV={dev}/$node'),
                         ('[ -b "$BOOTDEV" ]', check)):
            self.assertEqual(text.count(old), 1, old)
            text = text.replace(old, new)
        script.write_text(text.replace('/run/', f'{run}/'))
        return script, dev, run

    def test_a_replaced_dev_gets_no_regular_file_in_the_partitions_place(self):
        # procd mounts an empty /dev after preinit and fills it device by device: here the "partition" leaves the
        # directory during the first round. Every later round still reaches it, and nothing takes its name.
        script, dev, run = self.recorder('[ -f "$BOOTDEV" ]')
        self.stub('sleep', 'echo round >> "$STUBLOG/rounds"; [ ! -e "$STUBLOG/dev/p-boot_b" ] || '
                           'mv "$STUBLOG/dev/p-boot_b" "$STUBLOG/partition"; exec "$REAL_SLEEP" 1')
        self.stub('dmesg', 'echo "kernel log, round $(($(cat "$STUBLOG/rounds" 2>/dev/null | wc -l) + 1))"')
        self.stub('sync', ':'); self.stub('taskset', ':'); self.stub('logread', ':'); self.stub('ps', ':')
        cpu = self.tmp/'cpus/cpu0'
        cpu.mkdir(parents=True); (cpu/'cpu_capacity').write_text('512\n')
        for shell in self.each_shell():
            for path in (dev, run):
                shutil.rmtree(path, ignore_errors=True)
            for name in ('partition', 'rounds'):
                (self.tmp/name).unlink(missing_ok=True)
            dev.mkdir(); (run/'mu300').mkdir(parents=True); (run/'mu300/linux-slot').write_text('b\n')
            with (dev/'p-boot_b').open('wb') as f:
                f.truncate(64 << 20); f.write(b'ANDROID!')
            result = self.script(shell, script, '3', REAL_SLEEP=shutil.which('sleep'), MU300_CPUDIR=cpu.parent)
            self.assertEqual((result.returncode, result.stderr), (0, ''))
            rounds = len((self.tmp/'rounds').read_text().splitlines())
            self.assertGreaterEqual(rounds, 2)
            self.assertEqual(list(dev.iterdir()), [])
            partition = (self.tmp/'partition').read_bytes()
            self.assertEqual((len(partition), partition[:8]), (64 << 20, b'ANDROID!'))
            log = partition[48 << 20:]
            self.assertTrue(log.startswith(b'MU300-PERSIST-BEGIN uptime='), log[:60])
            self.assertIn(b'kernel log, round %d\n' % rounds, log[:log.index(b'MU300-PERSIST-END')])

    def test_a_node_that_goes_before_it_is_opened_is_not_replaced(self):
        # /dev changes right after the check for a block device: no file in its place, no round, and a clean end
        script, dev, run = self.recorder('[ -f "$BOOTDEV" ] && rm "$BOOTDEV"')
        dev.mkdir(); (run/'mu300').mkdir(parents=True); (run/'mu300/linux-slot').write_text('b\n')
        for name in ('dmesg', 'sync', 'taskset', 'logread', 'ps', 'ip', 'systemctl'):
            self.stub(name, ':')
        for shell in self.each_shell():
            (dev/'p-boot_b').write_bytes(b'ANDROID!')
            result = self.script(shell, script, '1')
            self.assertEqual(list(dev.iterdir()), [])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse((run/'mu300-early.txt').exists())
