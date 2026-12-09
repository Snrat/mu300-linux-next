"""modem-log-drain: which SIPC log channels the default run drains, per model (mu300-device), and the explicit
NAME NODE form; and that a TERM to the script alone, as procd sends it, ends every reader and wait it started.
/proc/devices, mknod, dd, sleep and mu300-device are stubs; the script is stopped once its drain targets have been
seen."""
import os
import signal
import subprocess
import time
import unittest

from helpers import BIN, ShellTest, requires

SCRIPT = BIN / 'modem-log-drain'


class ModemLogDrain(ShellTest):
    def setUp(self):
        super().setUp()
        # a /proc/devices that lists whatever channel is asked for, and commands that touch nothing real
        self.stub('awk', 'echo 240')
        self.stub('mknod', 'echo "$*" >> "$STUBLOG/mknod.log"')
        self.stub('rm', 'echo "$*" >> "$STUBLOG/rm.log"')
        self.stub('dd', 'echo "$*" >> "$STUBLOG/dd.log"')
        self.stub('sleep', 'exec /bin/sleep 0.2')
        self.log = self.tmp / 'dd.log'

    def device(self, model):
        self.stub('mu300-device', f'echo {model}' if model else 'exit 1')
        return self.stubs / 'mu300-device'

    def run_drain(self, shell, args, device, want, settle=1.0):
        """Run the script until each of WANT (dd 'if=' values) has been read, return (dd reads, stderr)."""
        self.log.unlink(missing_ok=True)
        p = subprocess.Popen(shell + [str(SCRIPT)] + [str(a) for a in args], stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True, start_new_session=True,
                             env=self.env(MU300_DEVICE_CMD=device))
        try:
            end = time.time() + 15
            seen = set()
            while time.time() < end and not set(want) <= seen:
                if self.log.exists():
                    seen = {w.split()[0] for w in self.log.read_text().splitlines()}
                time.sleep(0.1)
            time.sleep(settle)  # an unwanted channel would have started by now
            seen = {w.split()[0] for w in self.log.read_text().splitlines()} if self.log.exists() else set()
        finally:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            _, err = p.communicate()
        return seen, err

    def test_default_channels_per_model(self):
        both = {'if=/dev/slog_nr', 'if=/dev/slog_phy'}
        cases = [('u30pro', {'if=/dev/slog_nr'}), ('f50', both), ('v50', both), ('u30air', both)]
        for model, want in cases:
            for shell in self.each_shell():
                reads, _ = self.run_drain(shell, [], self.device(model), want)
                self.assertEqual(reads, want, model)

    def test_u30pro_makes_only_the_nr_node(self):
        for shell in self.each_shell():
            (self.tmp / 'mknod.log').unlink(missing_ok=True)
            self.run_drain(shell, [], self.device('u30pro'), {'if=/dev/slog_nr'})
            nodes = [l.split()[0] for l in (self.tmp / 'mknod.log').read_text().splitlines()]
            self.assertEqual(set(nodes), {'/dev/slog_nr'})

    def test_unreadable_model_is_reported_and_uses_the_non_pro_set(self):
        for shell in self.each_shell():
            reads, err = self.run_drain(shell, [], self.device(None), {'if=/dev/slog_nr', 'if=/dev/slog_phy'})
            self.assertEqual(reads, {'if=/dev/slog_nr', 'if=/dev/slog_phy'})
            self.assertIn('mu300-device failed', err)

    def test_explicit_arguments_drain_exactly_that_channel_on_every_model(self):
        node = self.tmp / 'node'
        for model in ('u30pro', 'f50'):
            for shell in self.each_shell():
                (self.tmp / 'mknod.log').unlink(missing_ok=True)
                reads, _ = self.run_drain(shell, ['spool-7-5', node], self.device(model), {f'if={node}'})
                self.assertEqual(reads, {f'if={node}'}, model)
                self.assertEqual((self.tmp / 'mknod.log').read_text().split(),
                                 [str(node), 'c', '240', '0'], model)

    def test_explicit_name_alone_uses_the_default_node(self):
        for shell in self.each_shell():
            reads, _ = self.run_drain(shell, ['spool-5-5'], self.device('f50'), {'if=/dev/slog_nr'})
            self.assertEqual(reads, {'if=/dev/slog_nr'})

    # A stop: procd sends TERM to the script's own pid only, and the service shares procd's process group, so
    # whatever the script started must end with it. Readers and waits here block, as dd on an empty channel does.

    @staticmethod
    def group(pgid):
        """Every process of process group PGID, zombies included: an unreaped child would still be listed."""
        found = []
        for d in os.listdir('/proc'):
            if d.isdigit():
                try:
                    stat = open(f'/proc/{d}/stat').read()
                except OSError:
                    continue
                if int(stat[stat.rindex(')') + 2:].split()[2]) == pgid:
                    found.append(int(d))
        return found

    def start(self, shell, args, device):
        for name in ('dd.log', 'sleep.log'):
            (self.tmp / name).unlink(missing_ok=True)
        return subprocess.Popen(shell + [str(SCRIPT)] + [str(a) for a in args], stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True,
                                env=self.env(MU300_DEVICE_CMD=device))

    def wait_for(self, name, lines):
        end = time.time() + 15
        log = self.tmp / name
        while time.time() < end:
            if log.exists() and len(log.read_text().splitlines()) >= lines:
                return log.read_text().splitlines()
            time.sleep(0.1)
        self.fail(f'{name}: fewer than {lines} lines')

    def stop(self, p):
        try:
            os.kill(p.pid, signal.SIGTERM)
            p.wait(timeout=10)
            end = time.time() + 3
            while self.group(p.pid) and time.time() < end:
                time.sleep(0.1)
            left = self.group(p.pid)
        finally:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            if p.poll() is None:
                p.kill()
                p.wait()
        self.assertEqual(left, [], 'left running after the stop')
        self.assertEqual(p.returncode, 0)

    @requires('linux', why='reads process groups from /proc')
    def test_a_stop_takes_every_reader_along(self):
        self.stub('dd', 'echo "$*" >> "$STUBLOG/dd.log"; exec /bin/sleep 60')
        both = ['if=/dev/slog_nr', 'if=/dev/slog_phy']
        for model, args, want in [('f50', [], both), ('u30air', [], both), ('u30pro', [], both[:1]),
                                  ('f50', ['spool-5-5'], both[:1])]:
            for shell in self.each_shell():
                with self.subTest(model=model, args=args):
                    p = self.start(shell, args, self.device(model))
                    reads = self.wait_for('dd.log', len(want))
                    self.assertEqual(sorted(r.split()[0] for r in reads), want)
                    self.stop(p)

    @requires('linux', why='reads process groups from /proc')
    def test_a_stop_during_the_startup_wait_takes_the_sleep_along(self):
        self.stub('awk', ':')  # the channels are not registered yet
        self.stub('sleep', 'echo "$*" >> "$STUBLOG/sleep.log"; exec /bin/sleep 60')
        for model, waits in [('f50', 2), ('u30pro', 1)]:
            for shell in self.each_shell():
                with self.subTest(model=model):
                    p = self.start(shell, [], self.device(model))
                    self.assertEqual(self.wait_for('sleep.log', waits), ['2'] * waits)
                    self.stop(p)
                    self.assertFalse((self.tmp / 'dd.log').exists())

    @requires('linux', why='reads process groups from /proc')
    def test_a_stop_between_two_reads_takes_the_pause_along(self):
        self.stub('dd', 'echo "$*" >> "$STUBLOG/dd.log"')  # the channel closes at once (a modem restart)
        self.stub('sleep', 'echo "$*" >> "$STUBLOG/sleep.log"; exec /bin/sleep 60')
        for shell in self.each_shell():
            p = self.start(shell, [], self.device('f50'))
            self.assertEqual(self.wait_for('sleep.log', 2), ['1', '1'])
            self.stop(p)


if __name__ == '__main__':
    unittest.main()
