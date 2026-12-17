"""wifi-client on OpenWrt, where wpa_passphrase and pkill do not exist, wpa_cli looks for its socket in /var/run (not
/run), dnsmasq is the resolver and netifd owns the radio; and its boot service, which build-rootfs.sh enables. Ubuntu
keeps wpa_passphrase's hash and its own commands. The scripts run on a fake / with stubs for what touches the device."""
import re
import shutil
import subprocess

from helpers import BIN, TOP, ShellTest

INIT = TOP / 'openwrt/overlay/etc/init.d/mu300-wifi-client'
BUILD = TOP / 'openwrt/build-rootfs.sh'
PSKHEX = 'ab' * 32
LOG = 'echo "$(basename "$0") $*" >> "$STUBLOG/events"\n'


class OpenWrtWifiClient(ShellTest):
    def setUp(self):
        super().setUp()
        self.root = self.tmp / 'root'
        for d in ('sys/class/net/wlan0', 'etc/mu300', 'etc/init.d', 'run', 'tmp'):
            (self.root / d).mkdir(parents=True)
        # (not /var/run: the control socket's directory is only a line in the supplicant's configuration)
        text = re.sub(r'(?<![\w/}])(/(?:etc|run|sys|tmp)/)', lambda m: f'{self.root}{m[1]}', (BIN / 'wifi-client').read_text())
        self.wifi = self.tmp / 'wifi-client'
        self.wifi.write_text(text)
        self.wifi.chmod(0o755)
        self.conf = self.root / 'etc/mu300/wifi-client.conf'
        self.dns = self.root / 'tmp/dnsmasq.cfg01411c.d/mu300-wifi-client.conf'
        dnsmasq = self.root / 'etc/init.d/dnsmasq'
        dnsmasq.write_text('#!/bin/sh\n[ "$1" = running ] && { [ -e "$STUBLOG/dnsmasq-up" ]; exit; }\n'
                           'echo "dnsmasq $*" >> "$STUBLOG/events"\n')
        dnsmasq.chmod(0o755)
        self.stub('id', 'echo 0')
        self.stub('sleep', 'exit 0')
        self.stub('rfkill', 'exit 0')
        self.stub('systemctl', LOG)
        self.stub('wifi', LOG)
        self.stub('pgrep', 'exit 1')
        self.stub('iw', 'case "$*" in *info) printf "\\ttype managed\\n" ;; *link) echo "Not connected." ;; esac')
        # the supplicant: the configuration it was started with, joined at once unless $STUBLOG/never
        self.stub('wpa_supplicant', LOG + 'cp "$5" "$STUBLOG/used"; : > "$STUBLOG/supplicant"')
        self.stub('wpa_cli', LOG + 'case "$3" in\n'
                  '  status) [ -e "$STUBLOG/supplicant" ] || exit 1\n'
                  '          [ -e "$STUBLOG/never" ] && echo wpa_state=SCANNING || printf "wpa_state=COMPLETED\\nssid=x\\n" ;;\n'
                  '  terminate) [ -e "$STUBLOG/supplicant" ] || exit 1; rm "$STUBLOG/supplicant" ;;\nesac')
        self.stub('udhcpc', LOG + 'exec env interface=wlan0 ip=10.20.30.61 mask=24 router=10.20.30.1 dns="10.20.30.1 10.20.30.2" '
                                  f'"{self.wifi}" bound')
        self.stub('ip', LOG + 'case "$*" in "-4 -br addr show wlan0") echo "wlan0 UP 10.20.30.61/24" ;; esac')
        self.stub('uci', LOG + 'case "$*" in\n'
                  '  "-q -X show dhcp.@dnsmasq[0]") printf "dhcp.cfg01411c=dnsmasq\\ndhcp.cfg01411c.local=x\\n" ;;\n'
                  '  *.noresolv) [ -e "$STUBLOG/noresolv" ] && echo 1 || exit 1 ;;\n'
                  '  "-q get "*) exit 1 ;;\nesac')

    def fresh(self, openwrt=True):
        for name in ('events', 'used', 'supplicant', 'never', 'noresolv', 'dnsmasq-up'):
            (self.tmp / name).unlink(missing_ok=True)
        for path in (self.conf, self.dns, self.root / 'run/mu300-wifi-client.active',
                     self.root / 'run/mu300-wifi-client-had-ap'):
            path.unlink(missing_ok=True)
        release = self.root / 'etc/openwrt_release'
        release.write_text("DISTRIB_ID='OpenWrt'\n") if openwrt else release.unlink(missing_ok=True)

    def events(self):
        path = self.tmp / 'events'
        return path.read_text().splitlines() if path.exists() else []

    def connect(self, shell, *args):
        return self.script(shell, self.wifi, 'connect', *args)

    def test_password_without_wpa_passphrase(self):
        self.stub('wpa_passphrase', LOG + 'exit 127')
        for shell in self.each_shell():
            for ssid, password in (('Home', 'plain pass#1'), ('Test "Net" \\back ü', 'pa"ss\\wo rd $x ü\''),
                                   (' "', '  ""# "odd  ')):
                self.fresh()
                r = self.connect(shell, ssid, password)
                self.assertEqual(r.returncode, 0, r.stderr)
                used = (self.tmp / 'used').read_text()
                self.assertIn('ctrl_interface=/var/run/wpa_supplicant\n', used)
                self.assertIn(f'\tssid={ssid.encode().hex()}\n', used)
                self.assertIn(f'\tpsk="{password}"\n', used)
                self.assertFalse([e for e in self.events() if e.startswith('wpa_passphrase')])

    def test_a_password_the_file_cannot_say_is_refused(self):
        # the reader takes a # after an odd number of quotes for a comment, and would join with half the password
        for shell in self.each_shell():
            for password in ('a"b#cdefgh', 'a"b"c"d#ef'):
                self.fresh()
                r = self.connect(shell, 'Home', password)
                self.assertEqual(r.returncode, 1)
                self.assertIn('could not build', r.stderr)
                self.assertFalse((self.tmp / 'used').exists())

    def test_open_network(self):
        for shell in self.each_shell():
            self.fresh()
            r = self.connect(shell, 'Cafe # 1')
            self.assertEqual(r.returncode, 0, r.stderr)
            used = (self.tmp / 'used').read_text()
            self.assertIn(f'\tssid={b"Cafe # 1".hex()}\n\tkey_mgmt=NONE\n', used)
            self.assertNotIn('psk', used)

    def test_the_networks_dns_servers_reach_dnsmasq(self):
        for shell in self.each_shell():
            self.fresh()
            (self.tmp / 'dnsmasq-up').touch()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            self.assertEqual(self.dns.read_text(), 'server=10.20.30.1\nserver=10.20.30.2\n')
            self.assertEqual(self.events().count('dnsmasq restart'), 1)
            self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
            self.assertFalse(self.dns.exists())
            self.assertEqual(self.events().count('dnsmasq restart'), 2)
            # at the boot join dnsmasq is not up yet and reads the directory when it starts
            self.fresh()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            self.assertTrue(self.dns.exists())
            self.assertNotIn('dnsmasq restart', self.events())
            # "noresolv": only the servers the user chose
            self.fresh()
            (self.tmp / 'noresolv').touch()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            self.assertFalse(self.dns.exists())

    def test_the_radio_is_kept_and_given_back(self):
        for shell in self.each_shell():
            self.fresh()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            # netifd deletes a station that is not connected when the Wi-Fi goes down
            self.assertNotIn('wifi down', self.events())
            self.assertIn('uci -q set wireless.@wifi-iface[0].disabled=1', self.events())
            self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
            self.assertFalse((self.tmp / 'supplicant').exists(), 'the supplicant is still running')
            self.assertIn('uci -q set wireless.@wifi-iface[0].disabled=0', self.events())
            self.assertEqual(self.events()[-1], 'wifi up')
            # a join that fails ends the same way
            self.fresh()
            (self.tmp / 'never').touch()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 1)
            self.assertFalse((self.tmp / 'supplicant').exists())
            self.assertEqual(self.events()[-1], 'wifi up')

    def test_ubuntu_is_unchanged(self):
        self.stub('wpa_passphrase', LOG + f'printf \'network={{\\n\\tssid="%s"\\n\\tpsk={PSKHEX}\\n}}\\n\' "$1"')
        self.stub('resolvectl', LOG)
        self.stub('pkill', LOG + 'case "$*" in *wpa_supplicant*) rm -f "$STUBLOG/supplicant" ;; esac')
        for shell in self.each_shell():
            self.fresh(openwrt=False)
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            used = (self.tmp / 'used').read_text()
            self.assertRegex(used, r'\Actrl_interface=\S*/run/wpa_supplicant\nnetwork=')
            self.assertNotIn('/var/run', used)
            self.assertIn(f'psk={PSKHEX}', used)
            self.assertNotIn('password1', used)
            self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
            events = self.events()
            self.assertIn('resolvectl dns wlan0 10.20.30.1 10.20.30.2', events)
            self.assertIn('pkill -f wpa_supplicant -B -i wlan0', events)
            self.assertFalse([e for e in events if e.startswith(('uci', 'wifi', 'dnsmasq', 'wpa_cli -i wlan0 terminate'))])


