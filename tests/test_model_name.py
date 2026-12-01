"""The model name (F50, V50, U30Air, M3, U30Pro, F50Pro, M3Pro) and the defaults built from it.

`rootfs/overlay/opt/mu300/lib/model-name.sh` is the one source of the name: the first-boot hostname
(uci-defaults/90-mu300), the Ubuntu hotspot (hotspot-start) and the OpenWrt hotspot (openwrt-wifi-config) use it.
The same file runs in the root (UMS9620) tree and in platforms/ums9632 (UMS9632); each tree holds its own copy.
Unknown models never become another model's name. The tests use stub commands and a fake root, never the device.
"""
import re
import shutil
import subprocess
import unittest

from pathlib import Path
from helpers import BIN, ShellTest
# Shared sources are read relative to this file: platform tests import this module too.
TOP = Path(__file__).resolve().parents[1]

LIB = BIN.parent / 'lib' / 'model-name.sh'
FIRST_BOOT = TOP / 'openwrt' / 'overlay' / 'etc' / 'uci-defaults' / '90-mu300'
PSK = re.compile(r'^[A-HJ-NP-Za-km-z2-9]{12}$')
MODELS = [  # (board, /etc/mu300/model, /etc/mu300/device-model, name)
    ('f50', None, None, 'F50'),
    ('v50', None, None, 'V50'),
    ('u30air', None, None, 'U30Air'),
    ('u30air', None, 'u30air', 'U30Air'),
    ('u30air', None, 'm3', 'M3'),
    ('u30pro', 'u30pro', None, 'U30Pro'),
    ('u30pro', 'f50pro', None, 'F50Pro'),
    ('u30pro', 'u30pro', 'm3pro', 'M3Pro'),
]
UNKNOWN = [  # (board, model, device-model): none of them is any model's name
    ('e5', None, None),
    ('', None, None),
    ('v51', None, None),
    ('u30air', None, 'm4'),
    ('u30pro', None, None),
    ('u30pro', 'u30max', None),
    ('u30pro', 'u30pro', 'm9'),
]


class FakeRoot(ShellTest):
    def setUp(self):
        super().setUp()
        self.root = self.tmp / 'root'
        (self.root / 'etc' / 'mu300').mkdir(parents=True)
        (self.root / 'sys' / 'class' / 'net' / 'wlan0').mkdir(parents=True)
        self.stub('mu300-device', 'printf "%s\\n" "$FAKE_BOARD"')
        self.stub('logger', 'echo "$*" >> "$STUBLOG/logger.log"')
        self.stub('sleep', 'exit 0')

    def device(self, board, model=None, marker=None, mac='02:11:22:33:ab:cd'):
        mu = self.root / 'etc' / 'mu300'
        for name, value in (('model', model), ('device-model', marker)):
            (mu / name).unlink(missing_ok=True)
            if value is not None:
                (mu / name).write_text(value + '\n')
        wlan = self.root / 'sys' / 'class' / 'net' / 'wlan0' / 'address'
        wlan.unlink(missing_ok=True)
        if mac is not None:
            wlan.write_text(mac + '\n')
        return dict(FAKE_BOARD=board, MU300_DEVICE_CMD=self.stubs / 'mu300-device', MU300_SYSROOT=self.root)

    def call(self, shell, code, **env):
        return self.sh(shell, f'. "{LIB}"; {code}', **env)


