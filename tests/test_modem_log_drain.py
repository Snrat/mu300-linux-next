"""modem-log-drain: which SIPC log channels the default run drains, per model (mu300-device), and the explicit
NAME NODE form. /proc/devices, mknod, dd and mu300-device are stubs; the script is stopped once its drain targets
have been seen."""
import os
import signal
import subprocess
import time
import unittest

from helpers import BIN, ShellTest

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


if __name__ == '__main__':
    unittest.main()