class OpenWrtBootJoin(ShellTest):
    def test_the_image_has_the_tool_and_enables_the_service(self):
        build = BUILD.read_text()
        self.assertRegex(build, r'(?m)^apk_retry add (?:[^\n]*\\\n)*[^\n]*\bwpa-cli\b')
        # the build's own loop makes the link: a comment after START=15 ended up in its name
        loop = re.search(r'(?ms)^for s in (mu300-accounts .*?); do\n.*?^done$', build)
        self.assertIn('mu300-wifi-client', loop[1].split())
        for shell in self.each_shell():
            root = self.tmp / 'image'
            shutil.rmtree(root, ignore_errors=True)
            (root / 'etc/rc.d').mkdir(parents=True)
            (root / 'etc/init.d').mkdir()
            shutil.copy(INIT, root / 'etc/init.d')
            r = subprocess.run(shell + ['-c', loop[0].replace(loop[1], 'mu300-wifi-client')], cwd=root,
                               env=self.env(R=root), capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual([p.name for p in (root / 'etc/rc.d').iterdir()], ['S15mu300-wifi-client'])

    def test_waits_for_the_radio_and_starts_the_systems_supplicant_first(self):
        root = self.tmp / 'root'
        (root / 'etc/mu300').mkdir(parents=True)
        (root / 'net').mkdir()
        conf = root / 'etc/mu300/wifi-client.conf'
        # the driver brings wlan0 with the third look
        self.stub('sleep', 'echo sleep >> "$STUBLOG/events"; '
                           f'[ "$(grep -c sleep "$STUBLOG/events")" -lt 3 ] || mkdir -p "{root}/net/wlan0"')
        for name in ('wpad', 'wifi-client', 'ubus'):
            self.stub(name, LOG)
        script = INIT.read_text().replace('/etc/mu300/', f'{root}/etc/mu300/').replace('/sys/class/net/', f'{root}/net/')
        script = script.replace('/etc/init.d/wpad', 'wpad').replace('/opt/mu300/bin/wifi-client', 'wifi-client')
        for shell in self.each_shell():
            if shell[-1] == 'sh' and len(shell) > 1:
                continue   # busybox sh can run its own sleep applet instead of the stub
            (self.tmp / 'events').unlink(missing_ok=True)
            shutil.rmtree(root / 'net/wlan0', ignore_errors=True)
            conf.write_text('SSID=Home\nENABLE=0\n')
            self.assertEqual(self.sh(shell, script + '\nstart').returncode, 0)
            self.assertFalse((self.tmp / 'events').exists())
            conf.write_text('SSID=Home\nENABLE=1\n')
            self.assertEqual(self.sh(shell, script + '\nstart').returncode, 0)
            self.assertEqual((self.tmp / 'events').read_text().splitlines(),
                             ['sleep'] * 3 + ['wpad start', 'ubus -t 10 wait_for wpa_supplicant', 'wifi-client up'])


if __name__ == '__main__':
    import unittest
    unittest.main()