class ModelName(FakeRoot):
    def test_parses(self):
        for shell in self.each_shell():
            r = subprocess.run(shell + ['-n', str(LIB)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_each_model_has_its_name(self):
        for shell in self.each_shell():
            for board, model, marker, name in MODELS:
                r = self.call(shell, 'mu300_model_name', **self.device(board, model, marker))
                self.assertEqual((r.returncode, r.stdout.strip(), r.stderr), (0, name, ''), (board, model, marker))
                r = self.call(shell, 'mu300_model_name_or_id', **self.device(board, model, marker))
                self.assertEqual((r.returncode, r.stdout.strip(), r.stderr), (0, name, ''), (board, model, marker))

    def test_an_unknown_model_fails_clearly(self):
        for shell in self.each_shell():
            for board, model, marker in UNKNOWN:
                r = self.call(shell, 'mu300_model_name', **self.device(board, model, marker))
                self.assertEqual((r.returncode, r.stdout), (1, ''), (board, model, marker))
                self.assertIn('mu300-model: unknown model', r.stderr)

    def test_an_unknown_model_uses_its_own_id_and_says_so(self):
        cases = [(('e5', None, None), 'e5'), (('', None, None), 'unknown'), (('v51!', None, None), 'v51'),
                 (('u30air', None, 'm4'), 'u30air'), (('u30pro', None, None), 'unknown'),
                 (('u30pro', 'u30max', None), 'u30max'), (('x' * 40, None, None), 'x' * 20)]
        for shell in self.each_shell():
            for args, want in cases:
                (self.tmp / 'logger.log').unlink(missing_ok=True)
                r = self.call(shell, 'mu300_model_name_or_id', **self.device(*args))
                self.assertEqual((r.returncode, r.stdout.strip()), (0, want), args)
                self.assertIn('unknown model, using the device id', r.stderr)
                self.assertIn('unknown model', (self.tmp / 'logger.log').read_text())
                for _, _, _, name in MODELS:
                    self.assertNotEqual(r.stdout.strip(), name)

    def test_real_mu300_device_feeds_the_name(self):
        """The real mu300-device of this tree on a fake device tree (the model files pick the Pro products)."""
        pro = 'platform' in (BIN / 'mu300-device').read_text()
        dts = {'f50': ['proc/device-tree/soc'], 'v50': ['proc/device-tree/soc/ap-ahb/i2c@2270000/aw9523b_led@5b'],
               'u30air': ['proc/device-tree/charger_policy_service']}
        for shell in self.each_shell():
            for board, paths in dts.items():
                dev = self.device(board, None, None)
                dev['MU300_DEVICE_CMD'] = BIN / 'mu300-device'
                shutil.rmtree(self.root / 'proc', ignore_errors=True)
                for p in paths:
                    (self.root / p).mkdir(parents=True)
                r = self.call(shell, 'mu300_model_name', **dev)
                self.assertEqual((r.returncode, r.stdout.strip()), (0, {'f50': 'F50', 'v50': 'V50', 'u30air': 'U30Air'}[board]))
            if pro:
                dev = self.device('u30pro', 'f50pro', None)
                dev['MU300_DEVICE_CMD'] = BIN / 'mu300-device'
                (self.root / 'etc' / 'mu300' / 'platform').write_text('u30pro\n')
                r = self.call(shell, 'mu300_model_name', **dev)
                self.assertEqual((r.returncode, r.stdout.strip()), (0, 'F50Pro'))
                (self.root / 'etc' / 'mu300' / 'platform').unlink()

    def test_mac4_and_default_ssid(self):
        for shell in self.each_shell():
            for mac, want in [('02:11:22:33:ab:cd', 'ABCD'), ('AA:BB:CC:DD:EE:0F\n', 'EE0F'), ('00:00:00:00:00:00', '0000')]:
                r = self.call(shell, 'mu300_wlan_mac4', **self.device('v50', mac=mac.strip()))
                self.assertEqual((r.returncode, r.stdout.strip()), (0, want))
            r = self.call(shell, 'mu300_default_ssid', **self.device('u30air', None, 'm3'))
            self.assertEqual((r.stdout.strip(), r.stderr), ('M3-ABCD', ''))
            for bad in ('', 'not a mac', '02:11:22'):
                r = self.call(shell, 'mu300_wlan_mac4', **self.device('v50', mac=bad))
                self.assertEqual(r.stdout.strip(), '', bad)
            # no MAC: the bare model name and a notice, never a made-up suffix
            r = self.call(shell, 'mu300_default_ssid', **self.device('f50', mac=None))
            self.assertEqual(r.stdout.strip(), 'F50')
            self.assertIn('no wlan0 MAC', r.stderr)

    def test_random_psk_uses_the_unambiguous_alphabet(self):
        for shell in self.each_shell():
            seen = set()
            for _ in range(5):
                r = self.call(shell, 'mu300_random_psk', **self.device('f50'))
                self.assertRegex(r.stdout, PSK)
                seen.add(r.stdout)
            self.assertGreater(len(seen), 1)
            self.assertNotIn('openwrt1234', seen)


class HotspotStartDefault(FakeRoot):
    """hotspot-start up to the hostapd configuration, with no /etc/mu300/hotspot.conf yet."""

    def setUp(self):
        super().setUp()
        if not shutil.which('bash'):
            self.skipTest('no bash')
        self.conf = self.root / 'etc' / 'mu300' / 'hotspot.conf'
        self.out = self.tmp / 'hostapd.conf'
        self.stub('iw', 'case "$*" in "reg get") echo "country CN: DFS-FCC" ;; '
                        'list) cat "$STUBLOG/iwlist" ;; esac; exit 0')
        (self.tmp / 'iwlist').write_text(''.join(f'\t\t\t* {5000 + 5 * c}.0 MHz [{c}] (23.0 dBm)\n'
                                                 for c in (36, 40, 44, 48, 149, 153, 157, 161, 165)))

    def start(self, **device):
        r = subprocess.run(['bash', str(BIN / 'hotspot-start')], capture_output=True, text=True, timeout=60,
                           env=self.env(MU300_HOTSPOT_CONF=self.conf, MU300_HOSTAPD_CONF=self.out,
                                        MU300_HOTSPOT_DRYRUN=1, **device))
        self.assertEqual(r.returncode, 0, r.stderr)
        values = dict(l.split('=', 1) for l in self.conf.read_text().splitlines() if '=' in l)
        return values, dict(l.split('=', 1) for l in self.out.read_text().splitlines() if '=' in l)

    def test_first_boot_ssid_is_model_and_mac(self):
        for board, model, marker, name in MODELS:
            self.conf.unlink(missing_ok=True)
            conf, hostapd = self.start(**self.device(board, model, marker))
            self.assertEqual(conf['SSID'], name + '-ABCD')
            self.assertEqual(hostapd['ssid'], name + '-ABCD')
            self.assertRegex(conf['PSK'], PSK)
            self.assertEqual(hostapd['wpa_passphrase'], conf['PSK'])
            self.assertNotEqual(conf['PSK'], 'openwrt1234')
            self.assertEqual(self.conf.stat().st_mode & 0o777, 0o600)

    def test_generated_file_is_kept_and_not_regenerated(self):
        first, _ = self.start(**self.device('v50'))
        again, _ = self.start(**self.device('v50', mac='02:11:22:33:ff:ff'))
        self.assertEqual(first, again)

    def test_a_file_the_user_or_installer_wrote_wins(self):
        self.conf.write_text('SSID=My Hotspot\nPSK=my own password\nBAND=5\nCHANNEL=auto\nCOUNTRY=CN\n')
        conf, hostapd = self.start(**self.device('v50'))
        self.assertEqual((conf['SSID'], conf['PSK']), ('My Hotspot', 'my own password'))
        self.assertEqual(hostapd['ssid'], 'My Hotspot')

    def test_password_only_file_gets_the_default_name(self):
        self.conf.write_text('PSK=host generated pw\nBAND=5\nCHANNEL=auto\nCOUNTRY=CN\n')
        conf, hostapd = self.start(**self.device('f50'))
        self.assertEqual(hostapd['ssid'], 'F50-ABCD')
        self.assertEqual(hostapd['wpa_passphrase'], 'host generated pw')
        self.assertNotIn('SSID', conf)

    def test_unknown_model_uses_its_id_not_another_name(self):
        conf, hostapd = self.start(**self.device('e5'))
        self.assertEqual(conf['SSID'], 'e5-ABCD')
        self.assertEqual(hostapd['ssid'], 'e5-ABCD')


UCI = '''
case "$1 $2" in
    "-q batch"|"batch ") cat >> "$STUBLOG/uci.batch" ;;
    *) echo "$*" >> "$STUBLOG/uci.other" ;;
esac
exit 0
'''


class OpenwrtWifiConfigDefault(FakeRoot):
    """openwrt-wifi-config (OpenWrt first boot) with a hotspot.conf that names nothing."""

    def setUp(self):
        super().setUp()
        (self.root / 'etc' / 'config').mkdir()
        (self.root / 'sys' / 'class' / 'ieee80211' / 'phy0').mkdir(parents=True)
        (self.root / 'etc' / 'openwrt_release').write_text('DISTRIB_ID=OpenWrt\n')
        self.stub('uci', UCI)
        self.stub('wifi', 'exit 0')

    def configure(self, shell, hotspot, **device):
        (self.tmp / 'uci.batch').unlink(missing_ok=True)
        (self.root / 'etc' / 'mu300' / 'wifi-configured').unlink(missing_ok=True)
        (self.root / 'etc' / 'mu300' / 'hotspot.conf').write_text(hotspot)
        r = self.script(shell, BIN / 'openwrt-wifi-config', **device)
        self.assertEqual(r.returncode, 0, r.stderr)
        batch = (self.tmp / 'uci.batch').read_text()
        return re.search(r"set wireless\.ap0\.ssid='(.*)'", batch).group(1), re.search(r"set wireless\.ap0\.key='(.*)'", batch).group(1)

    def test_no_name_and_no_password_means_model_mac_and_a_random_password(self):
        for shell in self.each_shell():
            for board, model, marker, name in MODELS:
                ssid, key = self.configure(shell, 'BAND=5\nCHANNEL=36\nCOUNTRY=CN\n', **self.device(board, model, marker))
                self.assertEqual(ssid, name + '-ABCD')
                self.assertRegex(key, PSK)

    def test_what_the_installer_chose_is_kept(self):
        for shell in self.each_shell():
            ssid, key = self.configure(shell, 'SSID=From Android\nPSK=android pass\nBAND=5\nCHANNEL=36\nCOUNTRY=CN\n',
                                       **self.device('f50'))
            self.assertEqual((ssid, key), ('From Android', 'android pass'))
            ssid, key = self.configure(shell, 'PSK=host generated\nBAND=5\nCOUNTRY=CN\n', **self.device('v50'))
            self.assertEqual((ssid, key), ('V50-ABCD', 'host generated'))


class FirstBootHostname(FakeRoot):
    """The hostname 90-mu300 sets, with its absolute paths pointed at a scratch directory."""

    def run_first_boot(self, shell, board, model=None, marker=None):
        code = FIRST_BOOT.read_text().replace('/opt/mu300/bin/', f'{self.tmp}/bin/').replace(
            '/opt/mu300/lib/', f'{LIB.parent}/').replace('/etc/inittab', f'{self.tmp}/inittab')
        (self.tmp / 'bin').mkdir(exist_ok=True)
        for name, body in (('mu300-lan-ip', 'echo 192.168.77.1'), ('mu300-device', 'echo "$FAKE_BOARD"')):
            p = self.tmp / 'bin' / name
            p.write_text('#!/bin/sh\n' + body + '\n')
            p.chmod(0o755)
        self.stub('uci', UCI)
        for f in ('uci.batch', 'uci.other'):
            (self.tmp / f).unlink(missing_ok=True)
        script = self.tmp / 'first-boot.sh'
        script.write_text(code)
        dev = self.device(board, model, marker)
        dev['MU300_DEVICE_CMD'] = self.tmp / 'bin' / 'mu300-device'
        r = self.script(shell, script, **dev)
        self.assertEqual(r.returncode, 0, r.stderr)
        return (self.tmp / 'uci.batch').read_text()

    def test_hostname_is_the_model_name_on_every_model(self):
        for shell in self.each_shell():
            for board, model, marker, name in MODELS:
                batch = self.run_first_boot(shell, board, model, marker)
                self.assertIn(f"set system.@system[0].hostname='{name}'\n", batch)
                self.assertNotIn("hostname='mu300'", batch)
                self.assertIn("set network.lan.ipaddr='192.168.77.1'\n", batch)

    def test_unknown_model_hostname_is_its_id(self):
        for shell in self.each_shell():
            batch = self.run_first_boot(shell, 'e5')
            self.assertIn("set system.@system[0].hostname='e5'\n", batch)


if __name__ == '__main__':
    unittest.main()
