"""The traffic accounting in OpenWrt's ucode: kano's traffic tests, which nothing ran before, and the billing year of
dikeckaan/mu300-linux#519 (tests/traffic_core.uc). Private bus and files in a container, no device. Set
MU300_TEST_OPENWRT_IMAGE (the extended runner does)."""
import os
import shutil
import subprocess
import unittest

from helpers import TOP

LIB = '/src/openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem'
IMAGE = os.environ.get('MU300_TEST_OPENWRT_IMAGE')
# MU300's RPC bootstrap reads the SIM slots and the SMS pool library; only the disposable container's files
SETUP = ("mkdir -p /var/run/ubus /etc/config && printf \"config modem 'main'\\n option sim_slots '2'\\n\" "
         "> /etc/config/unisoc_modem && (ubusd >/dev/null 2>&1 &) && sleep 1 && ")


@unittest.skipUnless(IMAGE and shutil.which('docker'), 'Set MU300_TEST_OPENWRT_IMAGE to run ucode in OpenWrt')
class TrafficCore(unittest.TestCase):
    def run_in(self, shell, zone='UTC0', **env):
        cmd = ['docker', 'run', '--rm', '--pull=never', '--network', 'none', '--platform', 'linux/arm64',
               '-e', 'TZ=' + zone, '-e', 'MU300_SMS_POOL_LIB=/src/rootfs/overlay/opt/mu300/lib/sms-pool.sh',
               '--mount', f'type=bind,src={TOP},dst=/src,readonly', '--mount', f'type=bind,src={TOP},dst=/repo,readonly']
        for k, v in env.items():
            cmd += ['-e', f'{k}={v}']
        r = subprocess.run(cmd + ['--entrypoint', 'sh', IMAGE, '-c', 'cd /tmp && ' + shell],
                           capture_output=True, text=True, timeout=600)
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-3000:])
        return r.stdout

    def test_accounting_rules_and_the_billing_year(self):
        for zone in ('UTC0', 'CET-1CEST,M3.5.0,M10.5.0/3'):
            with self.subTest(zone=zone):
                self.assertIn('checks passed', self.run_in(f'ucode -L {LIB} /src/tests/traffic_core.uc', zone))

    def test_csv_report_and_backup(self):
        self.assertIn('checks passed', self.run_in(f'ucode -L {LIB} /src/tests/traffic_csv.uc'))

    def test_service_and_both_slots(self):
        for script in ('traffic_service', 'traffic_dual'):
            with self.subTest(script=script):
                out = self.run_in(SETUP + f'ucode -L {LIB} /src/tests/{script}.uc', MU300_TEST_TRAFFIC_LIB=LIB)
                self.assertRegex(out, r'checks passed|PASS \d+')

    def test_cut_policy(self):
        # kano's policy suite with its own containers; the stress section stays a manual run
        for section in ('unit', 'worker', 'faults'):
            with self.subTest(section=section):
                r = subprocess.run(['python3', str(TOP / 'openwrt/tests/traffic-policy.py'), '--image', IMAGE,
                                    '--section', section], capture_output=True, text=True, timeout=900)
                self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-3000:])

    def test_browser_rpc(self):
        out = self.run_in('sh /src/tests/traffic_csv_run.sh', TRAFFIC_TEST_SCRIPT='/src/tests/traffic_browser_rpc.uc',
                          TRAFFIC_TEST_LIB=LIB, TRAFFIC_TEST_RPC='/src/openwrt/luci-app-mu300/root/usr/libexec/rpcd/mu300dash')
        self.assertIn('PASS', out)


if __name__ == '__main__':
    unittest.main()
