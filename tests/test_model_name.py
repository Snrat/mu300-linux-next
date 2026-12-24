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


# uci for 90-mu300: batches and other calls are recorded; `uci -q get` answers from FAKE_* (a configuration that was
# set up has system.mu300_leds; FAKE_USB_PIN: it has dhcp.mu300_usb, with this MAC; FAKE_LAN: its network.lan.ipaddr; FAKE_NO_WAN: it
# has no network.wan; FAKE_WAN_PROTO: wan's proto, mu300cell when not given; FAKE_WAN_METRIC: its network.wan.metric),
# `uci -q show dhcp` from FAKE_DHCP_SHOW (the other packages show nothing)
FIRST_BOOT_UCI = '''
case "$1 $2" in
    "-q batch"|"batch ") cat >> "$STUBLOG/uci.batch" ;;
    "-q get")
        echo "$*" >> "$STUBLOG/uci.other"
        case "$3" in
            system.mu300_leds) [ -n "$FAKE_SET_UP" ] || exit 1; echo mu300_leds ;;
            dhcp.mu300_usb) [ -n "$FAKE_USB_PIN" ] || exit 1; echo host ;;
            dhcp.mu300_usb.mac) [ -n "$FAKE_USB_PIN" ] || exit 1; echo "$FAKE_USB_PIN" ;;
            network.lan.ipaddr) [ -n "$FAKE_LAN" ] || exit 1; echo "$FAKE_LAN" ;;
            network.wan.proto) [ -z "$FAKE_NO_WAN" ] || exit 1; echo "${FAKE_WAN_PROTO:-mu300cell}" ;;
            network.wan.metric) [ -n "$FAKE_WAN_METRIC" ] || exit 1; echo "$FAKE_WAN_METRIC" ;;
            *) exit 1 ;;
        esac ;;
    "-q show")
        echo "$*" >> "$STUBLOG/uci.other"
        [ "$3" != dhcp ] || [ -z "$FAKE_DHCP_SHOW" ] || printf '%s\\n' "$FAKE_DHCP_SHOW" ;;
    *) echo "$*" >> "$STUBLOG/uci.other" ;;
esac
exit 0
'''
# The USB host's MAC (the initramfs's record of it in /run, here a file in the scratch directory).
USB_HOST_MAC = '02:50:aa:bb:cc:02'
# The same PC on RNDIS (boot/init): the pin has both, one address in either mode
RNDIS_HOST_MAC = '02:50:aa:bb:cc:04'
PIN_MACS = f'{USB_HOST_MAC} {RNDIS_HOST_MAC}'
# OpenWrt's own uci, where this host has it (the test runner: the image's, through qemu-user)
REAL_UCI = shutil.which('uci')


