"""The order in which CPU0's idle states are switched (mu300-lowlatency and cpu-idle.uc).

With WFI disabled and a power-down state enabled, Linux' idle governor must power CPU0 down, whatever latency is
requested. The secure OS then loses the timer it waits on and the modem never starts: seen on a U30 Air, 2026-12-15.
So at no moment may WFI be off while a deeper state is on. inotify reports the writes in the order they happened."""
import ctypes
import json
import os
import struct
import subprocess
import unittest
from pathlib import Path

from helpers import BIN, TOP, ShellTest, requires

LIB = TOP / 'openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/cpu-idle.uc'
IN_CLOSE_WRITE = 0x8
NAMES = ('WFI', 'core-sleep-lit', 'cluster-pd')


class Writes:
    """Files closed after writing, in order."""

    def __init__(self, files):
        self.libc = ctypes.CDLL(None, use_errno=True)
        self.fd = self.libc.inotify_init1(os.O_NONBLOCK)
        if self.fd < 0:
            raise OSError(ctypes.get_errno(), 'inotify_init1')
        self.names = {self.libc.inotify_add_watch(self.fd, os.fsencode(p), IN_CLOSE_WRITE): key
                      for key, p in files.items()}

    def take(self):
        try:
            data = os.read(self.fd, 65536)
        except BlockingIOError:
            return []
        out, at = [], 0
        while at < len(data):
            wd, _, _, size = struct.unpack_from('iIII', data, at)
            out.append(self.names[wd])
            at += 16 + size
        return out

    def close(self):
        os.close(self.fd)


class IdleTree(ShellTest):
    def setUp(self):
        super().setUp()
        self.root = self.tmp / 'root with space'
        base = self.root / 'sys/devices/system/cpu/cpu0/cpuidle'
        self.nodes = {}
        for i, name in enumerate(NAMES):
            (base / f'state{i}').mkdir(parents=True)
            (base / f'state{i}/name').write_text(name + '\n')
            self.nodes[i] = base / f'state{i}/disable'
        self.set(0, 0, 0)

    def set(self, *values):
        for i, v in enumerate(values):
            self.nodes[i].write_text(f'{v}\n')

    def values(self):
        return [int(p.read_text()) for p in self.nodes.values()]

    def replay(self, before, writes, after):
        """The states after each write; every node is written at most once, with the value it ends with."""
        self.assertEqual(len(writes), len(set(writes)), writes)
        now, seen = list(before), [tuple(before)]
        for i in writes:
            now[i] = after[i]
            seen.append(tuple(now))
        self.assertEqual(now, list(after))
        return seen

    def assert_wfi_before_power_down(self, seen):
        for state in seen:
            self.assertFalse(state[0] == 1 and 0 in state[1:], f'CPU0 can only power down at {state}: {seen}')


@requires('linux', why='inotify reports the order of the writes')
class LowLatency(IdleTree):
    def run_script(self, shell, before=(0, 0, 0)):
        self.set(*before)
        w = Writes(self.nodes)
        try:
            r = self.script(shell, BIN / 'mu300-lowlatency', MU300_SYSROOT=self.root)
            return r, self.replay(before, w.take(), self.values())
        finally:
            w.close()

    def test_deepest_state_first(self):
        for shell in self.each_shell():
            r, seen = self.run_script(shell)
            self.assertEqual((r.returncode, r.stderr), (0, ''))
            self.assertEqual(seen, [(0, 0, 0), (0, 0, 1), (0, 1, 1), (1, 1, 1)])
            self.assert_wfi_before_power_down(seen)

    def test_partly_and_already_applied(self):
        for shell in self.each_shell():
            for before in ((0, 0, 1), (0, 1, 1), (1, 1, 1), (0, 1, 0)):
                r, seen = self.run_script(shell, before)
                self.assertEqual((r.returncode, self.values()), (0, [1, 1, 1]), r.stderr)
                self.assert_wfi_before_power_down(seen)

    def test_kernel_without_cpuidle(self):
        for shell in self.each_shell():
            r = self.script(shell, BIN / 'mu300-lowlatency', MU300_SYSROOT=self.tmp / 'empty')
            self.assertEqual((r.returncode, r.stderr), (0, ''))

    def test_a_refused_deep_state_keeps_wfi(self):
        # /dev/full refuses the write; it is no regular file, so the copy under test looks for any file there
        if not Path('/dev/full').exists():
            self.skipTest('no /dev/full')
        for shell in self.each_shell():
            self.set(0, 0, 0)
            self.stub('cat', 'echo 0')
            script = (BIN / 'mu300-lowlatency').read_text().replace('[ -f "$node" ]', '[ -e "$node" ]')
            self.assertIn('[ -e "$node" ]', script)
            copy = self.tmp / 'lowlatency-full'
            copy.write_text(script)
            deep = self.nodes[2]
            deep.unlink()
            deep.symlink_to('/dev/full')
            try:
                r = self.script(shell, copy, MU300_SYSROOT=self.root)
            finally:
                deep.unlink()
                deep.write_text('0\n')
            self.assertEqual(r.returncode, 1)
            self.assertIn('cannot disable CPU0 idle', r.stderr)
            self.assertEqual(self.values(), [0, 0, 0])


@requires('linux', 'ucode', why='runs the production cpu-idle.uc and watches its writes')
class DeepIdleSwitch(IdleTree):
    def setUp(self):
        super().setUp()
        tree = self.root / 'sys/firmware/devicetree/base'
        tree.mkdir(parents=True)
        (tree / 'compatible').write_bytes(b'zte,test\0sprd,ums9620\0')
        (self.root / 'etc').mkdir()

    def call(self, action, before, request=None, **env):
        self.set(*before)
        w = Writes(self.nodes)
        try:
            r = subprocess.run(['ucode', str(LIB), action], input=json.dumps(request or {}), capture_output=True,
                               text=True, env=dict(os.environ, UNISOC_IDLE_ROOT=str(self.root), **env), timeout=20)
            return r.returncode, json.loads(r.stdout), w.take()
        finally:
            w.close()

    def test_wfi_is_available_before_and_while_deep_idle_is_on(self):
        for before in ((1, 1, 1), (1, 0, 1), (0, 1, 1), (0, 0, 0)):
            for enabled in (True, False):
                with self.subTest(before=before, enabled=enabled):
                    code, result, writes = self.call('apply', before, {'enabled': enabled})
                    self.assertEqual((code, result['enabled']), (0, enabled), result)
                    after = [0, 0, 0] if enabled else [0, 1, 1]
                    self.assertEqual(self.values(), after)
                    seen = self.replay(before, writes, after)
                    self.assert_wfi_before_power_down(seen if before != (1, 0, 1) else seen[1:])

    def test_boot_replay_ends_like_apply(self):
        for enabled, after in ((True, [0, 0, 0]), (False, [0, 1, 1])):
            self.assertEqual(self.call('apply', (1, 1, 1), {'enabled': enabled})[0], 0)
            self.assertEqual(self.values(), after)
            code, _, writes = self.call('boot', (0, 0, 0))
            self.assertEqual((code, self.values()), (0, after))
            self.assert_wfi_before_power_down(self.replay((0, 0, 0), writes, after))


if __name__ == '__main__':
    unittest.main()
