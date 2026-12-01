"""Execute the boot gate with safe command stubs; no disks or devices touched."""
from helpers import BIN, ShellTest
from pathlib import Path
TOP = Path(__file__).resolve().parents[1]  # this platform directory
REPO = TOP.parents[1]  # repository root: shared sources
import hashlib
import os
from pathlib import Path
import shutil


class ChargeBoot(ShellTest):
    def setUp(self):
        super().setUp()
        self.root=self.tmp/'root'
        for p in ('proc/device-tree/chosen', 'run/mu300', 'tmp'):
            (self.root/p).mkdir(parents=True,exist_ok=True)
        (self.root/'proc/cmdline').write_text('console=ttyS1\n')
        self.args=self.root/'proc/device-tree/chosen/bootargs'
        self.args.write_bytes(b'androidboot.mode=charger\0')
        for name in ('mu300-led','extra-modules','logger','mount','sync','mu300-next-boot'):
            self.stub(name, 'echo "'+name+' $*" >> "$STUBLOG/calls"')
        self.stub('mu300-device','echo "${TEST_MODEL:-u30air}"')
        self.stub('uci','echo "${TEST_POWER_ON-0}"')
        self.stub('mu300-keys','echo "keys $*" >> "$STUBLOG/calls"; exit "${TEST_KEYS:-0}"')
        self.stub('mountpoint','exit 0')
        self.stub('poweroff','echo "poweroff $*" >> "$STUBLOG/calls"; kill -TERM "$PPID"')

    def call(self,shell,**env):
        (self.tmp/'calls').unlink(missing_ok=True)
        return self.script(shell,BIN/'mu300-charge-mode',MU300_BIN=self.stubs,MU300_SYSROOT=self.root,**env)

    def calls(self):
        path=self.tmp/'calls'
        return path.read_text() if path.exists() else ''

    def test_only_explicit_u30air_charger_opt_out_waits(self):
        for shell in self.each_shell():
            for model in ('f50','v50','unknown'):
                self.assertEqual(self.call(shell,TEST_MODEL=model).returncode,0)
                self.assertEqual(self.calls(),'')
            for enabled in ('1', 'invalid'):
                self.assertEqual(self.call(shell,TEST_POWER_ON=enabled).returncode,0)
                self.assertEqual(self.calls(),'')
            self.args.write_bytes(b'androidboot.mode=normal\0')
            self.assertEqual(self.call(shell).returncode,0)
            self.assertEqual(self.calls(),'')
            self.args.write_bytes(b'androidboot.mode=charger\0')

    def test_power_key_and_input_failure_resume_without_radio_commands(self):
        for shell in self.each_shell():
            for result in ('0','1','2'):
                self.assertEqual(self.call(shell,TEST_KEYS=result).returncode,0)
                calls=self.calls()
                self.assertIn('keys -c -L -l 1500',calls)
                self.assertLess(calls.index('mu300-led boot off\n'),calls.index('mu300-led battery\n'))
                self.assertLess(calls.index('mu300-led battery\n'),calls.index('keys -c -L -l 1500\n'))
                self.assertGreater(calls.index('mu300-led boot on\n'),calls.index('keys -c -L -l 1500\n'))
                self.assertNotIn('poweroff',calls)
                self.assertNotIn('AT+',calls)
                self.assertFalse((self.root/'run/mu300/charging-boot').exists())

    def test_unplug_syncs_root_before_backing_mount_and_powers_off(self):
        for shell in self.each_shell():
            # Some BusyBox builds prefer their own poweroff/mount applets to
            # PATH stubs. Never exercise shutdown stubs under standalone ash.
            if Path(shell[0]).name == 'busybox':
                continue
            result=self.call(shell,TEST_KEYS='3')
            self.assertNotEqual(result.returncode,0)  # Stub terminates the wait, no actual shutdown.
            calls=self.calls()
            self.assertIn('mu300-next-boot --rearm',calls)
            self.assertLess(calls.index('mount -o remount,ro /\n'),calls.index('mount -o remount,ro /mnt/mu300-disk'))
            self.assertIn('poweroff -f',calls)
            self.assertNotIn('reboot',calls)
            self.assertIn('mu300-led boot off\n',calls)
            self.assertNotIn('mu300-led boot on\n',calls)

    def test_boot_order_and_enablement(self):
        init=(REPO/'openwrt/overlay/etc/init.d/mu300-charge-mode').read_text()
        self.assertIn('START=09',init)
        (self.root/'tmp/.failsafe').touch()
        for shell in self.each_shell():
            self.assertEqual(self.call(shell).returncode,0)
            self.assertEqual(self.calls(),'')