class FirstBootHostname(FakeRoot):
    """The hostname 90-mu300 sets, with its absolute paths pointed at a scratch directory."""

    def run_first_boot(self, shell, board, model=None, marker=None, uci=FIRST_BOOT_UCI, **kept):
        code = FIRST_BOOT.read_text().replace('/opt/mu300/bin/', f'{self.tmp}/bin/').replace(
            '/opt/mu300/lib/', f'{LIB.parent}/').replace('/etc/inittab', f'{self.tmp}/inittab').replace(
            '/run/mu300-usb-host-mac', f'{self.tmp}/usb-host-mac').replace('/dev/kmsg', f'{self.tmp}/kmsg')
        (self.tmp / 'usb-host-mac').write_text(USB_HOST_MAC + '\n')
        (self.tmp / 'bin').mkdir(exist_ok=True)
        for name, body in (('mu300-lan-ip', 'echo 192.168.77.1'), ('mu300-device', 'echo "$FAKE_BOARD"')):
            p = self.tmp / 'bin' / name
            p.write_text('#!/bin/sh\n' + body + '\n')
            p.chmod(0o755)
        self.stub('uci', uci)
        for f in ('uci.batch', 'uci.other', 'inittab', 'kmsg'):
            (self.tmp / f).unlink(missing_ok=True)
        script = self.tmp / 'first-boot.sh'
        script.write_text(code)
        dev = self.device(board, model, marker)
        dev['MU300_DEVICE_CMD'] = self.tmp / 'bin' / 'mu300-device'
        r = self.script(shell, script, **dev, **kept)
        self.assertEqual(r.returncode, 0, r.stderr)
        batch = self.tmp / 'uci.batch'
        return batch.read_text() if batch.exists() else ''

    def test_hostname_is_the_model_name_on_every_model(self):
        for shell in self.each_shell():
            for board, model, marker, name in MODELS:
                batch = self.run_first_boot(shell, board, model, marker)
                self.assertIn(f"set system.@system[0].hostname='{name}'\n", batch)
                self.assertNotIn("hostname='mu300'", batch)
                self.assertIn("set network.lan.ipaddr='192.168.77.1'\n", batch)
                self.assertIn("set luci.main.mediaurlbase='/luci-static/aurora'\n", batch)
                self.assertIn("set dhcp.mu300_usb.ip='192.168.77.200'\n", batch)
                self.assertIn('flow_offloading=1', (self.tmp / 'uci.other').read_text())

    def test_a_kept_configuration_keeps_the_users_choices(self):
        # the first boot after an update or a reinstall that kept /etc/config (found on the U30 Air: the hostname
        # the user had set became the model's name again after fusion-1.0.0 -> fusion-1.1.0)
        for shell in self.each_shell():
            batch = self.run_first_boot(shell, 'u30air', FAKE_SET_UP='1', FAKE_USB_PIN='1')
            self.assertEqual(batch, '')
            other = (self.tmp / 'uci.other').read_text()
            for touched in ('flow_offloading', 'masq6', 'add_list network', 'delete network', 'bridge_empty'):
                self.assertNotIn(touched, other)
            self.assertIn('ttyGS0::askfirst:/usr/libexec/login.sh', (self.tmp / 'inittab').read_text())

    def test_first_setup_announces_the_modems_ipv6_dns_on_the_lan(self):
        # dikeckaan/mu300-linux#509: the RA stays relayed; a stateless DHCPv6 server (no addresses, no prefixes, the
        # local resolver) carries the DNS that mu300cell-v6.sh keeps at the modem's. A kept configuration is not changed.
        for shell in self.each_shell():
            batch = self.run_first_boot(shell, 'u30air')
            for line in ("set network.wan.dns6_publish='lan'", "set dhcp.lan.ra='relay'", "set dhcp.lan.dhcpv6='server'",
                         "set dhcp.lan.dhcpv6_na='0'", "set dhcp.lan.dhcpv6_pd='0'", "set dhcp.lan.dns_service='1'",
                         "set dhcp.lan.ndp='relay'", "set dhcp.wan.dhcpv6='relay'"):
                self.assertIn(line + '\n', batch)
            self.assertNotIn("set dhcp.lan.dhcpv6='relay'", batch)
            batch = self.run_first_boot(shell, 'u30air', FAKE_SET_UP='1', FAKE_USB_PIN='1')
            self.assertNotIn('dns6_publish', batch)
            self.assertNotIn('dhcpv6', batch)

    def test_mobile_data_gives_way_to_the_wifi_uplinks(self):
        # decided 2026-12-17: wan at route metric 100, behind wifi-client's 50 and the U30 Pro relay's 40 (netifd gives
        # an interface without a metric 0). A new configuration and a kept one without a metric get it, also on the
        # boards of the U30 Pro, whose shipped network has none; a metric the user set stays, and no wan, or a wan that
        # is the user's own uplink (not mu300cell), gets none.
        for shell in self.each_shell():
            for board, model, kept, set_metric in (
                    ('u30air', None, {}, True), ('u30pro', 'u30pro', {}, True),
                    ('u30air', None, {'FAKE_SET_UP': '1', 'FAKE_USB_PIN': '1'}, True),
                    ('u30pro', 'f50pro', {'FAKE_SET_UP': '1', 'FAKE_USB_PIN': '1'}, True),
                    ('u30air', None, {'FAKE_SET_UP': '1', 'FAKE_WAN_METRIC': '0'}, False),
                    ('f50', None, {'FAKE_SET_UP': '1', 'FAKE_WAN_METRIC': '30'}, False),
                    ('u30air', None, {'FAKE_SET_UP': '1', 'FAKE_NO_WAN': '1'}, False),
                    ('u30air', None, {'FAKE_SET_UP': '1', 'FAKE_WAN_PROTO': 'dhcp'}, False)):
                self.run_first_boot(shell, board, model, **kept)
                other = (self.tmp / 'uci.other').read_text().splitlines()
                self.assertEqual('set network.wan.metric=100' in other, set_metric, (board, kept))
                self.assertFalse([c for c in other if 'metric' in c and not c.endswith(('get network.wan.metric',
                                                                                         'set network.wan.metric=100'))])

    def test_a_kept_configuration_gains_only_a_missing_usb_pin_on_its_own_lan(self):
        for shell in self.each_shell():
            batch = self.run_first_boot(shell, 'u30air', FAKE_SET_UP='1', FAKE_LAN='10.8.0.1/24')
            self.assertIn("set dhcp.mu300_usb.ip='10.8.0.200'\n", batch)
            self.assertEqual([line.split('.')[0] for line in batch.splitlines()], ['set dhcp'] * 5)

    def test_the_pin_is_on_the_first_lan_address_of_a_list_or_of_one_without_a_prefix_length(self):
        # uci get prints a list as 'a b'; "10.8.0.1 10.9.0.1" used to make the pin '10.8.0.1 10.9.0.200'
        for shell in self.each_shell():
            for lan in ('10.8.0.1', '10.8.0.1/24 10.9.0.1/24', '10.8.0.1 10.9.0.1', '10.8.0.1/24'):
                batch = self.run_first_boot(shell, 'u30air', FAKE_SET_UP='1', FAKE_LAN=lan)
                self.assertIn("set dhcp.mu300_usb.ip='10.8.0.200'\n", batch, lan)

    def test_a_host_of_the_configuration_with_the_pins_address_or_mac_keeps_it(self):
        # (fusion-1.3.4, emulator, 2026-12-21) a kept configuration without the pin but with a host of the user's at
        # <LAN>.200 got the pin anyway: dnsmasq does not start with two hosts on one address ("duplicate dhcp-host IP
        # address"), and the whole LAN had no DHCP and no DNS. For the USB host's MAC the user's own address wins too;
        # a section of another type (a DNS record) at that address is no host and does not count.
        show = ("dhcp.lan=dhcp\ndhcp.lan.interface='lan'\ndhcp.router=domain\ndhcp.router.ip='10.8.0.200'\n"
                "dhcp.@mac[0]=mac\ndhcp.@mac[0].mac='" + USB_HOST_MAC + "'\n"
                "dhcp.@host[0]=host\ndhcp.@host[0].name='nas'\ndhcp.@host[0].mac='aa:bb:cc:dd:ee:ff'\n"
                "dhcp.@host[0].ip='{ip}'\n"
                "dhcp.printer=host\ndhcp.printer.mac='11:22:33:44:55:66' '{mac}'\ndhcp.printer.ip='10.8.0.9'\n")
        for shell in self.each_shell():
            for ip, mac, owner in (('10.8.0.200', '11:22:33:44:55:67', '@host[0]'),
                                   ('10.8.0.201', USB_HOST_MAC.upper(), 'printer'),
                                   ('10.8.0.201', RNDIS_HOST_MAC, 'printer'),
                                   ('10.8.0.201', '11:22:33:44:55:67', None)):
                with self.subTest(owner=owner):
                    batch = self.run_first_boot(shell, 'u30air', FAKE_SET_UP='1', FAKE_LAN='10.8.0.1/24',
                                                FAKE_DHCP_SHOW=show.format(ip=ip, mac=mac))
                    kmsg = self.tmp / 'kmsg'
                    log = kmsg.read_text().splitlines() if kmsg.exists() else []
                    if owner:
                        self.assertNotIn('mu300_usb', batch)
                        self.assertEqual(log, [f'mu300: no DHCP pin for the USB host ({USB_HOST_MAC}, 10.8.0.200): '
                                               f'dhcp.{owner} already has that address or MAC'])
                    else:
                        self.assertIn("set dhcp.mu300_usb.ip='10.8.0.200'\n", batch)
                        self.assertIn(f"set dhcp.mu300_usb.mac='{PIN_MACS}'\n", batch)
                        self.assertEqual(log, [])

    def test_first_setup_serves_dhcpv4_on_the_lan(self):
        # odhcpd's first-boot defaults (15_odhcpd, which runs before 90-mu300) set the LAN's DHCPv4, DHCPv6 and RA from
        # /etc/board.json and turn them off when it shows no static LAN: an empty one, which a first boot that lost power
        # after board_detect left (fusion-1.3.4, emulator, 2026-12-21: no DHCPv4 for good). DHCPv6 and RA were already
        # set here. A kept configuration's choice stays.
        for shell in self.each_shell():
            self.assertIn("set dhcp.lan.dhcpv4='server'\n", self.run_first_boot(shell, 'f50'))
            self.assertNotIn('dhcpv4', self.run_first_boot(shell, 'f50', FAKE_SET_UP='1'))

    @unittest.skipUnless(REAL_UCI, "needs OpenWrt's uci: its show output is what the pin step reads")
    def test_with_uci_a_users_host_stays_the_only_one_at_its_address(self):
        files = {
            'system': "config system\n\toption hostname 'Kitchen'\n\nconfig mu300_leds 'mu300_leds'\n\toption signal '1'\n",
            'network': "config device\n\toption name 'br-lan'\n\toption type 'bridge'\n\tlist ports 'usb0'\n\n"
                       "config interface 'lan'\n\toption device 'br-lan'\n\toption proto 'static'\n"
                       "\tlist ipaddr '10.8.0.1/24'\n\tlist ipaddr '10.9.0.1/24'\n\n"
                       "config interface 'wan'\n\toption proto 'mu300cell'\n\toption metric '100'\n",
            'dhcp': "config dnsmasq\n\toption domain 'lan'\n\nconfig dhcp 'lan'\n\toption interface 'lan'\n"
                    "\toption dhcpv4 '{dhcpv4}'\n\nconfig domain\n\toption name 'router'\n\toption ip '10.8.0.200'\n\n"
                    "config host\n\toption name 'nas'\n\toption mac '{mac}'\n\toption ip '{ip}'\n",
            'firewall': "config defaults\n\toption input 'REJECT'\n\nconfig zone\n\toption name 'lan'\n\n"
                        "config zone\n\toption name 'wan'\n\nconfig zone\n\toption name 'earlyusb'\n\tlist device 'usb0'\n",
            'luci': "config core 'main'\n\toption lang 'auto'\n",
        }
        etc, delta = self.tmp / 'etc', self.tmp / 'delta'
        wrapper = f'exec "{REAL_UCI}" -c "$STUBLOG/etc" -t "$STUBLOG/delta" "$@"'

        def run(shell, ip, mac, set_up=True, dhcpv4='server'):
            for directory in (etc, delta):
                shutil.rmtree(directory, ignore_errors=True)
                directory.mkdir()
            for name, text in files.items():
                (etc / name).write_text(text.format(ip=ip, mac=mac, dhcpv4=dhcpv4))
            if not set_up:
                (etc / 'system').write_text("config system\n\toption hostname 'OpenWrt'\n")
            self.run_first_boot(shell, 'u30air', uci=wrapper)
            show = subprocess.run([REAL_UCI, '-c', str(etc), '-t', str(delta), 'show', 'dhcp'],
                                  capture_output=True, text=True, check=True).stdout
            kmsg = self.tmp / 'kmsg'
            return show, kmsg.read_text().splitlines() if kmsg.exists() else []

        for shell in self.each_shell():
            # the user's host at the address the pin would take, or with the USB host's MAC: it stays the only one
            for ip, mac in (('10.8.0.200', 'aa:bb:cc:dd:ee:ff'), ('10.8.0.50', USB_HOST_MAC.upper())):
                show, log = run(shell, ip, mac)
                self.assertNotIn('mu300_usb', show)
                self.assertEqual(re.findall(r"^dhcp\.@host\[\d+\]\.ip='(.*)'$", show, re.M), [ip])
                self.assertEqual(len(log), 1, log)
                self.assertIn('dhcp.@host[0] already has that address or MAC', log[0])
            # a host elsewhere, and a DNS record at that address: the pin, on the first address of the LAN's list
            show, log = run(shell, '10.8.0.201', 'aa:bb:cc:dd:ee:ff')
            self.assertIn("dhcp.mu300_usb.ip='10.8.0.200'\n", show)
            self.assertIn(f"dhcp.mu300_usb.mac='{PIN_MACS}'\n", show)
            self.assertEqual(log, [])
            # a first setup over what odhcpd's defaults wrote from an empty board.json
            show, log = run(shell, '10.8.0.201', 'aa:bb:cc:dd:ee:ff', set_up=False, dhcpv4='disabled')
            self.assertIn("dhcp.lan.dhcpv4='server'\n", show)
            self.assertIn("dhcp.mu300_usb.ip='192.168.77.200'\n", show)

    def test_a_kept_pin_gets_the_pcs_other_mac(self):
        # made on NCM, the pin kept .200 for ...:02 after a change to RNDIS: dnsmasq refused the PC (...:04) its early lease
        def changed():
            return [line for line in (self.tmp / 'uci.other').read_text().splitlines() if line.startswith('set dhcp.mu300_usb')]
        for shell in self.each_shell():
            for pin, show, after in ((USB_HOST_MAC, '', PIN_MACS), (RNDIS_HOST_MAC.upper(), '', f'{RNDIS_HOST_MAC} {USB_HOST_MAC}'),
                                     (PIN_MACS, '', None), ('aa:bb:cc:dd:ee:ff', '', None),
                                     (USB_HOST_MAC, f"dhcp.pc=host\ndhcp.pc.mac='{RNDIS_HOST_MAC}'", None)):
                with self.subTest(pin=pin, show=show):
                    batch = self.run_first_boot(shell, 'u30air', FAKE_SET_UP='1', FAKE_USB_PIN=pin, FAKE_DHCP_SHOW=show)
                    self.assertNotIn('mu300_usb', batch)
                    self.assertEqual(changed(), [f'set dhcp.mu300_usb.mac={after}'] if after else [])

    @unittest.skipUnless(REAL_UCI, "needs OpenWrt's uci: it adds the zone and prints its list")
    def test_with_uci_the_early_usb_zone_covers_both_gadget_interfaces_once(self):
        etc, delta = self.tmp / 'etc', self.tmp / 'delta'
        wrapper = f'exec "{REAL_UCI}" -c "$STUBLOG/etc" -t "$STUBLOG/delta" "$@"'
        others = ("config defaults\n\toption input 'REJECT'\n\nconfig zone\n\toption name 'lan'\n\tlist network 'lan'\n\n"
                  "config zone\n\toption name 'wan'\n\n")
        kept = "config zone\n\toption name 'earlyusb'\n{devices}\toption input 'DROP'\n"
        for shell in self.each_shell():
            for zone, devices, policy in (('', "'usb0' 'rndis0'", 'ACCEPT'),
                                          (kept.format(devices="\tlist device 'usb0'\n"), "'usb0' 'rndis0'", 'DROP'),
                                          (kept.format(devices="\tlist device 'rndis0'\n\tlist device 'usb1'\n"),
                                           "'rndis0' 'usb1'", 'DROP')):
                for directory in (etc, delta):
                    shutil.rmtree(directory, ignore_errors=True)
                    directory.mkdir()
                for name in ('network', 'dhcp', 'luci'):
                    (etc / name).write_text('')
                (etc / 'system').write_text("config mu300_leds 'mu300_leds'\n")
                (etc / 'firewall').write_text(others + zone)
                for _ in range(2):   # the second update after it changes nothing more
                    self.run_first_boot(shell, 'u30air', uci=wrapper)
                    show = subprocess.run([REAL_UCI, '-c', str(etc), '-t', str(delta), 'show', 'firewall'],
                                          capture_output=True, text=True, check=True).stdout
                    self.assertEqual(re.findall(r"^firewall\.@zone\[(\d)\]\.device=(.*)$", show, re.M), [('2', devices)])
                    self.assertIn(f"firewall.@zone[2].input='{policy}'\n", show)

    def test_the_marker_of_a_finished_first_setup_is_saved_last(self):
        # system.mu300_leds makes the next run skip the defaults: a first boot cut off before it has to run again in full
        for shell in self.each_shell():
            self.run_first_boot(shell, 'u30air')
            commits = [line.split()[-1] for line in (self.tmp / 'uci.other').read_text().splitlines() if line.startswith('commit ')]
            self.assertEqual((sorted(commits[:-1]), commits[-1]), (['dhcp', 'firewall', 'luci', 'network'], 'system'))

    def test_unknown_model_hostname_is_its_id(self):
        for shell in self.each_shell():
            batch = self.run_first_boot(shell, 'e5')
            self.assertIn("set system.@system[0].hostname='e5'\n", batch)


if __name__ == '__main__':
    unittest.main()
